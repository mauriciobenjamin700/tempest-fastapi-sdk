"""Queue suite: ``MessageBroker`` over RabbitMQ and the dedup stores.

Measures what one publish costs through the SDK facade against the raw
FastStream broker it wraps, the publish-to-handler round trip (and whether
every message arrives), and the in-process dedup store a consumer runs on
every delivery, including how many entries it keeps once their TTL passed.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from typing import Any

from faststream.rabbit import RabbitQueue

from scripts.bench.ops_runner import bench_op
from scripts.bench.scenario import OpResult, Suite
from tempest_fastapi_sdk.queue import DedupStateEnum, MemoryDedupStore, MessageBroker

AREA: str = "queue"
ROUND_TRIP_TIMEOUT_S: float = 10.0
PAYLOAD: dict[str, object] = {"order_id": "abc-123", "amount": 1990, "paid": True}


async def _publish_results(url: str, *, operations: int) -> list[OpResult]:
    """Publish through the facade and through the raw broker, c=1 and c=64.

    Args:
        url (str): AMQP URL.
        operations (int): Publishes per measurement.

    Returns:
        list[OpResult]: Facade and raw rows per concurrency.
    """
    mq = MessageBroker.rabbitmq(url)
    await mq.connect()
    raw: Any = mq.broker
    await raw.declare_queue(RabbitQueue("bench.publish"))
    results: list[OpResult] = []
    try:
        for concurrency in (1, 64):

            async def facade(index: int) -> object:
                """Publish one message through ``MessageBroker.publish``.

                Args:
                    index (int): Operation index (unused).

                Returns:
                    object: The transport's publish result.
                """
                return await mq.publish("bench.publish", PAYLOAD)

            async def direct(index: int) -> object:
                """Publish one message straight through FastStream.

                Args:
                    index (int): Operation index (unused).

                Returns:
                    object: The transport's publish result.
                """
                result: object = await raw.publish(PAYLOAD, "bench.publish")
                return result

            results.append(
                await bench_op(
                    AREA,
                    f"rabbitmq_publish_facade_c{concurrency}",
                    facade,
                    operations=operations,
                    concurrency=concurrency,
                    note="MessageBroker.publish, dict payload, durable-less queue",
                )
            )
            results.append(
                await bench_op(
                    AREA,
                    f"rabbitmq_publish_raw_c{concurrency}",
                    direct,
                    operations=operations,
                    concurrency=concurrency,
                    note="faststream RabbitBroker.publish baseline",
                )
            )
    finally:
        await mq.disconnect()
    return results


async def _round_trip_results(url: str, *, operations: int) -> list[OpResult]:
    """Publish and wait for the subscribed handler to receive each message.

    Every publish carries its index; the handler resolves the future for
    that index. A message that does not arrive within
    :data:`ROUND_TRIP_TIMEOUT_S` counts as an error, so ``errors`` is the
    number of lost (or very late) messages.

    Args:
        url (str): AMQP URL.
        operations (int): Messages per measurement.

    Returns:
        list[OpResult]: One row per concurrency.
    """
    mq = MessageBroker.rabbitmq(url, prefetch=256)
    pending: dict[int, asyncio.Future[float]] = {}
    received: list[int] = [0]

    @mq.on("bench.roundtrip")
    async def handle(message: dict[str, Any]) -> None:
        """Resolve the waiter for the received index.

        Args:
            message (dict[str, Any]): ``{"i": index, ...}``.
        """
        received[0] += 1
        waiter = pending.pop(int(message["i"]), None)
        if waiter is not None and not waiter.done():
            waiter.set_result(time.perf_counter())

    await mq.connect()
    loop = asyncio.get_running_loop()
    results: list[OpResult] = []
    try:
        for concurrency in (1, 64):
            offset = concurrency * 10_000_000

            async def trip(index: int, offset: int = offset) -> object:
                """Publish one message and await its delivery to the handler.

                Args:
                    index (int): Operation index (negative during warm-up).
                    offset (int): Keeps keys of each measurement distinct.

                Returns:
                    object: The delivery timestamp.
                """
                key = offset + index
                waiter: asyncio.Future[float] = loop.create_future()
                pending[key] = waiter
                await mq.publish("bench.roundtrip", {"i": key, **PAYLOAD})
                try:
                    return await asyncio.wait_for(waiter, ROUND_TRIP_TIMEOUT_S)
                finally:
                    pending.pop(key, None)

            before = received[0]
            row = await bench_op(
                AREA,
                f"rabbitmq_round_trip_c{concurrency}",
                trip,
                operations=operations,
                concurrency=concurrency,
                note="publish -> @on handler, prefetch=256, same process",
            )
            delivered = received[0] - before
            row.note += f"; delivered {delivered} incl. warm-up"
            results.append(row)
    finally:
        await mq.disconnect()
    return results


async def _dedup_results(*, operations: int) -> list[OpResult]:
    """Measure ``MemoryDedupStore`` claim+complete and its retention.

    The retention row runs ``operations`` unique ids with a 1 s TTL, waits
    past the TTL and reports how many entries the store still holds, since
    expiry is only checked when the same id is read again.

    Args:
        operations (int): Messages per measurement.

    Returns:
        list[OpResult]: Throughput row and retention row.
    """
    store = MemoryDedupStore()

    async def claim_complete(index: int) -> object:
        """Claim and complete one unique message id.

        Args:
            index (int): Operation index, part of the id.

        Returns:
            object: The claim state.
        """
        key = f"msg-{index}"
        state = await store.claim(key, ttl_seconds=3600)
        if state is DedupStateEnum.NEW:
            await store.complete(key, ttl_seconds=3600)
        return state

    throughput = await bench_op(
        AREA,
        "memory_dedup_claim_complete",
        claim_complete,
        operations=operations,
        note="unique ids, ttl=3600s",
    )
    expiring = MemoryDedupStore()

    async def claim_short(index: int) -> object:
        """Claim and complete one unique id with a 1 s TTL.

        Args:
            index (int): Operation index, part of the id.

        Returns:
            object: The claim state.
        """
        key = f"short-{index}"
        state = await expiring.claim(key, ttl_seconds=1)
        await expiring.complete(key, ttl_seconds=1)
        return state

    retention = await bench_op(
        AREA,
        "memory_dedup_retention_ttl1",
        claim_short,
        operations=operations,
        warmup=0,
        note="unique ids, ttl=1s",
    )
    await asyncio.sleep(1.5)
    retention.note += f"; entries left 1.5s after TTL: {len(expiring.entries)}"
    return [throughput, retention]


async def run(env: Mapping[str, str], quick: bool) -> list[OpResult]:
    """Run the queue suite.

    Args:
        env (Mapping[str, str]): Must hold ``BENCH_RABBITMQ_URL``.
        quick (bool): Small N.

    Returns:
        list[OpResult]: Every row.
    """
    url = env["BENCH_RABBITMQ_URL"]
    publishes = 2_000 if quick else 100_000
    trips = 1_000 if quick else 50_000
    dedups = 20_000 if quick else 1_000_000
    results = await _publish_results(url, operations=publishes)
    results.extend(await _round_trip_results(url, operations=trips))
    results.extend(await _dedup_results(operations=dedups))
    return results


SUITES: list[Suite] = [
    Suite(
        name="queue_rabbitmq",
        area=AREA,
        description="MessageBroker publish vs raw FastStream, round trip, dedup",
        runner="scripts.bench.suites.queue:run",
        services=("rabbitmq",),
    ),
]
"""Suites of this area."""

__all__: list[str] = ["SUITES", "run"]

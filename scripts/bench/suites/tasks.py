"""Tasks suite: ``TaskQueue`` on the in-memory broker and over RabbitMQ.

Measures what ``Task.enqueue`` costs through the SDK facade (which inserts
its registered-labels middleware first in every broker) against the bare
TaskIQ broker, and the RabbitMQ enqueue-to-execution round trip with a
TaskIQ ``Receiver`` running in the same process, counting tasks that never
ran within the timeout.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Mapping
from typing import Any

from taskiq import InMemoryBroker
from taskiq.receiver import Receiver
from taskiq_aio_pika import AioPikaBroker, Exchange, Queue

from scripts.bench.ops_runner import bench_op
from scripts.bench.scenario import OpResult, Suite
from tempest_fastapi_sdk.tasks import TaskQueue

AREA: str = "tasks"
ROUND_TRIP_TIMEOUT_S: float = 10.0


def _isolated(tag: str) -> dict[str, Any]:
    """Return ``AioPikaBroker`` options giving a broker its own exchange and queue.

    Without them every broker shares TaskIQ's default ``taskiq`` exchange and
    queue, so a worker started later drains the backlog other measurements
    left behind.

    Args:
        tag (str): Suffix for the exchange and queue names.

    Returns:
        dict[str, Any]: ``exchange`` and ``task_queues`` keyword arguments.
    """
    name = f"bench_tasks_{tag}"
    return {"exchange": Exchange(name=name), "task_queues": [Queue(name=name)]}


async def _add(left: int, right: int) -> int:
    """Return the sum; the task body every measurement runs.

    Args:
        left (int): First operand.
        right (int): Second operand.

    Returns:
        int: ``left + right``.
    """
    return left + right


async def _memory_results(*, operations: int) -> list[OpResult]:
    """Enqueue and await the result on the in-memory broker, SDK vs bare.

    Args:
        operations (int): Calls per measurement.

    Returns:
        list[OpResult]: Facade and bare rows.
    """
    tq = TaskQueue.memory()
    task = tq.task(name="bench:add")(_add)
    await tq.connect()
    bare: Any = InMemoryBroker()
    bare_task: Any = bare.task(task_name="bench:add")(_add)
    await bare.startup()
    try:

        async def facade(index: int) -> object:
            """Enqueue through ``Task.enqueue`` and wait for the result.

            Args:
                index (int): Operation index, the first operand.

            Returns:
                object: The task result.
            """
            handle = await task.enqueue(index, 1)
            result = await handle.wait_result(check_interval=0.0, timeout=5)
            return result.return_value

        async def direct(index: int) -> object:
            """Enqueue through TaskIQ's ``kiq`` and wait for the result.

            Args:
                index (int): Operation index, the first operand.

            Returns:
                object: The task result.
            """
            handle: Any = await bare_task.kiq(index, 1)
            result: Any = await handle.wait_result(check_interval=0.0, timeout=5)
            value: object = result.return_value
            return value

        return [
            await bench_op(
                AREA,
                "memory_enqueue_wait_facade",
                facade,
                operations=operations,
                note="TaskQueue.memory, enqueue + wait_result",
            ),
            await bench_op(
                AREA,
                "memory_enqueue_wait_raw",
                direct,
                operations=operations,
                note="taskiq InMemoryBroker baseline",
            ),
        ]
    finally:
        await tq.disconnect()
        await bare.shutdown()


async def _rabbitmq_enqueue_results(url: str, *, operations: int) -> list[OpResult]:
    """Enqueue to RabbitMQ (no worker), SDK facade vs bare ``AioPikaBroker``.

    Args:
        url (str): AMQP URL.
        operations (int): Enqueues per measurement.

    Returns:
        list[OpResult]: Facade and bare rows per concurrency.
    """
    tq = TaskQueue.rabbitmq(url, **_isolated("facade"))
    task = tq.task(name="bench:add_facade")(_add)
    await tq.connect()
    bare: Any = AioPikaBroker(url, **_isolated("raw"))
    bare_task: Any = bare.task(task_name="bench:add_raw")(_add)
    await bare.startup()
    results: list[OpResult] = []
    try:
        for concurrency in (1, 64):

            async def facade(index: int) -> object:
                """Enqueue one call through ``Task.enqueue``.

                Args:
                    index (int): Operation index, the first operand.

                Returns:
                    object: The TaskIQ handle.
                """
                return await task.enqueue(index, 1)

            async def direct(index: int) -> object:
                """Enqueue one call through TaskIQ's ``kiq``.

                Args:
                    index (int): Operation index, the first operand.

                Returns:
                    object: The TaskIQ handle.
                """
                handle: object = await bare_task.kiq(index, 1)
                return handle

            results.append(
                await bench_op(
                    AREA,
                    f"rabbitmq_enqueue_facade_c{concurrency}",
                    facade,
                    operations=operations,
                    concurrency=concurrency,
                    note="TaskQueue.rabbitmq, no worker, quorum queue",
                )
            )
            results.append(
                await bench_op(
                    AREA,
                    f"rabbitmq_enqueue_raw_c{concurrency}",
                    direct,
                    operations=operations,
                    concurrency=concurrency,
                    note="taskiq_aio_pika AioPikaBroker baseline, quorum queue",
                )
            )
    finally:
        await tq.disconnect()
        await bare.shutdown()
    return results


async def _rabbitmq_round_trip_results(url: str, *, operations: int) -> list[OpResult]:
    """Enqueue to RabbitMQ and wait until an in-process worker runs the task.

    Args:
        url (str): AMQP URL.
        operations (int): Tasks per measurement.

    Returns:
        list[OpResult]: One row per concurrency.
    """
    tq = TaskQueue.rabbitmq(url, **_isolated("rt"))
    pending: dict[int, asyncio.Future[int]] = {}
    executed: list[int] = [0]

    async def mark(key: int) -> int:
        """Resolve the waiter for ``key``; the worker-side task body.

        Args:
            key (int): Waiter key.

        Returns:
            int: The key.
        """
        executed[0] += 1
        waiter = pending.pop(key, None)
        if waiter is not None and not waiter.done():
            waiter.set_result(key)
        return key

    task = tq.task(name="bench:mark")(mark)
    tq.broker.is_worker_process = True
    await tq.connect()
    receiver = Receiver(tq.broker, run_startup=False, max_async_tasks=512)
    finish = asyncio.Event()
    listener = asyncio.create_task(receiver.listen(finish))
    loop = asyncio.get_running_loop()
    results: list[OpResult] = []
    try:
        for concurrency in (1, 64):
            offset = concurrency * 10_000_000

            async def trip(index: int, offset: int = offset) -> object:
                """Enqueue one task and await its execution by the worker.

                Args:
                    index (int): Operation index (negative during warm-up).
                    offset (int): Keeps keys of each measurement distinct.

                Returns:
                    object: The executed key.
                """
                key = offset + index
                waiter: asyncio.Future[int] = loop.create_future()
                pending[key] = waiter
                await task.enqueue(key)
                try:
                    return await asyncio.wait_for(waiter, ROUND_TRIP_TIMEOUT_S)
                finally:
                    pending.pop(key, None)

            before = executed[0]
            row = await bench_op(
                AREA,
                f"rabbitmq_round_trip_c{concurrency}",
                trip,
                operations=operations,
                concurrency=concurrency,
                note="enqueue -> Receiver in same process, max_async_tasks=512",
            )
            row.note += f"; executed {executed[0] - before} incl. warm-up"
            results.append(row)
    finally:
        finish.set()
        listener.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listener
        await tq.disconnect()
    return results


async def run(env: Mapping[str, str], quick: bool) -> list[OpResult]:
    """Run the tasks suite.

    Args:
        env (Mapping[str, str]): Must hold ``BENCH_RABBITMQ_URL``.
        quick (bool): Small N.

    Returns:
        list[OpResult]: Every row.
    """
    url = env["BENCH_RABBITMQ_URL"]
    memory = 2_000 if quick else 100_000
    enqueues = 2_000 if quick else 100_000
    trips = 1_000 if quick else 50_000
    results = await _memory_results(operations=memory)
    results.extend(await _rabbitmq_enqueue_results(url, operations=enqueues))
    results.extend(await _rabbitmq_round_trip_results(url, operations=trips))
    return results


SUITES: list[Suite] = [
    Suite(
        name="tasks_taskiq",
        area=AREA,
        description="TaskQueue enqueue vs bare TaskIQ (memory, RabbitMQ), round trip",
        runner="scripts.bench.suites.tasks:run",
        services=("rabbitmq",),
    ),
]
"""Suites of this area."""

__all__: list[str] = ["SUITES", "run"]

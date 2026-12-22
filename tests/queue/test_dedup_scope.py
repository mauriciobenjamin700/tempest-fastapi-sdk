"""Dedup keys are scoped to the consuming subscriber.

Security audit (run-2): ``MessageBroker.deduplicate()`` keyed the store on
the bare message id. Every fan-out copy of one publish carries the same id,
so the first consumer queue to run marked it done and every sibling queue,
Kafka consumer group or service sharing the store skipped it. The key now
carries the subscriber's identity (queue, topic + group, subject + queue
group, channel + stream group); a redelivery to the *same* subscriber is
still skipped.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from faststream.kafka import KafkaBroker, TestKafkaBroker
from faststream.rabbit import RabbitBroker, TestRabbitBroker

from tempest_fastapi_sdk.queue import (
    ExchangeSpec,
    MemoryDedupStore,
    MessageBroker,
    QueueSpec,
)
from tempest_fastapi_sdk.queue.dedup import consumer_scope

AMQP_URL = "amqp://guest:guest@localhost:5672/"


async def _rabbit_fanout(*, per_consumer: bool = True) -> dict[str, int]:
    """Publish once to an exchange bound to two consumer queues."""
    broker = RabbitBroker(AMQP_URL)
    mq = MessageBroker(broker)
    mq.deduplicate(MemoryDedupStore(), per_consumer=per_consumer)
    exchange = ExchangeSpec(name="events")
    calls: dict[str, int] = {"sessions": 0, "audit": 0}

    @mq.on(QueueSpec.consumer("sessions", "user.revoked", exchange=exchange))
    async def sessions(event: dict[str, Any]) -> None:
        calls["sessions"] += 1

    @mq.on(QueueSpec.consumer("audit", "user.revoked", exchange=exchange))
    async def audit(event: dict[str, Any]) -> None:
        calls["audit"] += 1

    async with TestRabbitBroker(broker):
        await mq.connect()
        await mq.publish("user.revoked", {"user_id": "u1"}, exchange=exchange)
        await mq.publish(
            "user.revoked",
            {"user_id": "u1"},
            exchange=exchange,
            message_id="evt-1",
        )
        await mq.publish(
            "user.revoked",
            {"user_id": "u1"},
            exchange=exchange,
            message_id="evt-1",
        )
        await asyncio.sleep(0.2)
        await mq.disconnect()
    return calls


class TestFanOut:
    async def test_every_consumer_queue_runs_once(self) -> None:
        assert await _rabbit_fanout() == {"sessions": 2, "audit": 2}

    async def test_opt_out_restores_the_shared_key(self) -> None:
        calls = await _rabbit_fanout(per_consumer=False)
        assert sum(calls.values()) == 2


async def _kafka_group(
    group_id: str, store: MemoryDedupStore, message_ids: list[str]
) -> int:
    """Run one consumer group and count its handler calls."""
    broker = KafkaBroker("localhost:9092")
    mq = MessageBroker(broker)
    mq.deduplicate(store)
    calls: list[int] = []

    @mq.on("user.revoked", group_id=group_id)
    async def handle(event: dict[str, Any]) -> None:
        calls.append(1)

    async with TestKafkaBroker(broker):
        await mq.connect()
        for message_id in message_ids:
            await mq.publish("user.revoked", {"user_id": "u1"}, message_id=message_id)
        await asyncio.sleep(0.2)
        await mq.disconnect()
    return len(calls)


class TestKafkaGroups:
    async def test_two_groups_sharing_a_store_each_run(self) -> None:
        store = MemoryDedupStore()
        assert await _kafka_group("billing-svc", store, ["evt-1"]) == 1
        assert await _kafka_group("audit-svc", store, ["evt-1"]) == 1

    async def test_redelivery_to_the_same_group_is_still_skipped(self) -> None:
        store = MemoryDedupStore()
        assert await _kafka_group("billing-svc", store, ["evt-1", "evt-1"]) == 1
        assert await _kafka_group("billing-svc", store, ["evt-1"]) == 0


@pytest.mark.parametrize("per_consumer", [True, False])
async def test_store_key_shape(per_consumer: bool) -> None:
    store = MemoryDedupStore()
    broker = KafkaBroker("localhost:9092")
    mq = MessageBroker(broker)
    mq.deduplicate(store, per_consumer=per_consumer)

    @mq.on("user.revoked", group_id="billing-svc")
    async def handle(event: dict[str, Any]) -> None:
        return None

    async with TestKafkaBroker(broker):
        await mq.connect()
        await mq.publish("user.revoked", {"user_id": "u1"}, message_id="evt-1")
        await asyncio.sleep(0.1)
        await mq.disconnect()
    keys = list(store.entries)
    assert len(keys) == 1
    if per_consumer:
        assert keys[0] == "group_id=billing-svc,topic=user.revoked|evt-1"
    else:
        assert keys == ["evt-1"]


class TestConsumerScope:
    def test_rabbit_queue(self) -> None:
        from faststream.rabbit import RabbitQueue

        subscriber = RabbitBroker(AMQP_URL).subscriber(RabbitQueue("sessions"))
        assert consumer_scope(subscriber) == "queue=sessions"

    def test_kafka_group(self) -> None:
        subscriber = KafkaBroker("localhost:9092").subscriber("t", group_id="g")
        assert consumer_scope(subscriber) == "group_id=g,topic=t"

    def test_nats_queue_group(self) -> None:
        from faststream.nats import NatsBroker

        subscriber = NatsBroker().subscriber("s", queue="workers")
        assert consumer_scope(subscriber) == "queue=workers,subject=s"

    def test_redis_stream_group(self) -> None:
        from faststream.redis import RedisBroker, StreamSub

        subscriber = RedisBroker().subscriber(
            stream=StreamSub("st", group="billing", consumer="c1"),
        )
        assert consumer_scope(subscriber) == "channel=st,stream_group=billing"

    def test_unknown_object_has_no_scope(self) -> None:
        assert consumer_scope(object()) is None
        assert consumer_scope(None) is None

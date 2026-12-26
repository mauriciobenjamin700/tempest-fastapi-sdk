"""A RabbitMQ message is reported under its queue, not its routing key (#1182).

FastStream's ``RabbitMessage`` has no ``queue`` attribute, so the channel used
to fall back to ``raw_message.routing_key``: the concrete key the publisher
chose. Behind a ``topic`` exchange that is ``orders.created.<id>``, one metric
series, one dead-letter name and one span name per id. Every test goes through
``TestRabbitBroker``; the same three keys against a real broker are in
``tests/queue/test_rabbit_channel_live.py``.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import pytest
from faststream.rabbit import (
    ExchangeType,
    RabbitBroker,
    RabbitExchange,
    RabbitQueue,
    TestRabbitBroker,
)
from prometheus_client import CollectorRegistry
from pydantic import JsonValue
from tempest_workers.queue import tracing as tracing_module

from tempest_fastapi_sdk.queue import QueueMetrics
from tempest_fastapi_sdk.queue.reliability import make_dead_letter_middleware
from tempest_fastapi_sdk.queue.tracing import make_tracing_middleware
from tempest_fastapi_sdk.tasks import DeadLetter

QUEUE: str = "orders-created"
BINDING: str = "orders.created.*"
ROUTING_KEYS: tuple[str, ...] = tuple(f"orders.created.{n}" for n in range(3))


class _Sink:
    """Keeps every metric record in memory."""

    def __init__(self) -> None:
        """Start empty."""
        self.records: list[tuple[str, dict[str, str]]] = []

    def record(
        self,
        key: str,
        duration_ms: float,
        /,
        *,
        outcome: str = "ok",
        labels: Mapping[str, str] | None = None,
        exemplar: Mapping[str, JsonValue] | None = None,
    ) -> None:
        """Keep the record.

        Args:
            key (str): Metric key.
            duration_ms (float): Value.
            outcome (str): Outcome of the run.
            labels (Mapping[str, str] | None): Labels.
            exemplar (Mapping[str, JsonValue] | None): Ignored.
        """
        self.records.append((key, dict(labels or {})))


def _exchange(kind: ExchangeType) -> RabbitExchange:
    """Return the exchange the queue is bound to.

    Args:
        kind (ExchangeType): ``TOPIC`` or ``HEADERS``.

    Returns:
        RabbitExchange: The exchange.
    """
    return RabbitExchange(f"orders-{kind.value}", type=kind)


def _queue(kind: ExchangeType) -> RabbitQueue:
    """Return the queue bound under :data:`BINDING` (or any header for headers).

    Args:
        kind (ExchangeType): ``TOPIC`` or ``HEADERS``.

    Returns:
        RabbitQueue: The queue.
    """
    if kind is ExchangeType.HEADERS:
        return RabbitQueue(QUEUE, bind_arguments={"x-match": "any", "kind": "order"})
    return RabbitQueue(QUEUE, routing_key=BINDING)


async def _publish_three(broker: RabbitBroker, kind: ExchangeType) -> None:
    """Publish one message per routing key of :data:`ROUTING_KEYS`.

    Args:
        broker (RabbitBroker): The broker, with its subscriber registered.
        kind (ExchangeType): The exchange type.
    """
    async with TestRabbitBroker(broker) as test_broker:
        for routing_key in ROUTING_KEYS:
            await test_broker.publish(
                {"a": 1},
                routing_key=routing_key,
                exchange=_exchange(kind),
                headers={"kind": "order", "x-published-at": "1.0"},
            )


@pytest.mark.parametrize("kind", [ExchangeType.TOPIC, ExchangeType.HEADERS])
async def test_three_routing_keys_are_one_series(kind: ExchangeType) -> None:
    """Three concrete keys through one binding are one series: the queue."""
    sink = _Sink()
    registry = CollectorRegistry()
    metrics = QueueMetrics(sink=sink, registry=registry, measure_lag=True)
    broker = RabbitBroker(middlewares=[metrics.middleware()])

    @broker.subscriber(_queue(kind), _exchange(kind))
    async def handle(message: dict[str, int]) -> None:
        """Consume.

        Args:
            message (dict[str, int]): The payload.
        """

    await _publish_three(broker, kind)

    assert [name for name, _ in sink.records if name != "queue.lag_ms"] == [
        f"queue.{QUEUE}"
    ] * 3
    assert ("queue.lag_ms", {"channel": QUEUE}) in sink.records
    channels = {
        sample.labels["channel"]
        for family in registry.collect()
        for sample in family.samples
        if "channel" in sample.labels
    }
    assert channels == {QUEUE}


async def test_the_dead_letter_names_the_queue() -> None:
    """The dead letter's ``task_name`` is the queue for every key."""
    letters: list[DeadLetter] = []

    async def sink(dead_letter: DeadLetter, /) -> None:
        """Keep the dead letter.

        Args:
            dead_letter (DeadLetter): The failure.
        """
        letters.append(dead_letter)

    broker = RabbitBroker(
        middlewares=[make_dead_letter_middleware(sink, max_attempts=1)]
    )

    @broker.subscriber(_queue(ExchangeType.TOPIC), _exchange(ExchangeType.TOPIC))
    async def handle(message: dict[str, int]) -> None:
        """Fail.

        Args:
            message (dict[str, int]): The payload.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("boom")

    async with TestRabbitBroker(broker) as test_broker:
        for routing_key in ROUTING_KEYS:
            with pytest.raises(RuntimeError):
                await test_broker.publish(
                    {"a": 1},
                    routing_key=routing_key,
                    exchange=_exchange(ExchangeType.TOPIC),
                )

    assert [letter.task_name for letter in letters] == [QUEUE] * 3


async def test_the_span_names_the_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    """The consume span is named after the queue for every key."""
    names: list[str] = []

    @contextmanager
    def record_span(
        channel: str, headers: dict[str, Any], **options: Any
    ) -> Iterator[None]:
        """Keep the span name.

        Args:
            channel (str): The channel the span is named after.
            headers (dict[str, Any]): Ignored.
            **options (Any): Ignored.

        Yields:
            None: Nothing.
        """
        names.append(channel)
        yield

    monkeypatch.setattr(tracing_module, "consume_span", record_span)
    broker = RabbitBroker(middlewares=[make_tracing_middleware()])

    @broker.subscriber(_queue(ExchangeType.TOPIC), _exchange(ExchangeType.TOPIC))
    async def handle(message: dict[str, int]) -> None:
        """Consume.

        Args:
            message (dict[str, int]): The payload.
        """

    await _publish_three(broker, ExchangeType.TOPIC)

    assert names == [QUEUE] * 3


@pytest.mark.parametrize(
    ("exchange", "queue", "routing_key", "expected"),
    [
        (
            RabbitExchange("orders-direct"),
            RabbitQueue("q1", routing_key="k1"),
            "k1",
            "q1",
        ),
        (
            RabbitExchange("orders-fanout", type=ExchangeType.FANOUT),
            RabbitQueue("q2"),
            "",
            "q2",
        ),
        (None, RabbitQueue("plain"), "plain", "plain"),
    ],
    ids=["direct", "fanout", "default"],
)
async def test_every_exchange_type_reports_the_queue(
    exchange: RabbitExchange | None,
    queue: RabbitQueue,
    routing_key: str,
    expected: str,
) -> None:
    """Direct (binding key differs), fan-out (no key) and default name the queue.

    Before #1182 the direct case reported ``k1`` and the fan-out one
    ``unknown``; the default exchange, where key and queue agree, is unchanged.
    """
    sink = _Sink()
    metrics = QueueMetrics(sink=sink, prometheus=False)
    broker = RabbitBroker(middlewares=[metrics.middleware()])

    @broker.subscriber(queue, exchange)
    async def handle(message: dict[str, int]) -> None:
        """Consume.

        Args:
            message (dict[str, int]): The payload.
        """

    async with TestRabbitBroker(broker) as test_broker:
        await test_broker.publish({"a": 1}, routing_key=routing_key, exchange=exchange)

    assert [name for name, _ in sink.records] == [f"queue.{expected}"]

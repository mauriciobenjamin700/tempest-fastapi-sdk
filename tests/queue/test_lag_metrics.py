"""Publish-to-consume lag measured by ``QueueMetrics`` (#1123)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from faststream.rabbit import RabbitBroker, TestRabbitBroker
from prometheus_client import CollectorRegistry

from tempest_fastapi_sdk.metrics import RecordingSink
from tempest_fastapi_sdk.queue import PUBLISHED_AT_HEADER, MessageBroker, QueueMetrics


def _raw() -> RabbitBroker:
    return RabbitBroker("amqp://guest:guest@localhost:5672/")


async def _roundtrip(metrics: QueueMetrics, *, delay_s: float = 0.0) -> list[str]:
    """Publish one message through the in-memory Rabbit test broker.

    Args:
        metrics (QueueMetrics): The bundle under test.
        delay_s (float): How long the handler sleeps.

    Returns:
        list[str]: The bodies the handler saw.
    """
    broker = _raw()
    mq = MessageBroker(broker)
    mq.enable_metrics(metrics)
    seen: list[str] = []
    done = asyncio.Event()

    @mq.on("orders.paid")
    async def handle(body: str) -> None:
        await asyncio.sleep(delay_s)
        seen.append(body)
        done.set()

    async with TestRabbitBroker(broker):
        await mq.connect()
        await mq.publish("orders.paid", "hello")
        await asyncio.wait_for(done.wait(), timeout=5)
        await mq.disconnect()
    return seen


class TestLag:
    async def test_lag_counts_from_the_publish_header(self) -> None:
        sink = RecordingSink()
        metrics = QueueMetrics(
            sink=sink,
            prometheus=False,
            measure_lag=True,
            clock=lambda: time.time() + 5.0,
        )
        assert await _roundtrip(metrics) == ["hello"]
        lags = [r for r in sink.records if r.key == "queue.lag_ms"]
        assert len(lags) == 1
        assert lags[0].labels == {"channel": "orders.paid"}
        assert 5000.0 <= lags[0].duration_ms < 6000.0

    async def test_the_run_is_recorded_in_the_sink(self) -> None:
        sink = RecordingSink()
        metrics = QueueMetrics(sink=sink, prometheus=False)
        await _roundtrip(metrics, delay_s=0.05)
        runs = [r for r in sink.records if r.key == "queue.orders.paid"]
        assert [r.outcome for r in runs] == ["ok"]
        assert runs[0].duration_ms >= 50.0
        assert not [r for r in sink.records if r.key == "queue.lag_ms"]

    async def test_prometheus_histogram(self) -> None:
        registry = CollectorRegistry()
        metrics = QueueMetrics(
            registry, measure_lag=True, clock=lambda: time.time() + 3.0
        )
        await _roundtrip(metrics)
        total = registry.get_sample_value(
            "queue_message_lag_seconds_sum", {"channel": "orders.paid"}
        )
        assert total is not None
        assert 3.0 <= total < 4.0

    async def test_publish_writes_the_header_over_a_caller_value(self) -> None:
        seen: dict[str, Any] = {}

        class _Recorder:
            async def publish(self, message: Any, channel: Any, **options: Any) -> None:
                seen.update(options)

        mq = MessageBroker(_Recorder())  # type: ignore[arg-type]
        mq._started = True
        before = time.time()
        await mq.publish("orders.paid", {"a": 1}, headers={PUBLISHED_AT_HEADER: "1"})
        stamped = float(seen["headers"][PUBLISHED_AT_HEADER])
        assert before <= stamped <= time.time()

    async def test_message_without_header_records_no_lag(self) -> None:
        from tests.queue.test_reliability import _instantiate, _Message

        sink = RecordingSink()
        metrics = QueueMetrics(sink=sink, prometheus=False, measure_lag=True)

        async def call_next(_: Any) -> str:
            return "ok"

        message = _Message()
        await _instantiate(metrics.middleware(), message).consume_scope(
            call_next, message
        )
        assert [r.key for r in sink.records] == ["queue.orders.paid"]

    async def test_a_failure_reaches_the_sink_as_error(self) -> None:
        from tests.queue.test_reliability import _instantiate, _Message

        sink = RecordingSink()
        metrics = QueueMetrics(sink=sink, prometheus=False)

        async def call_next(_: Any) -> str:
            raise ValueError("boom")

        message = _Message()
        with pytest.raises(ValueError):
            await _instantiate(metrics.middleware(), message).consume_scope(
                call_next, message
            )
        assert [r.outcome for r in sink.records] == ["error"]

    def test_prometheus_off_without_a_sink_is_refused(self) -> None:
        with pytest.raises(ValueError, match="needs a sink"):
            QueueMetrics(prometheus=False)

    def test_skew_is_clamped_at_zero(self) -> None:
        sink = RecordingSink()
        QueueMetrics(sink=sink, prometheus=False).record_lag("c", lag_seconds=-1.0)
        assert sink.records[0].duration_ms == 0.0

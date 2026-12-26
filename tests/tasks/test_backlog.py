"""``QueueBacklogProbe`` gauges against fakeredis and a fake AMQP channel (#1123)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import fakeredis
import pytest
from taskiq import InMemoryBroker
from taskiq_aio_pika import AioPikaBroker
from taskiq_redis import RedisStreamBroker

from tempest_fastapi_sdk.metrics import SINK_LOGGER_NAME, RecordingSink
from tempest_fastapi_sdk.tasks import (
    BACKLOG_KEY,
    OLDEST_AGE_KEY,
    PENDING_KEY,
    QueueBacklogProbe,
    TaskQueue,
)


def _redis_queue() -> tuple[TaskQueue, fakeredis.FakeAsyncRedis]:
    """Build a Redis-stream task queue whose connections go to fakeredis."""
    fake = fakeredis.FakeAsyncRedis()
    broker = RedisStreamBroker("redis://localhost:1/0")
    broker.connection_pool = fake.connection_pool
    return TaskQueue(broker), fake


def _by_key(samples: list[Any]) -> dict[str, Any]:
    return {s.key: s for s in samples}


class TestRedisStreams:
    async def test_backlog_pending_and_oldest_age(self) -> None:
        tq, fake = _redis_queue()

        @tq.task(name="jobs:work")
        async def work() -> None:
            return None

        await tq.broker.startup()
        for _ in range(3):
            await work.enqueue()
        taken = await fake.xreadgroup("taskiq", "worker-1", {"taskiq": ">"}, count=1)
        first_id = taken[0][1][0][0].decode()
        first_seconds = int(first_id.split("-")[0]) / 1000.0

        sink = RecordingSink()
        probe = QueueBacklogProbe(tq, sink=sink, clock=lambda: first_seconds + 5.0)
        samples = _by_key(await probe.probe())

        assert samples[BACKLOG_KEY].value == 2.0
        assert samples[BACKLOG_KEY].labels == {"queue": "taskiq"}
        assert samples[PENDING_KEY].value == 1.0
        assert samples[PENDING_KEY].labels == {"queue": "taskiq", "group": "taskiq"}
        assert samples[OLDEST_AGE_KEY].value == 5.0
        assert [(g.key, g.value) for g in sink.gauges] == [
            (BACKLOG_KEY, 2.0),
            (PENDING_KEY, 1.0),
            (OLDEST_AGE_KEY, 5.0),
        ]
        await fake.aclose()

    async def test_acknowledged_entries_are_not_backlog(self) -> None:
        tq, fake = _redis_queue()

        @tq.task(name="jobs:work")
        async def work() -> None:
            return None

        await tq.broker.startup()
        await work.enqueue()
        taken = await fake.xreadgroup("taskiq", "worker-1", {"taskiq": ">"}, count=1)
        await fake.xack("taskiq", "taskiq", taken[0][1][0][0])

        samples = _by_key(await QueueBacklogProbe(tq, sink=RecordingSink()).probe())
        assert await fake.xlen("taskiq") == 1
        assert samples[BACKLOG_KEY].value == 0.0
        assert samples[PENDING_KEY].value == 0.0
        assert samples[OLDEST_AGE_KEY].value == 0.0
        await fake.aclose()

    async def test_missing_stream_reads_as_empty(self) -> None:
        tq, fake = _redis_queue()
        samples = await QueueBacklogProbe(tq, sink=RecordingSink()).probe()
        assert [(s.key, s.value) for s in samples] == [
            (BACKLOG_KEY, 0.0),
            (PENDING_KEY, 0.0),
            (OLDEST_AGE_KEY, 0.0),
        ]
        await fake.aclose()

    async def test_stream_without_the_group_counts_every_entry(self) -> None:
        tq, fake = _redis_queue()
        await fake.xadd("taskiq", {"data": "x"})
        await fake.xadd("taskiq", {"data": "y"})
        samples = _by_key(await QueueBacklogProbe(tq, sink=RecordingSink()).probe())
        assert samples[BACKLOG_KEY].value == 2.0
        assert samples[PENDING_KEY].value == 0.0
        await fake.aclose()

    @pytest.mark.parametrize("history", [False, True])
    async def test_history_also_records_each_reading(self, history: bool) -> None:
        tq, fake = _redis_queue()
        await fake.xadd("taskiq", {"data": "x"})
        sink = RecordingSink()

        samples = await QueueBacklogProbe(tq, sink=sink, history=history).probe()

        assert len(sink.gauges) == len(samples) == 3
        expected = [(s.key, s.value, dict(s.labels)) for s in samples]
        recorded = [(r.key, r.duration_ms, dict(r.labels)) for r in sink.records]
        assert recorded == (expected if history else [])

    async def test_start_publishes_on_a_timer_and_stop_is_idempotent(self) -> None:
        tq, fake = _redis_queue()
        sink = RecordingSink()
        probe = QueueBacklogProbe(tq, sink=sink, interval_s=0.01)
        await probe.stop()
        probe.start()
        probe.start()
        assert probe.is_running
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5.0
        while len(sink.gauges) < 6 and loop.time() < deadline:
            await asyncio.sleep(0.01)
        await probe.stop()
        await probe.stop()
        assert not probe.is_running
        assert len(sink.gauges) >= 6
        await fake.aclose()


class _BrokenSink:
    def record(self, key: str, duration_ms: float, /, **kwargs: Any) -> None:
        raise RuntimeError("sink down")

    def set_gauge(
        self,
        key: str,
        value: float,
        /,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        raise RuntimeError("sink down")


class TestFailures:
    async def test_a_broken_sink_is_reported_not_raised(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        tq, fake = _redis_queue()
        with caplog.at_level("WARNING", logger=SINK_LOGGER_NAME):
            samples = await QueueBacklogProbe(tq, sink=_BrokenSink()).probe()
        assert len(samples) == 3
        assert [r.name for r in caplog.records] == [SINK_LOGGER_NAME] * 3
        await fake.aclose()

    async def test_a_failing_read_keeps_the_loop_alive(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        tq, fake = _redis_queue()
        probe = QueueBacklogProbe(tq, sink=RecordingSink(), interval_s=0.01)
        calls: list[float] = []

        async def failing(now: float) -> list[Any]:
            calls.append(now)
            raise ConnectionError("redis down")

        probe._read = failing
        with caplog.at_level("ERROR", logger="tempest_fastapi_sdk.tasks.backlog"):
            probe.start()
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 5.0
            while len(calls) < 2 and loop.time() < deadline:
                await asyncio.sleep(0.01)
            await probe.stop()
        assert len(calls) >= 2
        assert "Queue backlog probe failed" in caplog.text
        await fake.aclose()

    def test_in_memory_broker_is_refused(self) -> None:
        with pytest.raises(TypeError, match="in-memory broker"):
            QueueBacklogProbe(TaskQueue(InMemoryBroker()), sink=RecordingSink())

    def test_interval_must_be_positive(self) -> None:
        tq, _ = _redis_queue()
        with pytest.raises(ValueError, match="positive"):
            QueueBacklogProbe(tq, sink=RecordingSink(), interval_s=0)


class _FakeChannel:
    """Answers a passive ``queue.declare`` with a fixed ready count."""

    def __init__(self, counts: dict[str, int]) -> None:
        self.counts = counts
        self.declared: list[tuple[str, bool]] = []

    async def declare_queue(self, name: str, *, passive: bool) -> Any:
        self.declared.append((name, passive))
        return SimpleNamespace(
            declaration_result=SimpleNamespace(message_count=self.counts[name])
        )


class TestRabbitMQ:
    async def test_backlog_is_the_ready_count_of_the_task_queue(self) -> None:
        broker = AioPikaBroker("amqp://guest:guest@localhost:5672/")
        channel = _FakeChannel({"taskiq": 7})
        broker.write_channel = channel  # type: ignore[assignment]
        sink = RecordingSink()
        samples = await QueueBacklogProbe(TaskQueue(broker), sink=sink).probe()
        assert [(s.key, s.value, dict(s.labels)) for s in samples] == [
            (BACKLOG_KEY, 7.0, {"queue": "taskiq"}),
        ]
        assert channel.declared == [("taskiq", True)]

    async def test_before_connect_says_so(self) -> None:
        broker = AioPikaBroker("amqp://guest:guest@localhost:5672/")
        probe = QueueBacklogProbe(TaskQueue(broker), sink=RecordingSink())
        with pytest.raises(RuntimeError, match="connect"):
            await probe.probe()


async def test_probe_accepts_a_raw_taskiq_broker() -> None:
    from taskiq_redis import RedisStreamBroker

    broker = RedisStreamBroker("redis://127.0.0.1:1/0", queue_name="raw")
    middlewares = list(broker.middlewares)

    probe = QueueBacklogProbe(broker, sink=RecordingSink())

    assert probe.is_running is False
    assert list(broker.middlewares) == middlewares

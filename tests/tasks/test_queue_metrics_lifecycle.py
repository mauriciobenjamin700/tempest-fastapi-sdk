"""``enable_metrics`` sink lifecycle and ``schedule_rollup``."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import fakeredis
import pytest
from taskiq import AsyncBroker, TaskiqEvents, TaskiqState

from tempest_fastapi_sdk.metrics import FanOutSink, RecordingSink, RedisLatencyStore
from tempest_fastapi_sdk.tasks import CronEnum, TaskMetrics, TaskQueue, daily


class LifecycleSink(RecordingSink):
    """A sink with the ``start`` / ``stop`` of a buffering store."""

    def __init__(self, log: list[str], name: str = "sink") -> None:
        super().__init__()
        self.log: list[str] = log
        self.name: str = name

    def start(self) -> None:
        self.log.append(f"{self.name}.start")

    async def stop(self) -> None:
        self.log.append(f"{self.name}.stop")


class Resource:
    """A connect/disconnect resource that logs both."""

    def __init__(self, log: list[str], name: str = "redis") -> None:
        self.log: list[str] = log
        self.name: str = name

    async def connect(self) -> None:
        self.log.append(f"{self.name}.connect")

    async def disconnect(self) -> None:
        self.log.append(f"{self.name}.disconnect")


def metrics(sink: RecordingSink) -> TaskMetrics:
    return TaskMetrics(sink=sink, prometheus=False)


async def run_worker(broker: AsyncBroker) -> None:
    state = TaskiqState()
    for event in (TaskiqEvents.WORKER_STARTUP, TaskiqEvents.WORKER_SHUTDOWN):
        for handler in broker.event_handlers[event]:
            outcome = handler(state)
            if outcome is not None:
                await outcome


def distributed_queue(
    resources: Mapping[str, Resource] | None = None,
) -> TaskQueue:
    from taskiq_redis import RedisStreamBroker

    broker = RedisStreamBroker("redis://127.0.0.1:1/0")
    return TaskQueue(broker, resources=list((resources or {}).values()))


async def test_sink_stops_before_any_resource_disconnects() -> None:
    log: list[str] = []
    tq = distributed_queue({"db": Resource(log, "db")})
    tq.enable_metrics(
        metrics(LifecycleSink(log)), resources=[Resource(log)], manage_sink=True
    )

    await run_worker(tq.broker)

    assert log == [
        "db.connect",
        "redis.connect",
        "sink.start",
        "sink.stop",
        "db.disconnect",
        "redis.disconnect",
    ]


async def test_every_member_of_a_fan_out_sink_is_managed() -> None:
    log: list[str] = []
    tq = distributed_queue()
    sink = FanOutSink(LifecycleSink(log, "a"), RecordingSink(), LifecycleSink(log, "b"))
    tq.enable_metrics(TaskMetrics(sink=sink, prometheus=False), manage_sink=True)

    await run_worker(tq.broker)

    assert log == ["a.start", "b.start", "b.stop", "a.stop"]


async def test_the_sink_is_left_alone_by_default() -> None:
    log: list[str] = []
    tq = distributed_queue()
    tq.enable_metrics(metrics(LifecycleSink(log)))

    await run_worker(tq.broker)

    assert log == []


async def test_in_memory_broker_leaves_resources_and_sink_to_the_app() -> None:
    log: list[str] = []
    tq = TaskQueue.memory()
    tq.enable_metrics(
        metrics(LifecycleSink(log)), resources=[Resource(log)], manage_sink=True
    )

    await tq.connect()
    await tq.disconnect()

    assert log == []


@pytest.mark.parametrize("manage_sink", [False, True])
async def test_hand_written_store_hooks_keep_working(manage_sink: bool) -> None:
    redis = fakeredis.FakeAsyncRedis()
    store = RedisLatencyStore(redis, flush_interval_s=3600)
    loops: list[object] = []
    running: list[bool] = []

    def flush_tasks() -> list[object]:
        return [
            task
            for task in asyncio.all_tasks()
            if getattr(task.get_coro(), "__qualname__", "") == "RedisLatencyStore._run"
            and not task.done()
        ]

    tq = distributed_queue()
    tq.on_startup(store.start)

    @tq.on_startup
    def count() -> None:
        loops.extend(flush_tasks())

    tq.enable_metrics(
        TaskMetrics(sink=store, prometheus=False), manage_sink=manage_sink
    )

    @tq.on_startup
    def count_again() -> None:
        running.append(len(flush_tasks()) == 1)
        store.record("tasks.work", 5.0)

    tq.on_shutdown(store.stop)

    await run_worker(tq.broker)

    assert len(loops) == 1
    assert running == [True]
    assert flush_tasks() == []
    summary = await store.summarize(
        "tasks.work",
        start=datetime.now(UTC) - timedelta(minutes=5),
        end=datetime.now(UTC) + timedelta(minutes=5),
    )
    assert summary.count == 1


class FakeRollup:
    """The two methods ``schedule_rollup`` calls."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def flush(self) -> int:
        self.calls.append("flush")
        return 3

    async def purge(self) -> int:
        self.calls.append("purge")
        return 1


async def test_schedule_rollup_registers_both_crons() -> None:
    tq = TaskQueue.memory()
    rollup = FakeRollup()
    tq.schedule_rollup(
        rollup, flush_cron=CronEnum.EVERY_15_MINUTES, purge_cron=daily(hour=4)
    )
    flush = tq.broker.find_task("latency_rollup:flush")
    purge = tq.broker.find_task("latency_rollup:purge")
    assert flush is not None and purge is not None
    assert flush.labels["schedule"] == [{"cron": "*/15 * * * *"}]
    assert purge.labels["schedule"] == [{"cron": "0 4 * * *"}]

    await tq.connect()
    result = await (await flush.kiq()).wait_result(timeout=5)
    await (await purge.kiq()).wait_result(timeout=5)
    await tq.disconnect()

    assert result.return_value == 3
    assert rollup.calls == ["flush", "purge"]


async def test_schedule_rollup_without_purge_and_with_offset() -> None:
    tq = TaskQueue.memory()
    tq.schedule_rollup(
        FakeRollup(), purge_cron=None, cron_offset="-03:00", name="routes"
    )
    flush = tq.broker.find_task("routes:flush")
    assert flush is not None
    assert flush.labels["schedule"][0]["cron_offset"] is not None
    assert tq.broker.find_task("routes:purge") is None


async def test_schedule_rollup_refuses_a_name_already_taken() -> None:
    tq = TaskQueue.memory()
    tq.schedule_rollup(FakeRollup())
    with pytest.raises(ValueError, match="latency_rollup"):
        tq.schedule_rollup(FakeRollup())

"""Queue wait and scheduler delay measured by ``TaskMetrics`` (#1123)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from prometheus_client import CollectorRegistry
from taskiq import InMemoryBroker
from taskiq.message import BrokerMessage
from taskiq.scheduler.scheduled_task import ScheduledTask

from tempest_fastapi_sdk.metrics import RecordingSink
from tempest_fastapi_sdk.tasks import (
    ENQUEUED_AT_LABEL,
    SCHEDULED_FOR_LABEL,
    AsyncTaskScheduler,
    TaskMetrics,
    TaskQueue,
)
from tempest_fastapi_sdk.tasks._schedule_stamp import StampingTaskiqScheduler


class _HoldingBroker(InMemoryBroker):
    """In-memory broker that holds every send until :meth:`release`.

    The plain in-memory broker runs a task the moment it is sent, so
    nothing ever waits; holding the messages lets the test put a real
    interval between the enqueue and the execution.
    """

    def __init__(self) -> None:
        super().__init__()
        self.held: list[BrokerMessage] = []

    async def kick(self, message: BrokerMessage) -> None:
        self.held.append(message)

    async def release(self) -> None:
        held, self.held = self.held, []
        for message in held:
            await super().kick(message)


def _waits(sink: RecordingSink) -> list[float]:
    return [r.duration_ms for r in sink.records if r.key == "tasks.wait_ms"]


class TestWait:
    async def test_records_the_real_time_spent_in_the_queue(self) -> None:
        """The wait is the execution reading minus the enqueue stamp.

        The clock reads ``time.monotonic`` shifted to the epoch and records
        every reading. The default ``time.time`` is the wall clock, which on
        a WSL2 host jumps forward by seconds with no stall at all (#1181,
        #1189), so the measured wait would carry the jump. Checked against
        the readings themselves, the wait is exact under any clock jump, and
        the held 0.3 s is a lower bound on a clock that cannot jump.
        """
        offset = time.time() - time.monotonic()
        readings: list[float] = []

        def clock() -> float:
            readings.append(offset + time.monotonic())
            return readings[-1]

        sink = RecordingSink()
        broker = _HoldingBroker()
        tq = TaskQueue(broker)
        tq.enable_metrics(
            TaskMetrics(sink=sink, prometheus=False, measure_wait=True, clock=clock)
        )

        @tq.task(name="jobs:slow_to_start")
        async def job() -> str:
            return "done"

        await tq.connect()
        handle = await job.enqueue()
        await asyncio.sleep(0.3)
        await broker.release()
        await handle.wait_result(timeout=5)
        await tq.disconnect()

        waits = [r for r in sink.records if r.key == "tasks.wait_ms"]
        assert len(waits) == 1
        assert waits[0].labels == {"task": "jobs:slow_to_start"}
        assert waits[0].duration_ms >= 300.0
        assert waits[0].duration_ms == pytest.approx(
            (readings[-1] - readings[0]) * 1000.0, abs=1e-6
        )

    async def test_a_raw_kiq_is_stamped_too(self) -> None:
        sink = RecordingSink()
        broker = _HoldingBroker()
        tq = TaskQueue(broker)
        tq.enable_metrics(TaskMetrics(sink=sink, prometheus=False, measure_wait=True))

        @tq.task(name="jobs:raw")
        async def job() -> None:
            return None

        await tq.connect()
        await job.taskiq_task.kiq()
        message = broker.formatter.loads(broker.held[0].message)
        assert isinstance(message.labels[ENQUEUED_AT_LABEL], float)
        await broker.release()
        await asyncio.wait_for(_until(lambda: bool(_waits(sink))), timeout=5)
        await tq.disconnect()

    async def test_prometheus_histogram(self) -> None:
        registry = CollectorRegistry()
        now = [1_000.0]
        broker = _HoldingBroker()
        tq = TaskQueue(broker)
        tq.enable_metrics(
            TaskMetrics(registry=registry, measure_wait=True, clock=lambda: now[0])
        )

        @tq.task(name="jobs:p")
        async def job() -> None:
            return None

        await tq.connect()
        handle = await job.enqueue()
        now[0] = 1_004.0
        await broker.release()
        await handle.wait_result(timeout=5)
        await tq.disconnect()
        total = registry.get_sample_value("tasks_wait_seconds_sum", {"task": "jobs:p"})
        assert total == 4.0

    async def test_off_by_default(self) -> None:
        sink = RecordingSink()
        broker = _HoldingBroker()
        tq = TaskQueue(broker)
        tq.enable_metrics(TaskMetrics(sink=sink, prometheus=False))

        @tq.task(name="jobs:quiet")
        async def job() -> None:
            return None

        await tq.connect()
        handle = await job.enqueue()
        message = broker.formatter.loads(broker.held[0].message)
        assert ENQUEUED_AT_LABEL not in message.labels
        await broker.release()
        await handle.wait_result(timeout=5)
        await tq.disconnect()
        assert [r.key for r in sink.records] == ["tasks.jobs:quiet"]

    def test_clock_skew_is_clamped_at_zero(self) -> None:
        sink = RecordingSink()
        metrics = TaskMetrics(sink=sink, prometheus=False, measure_wait=True)
        metrics.record_wait("t", wait_seconds=-2.0)
        assert sink.records[0].duration_ms == 0.0

    @pytest.mark.parametrize("raw", ["12.5", 12.5, b"12.5"])
    def test_label_read_back_in_any_form(self, raw: object) -> None:
        from tempest_fastapi_sdk.tasks.observability import _label_epoch

        assert _label_epoch(raw) == 12.5

    @pytest.mark.parametrize("raw", [None, "nan", "x", True, [1]])
    def test_unreadable_label_is_absent(self, raw: object) -> None:
        from tempest_fastapi_sdk.tasks.observability import _label_epoch

        assert _label_epoch(raw) is None


async def _until(predicate: Callable[[], bool]) -> None:
    while not predicate():
        await asyncio.sleep(0.01)


def _delays(sink: RecordingSink) -> list[float]:
    return [r.duration_ms for r in sink.records if r.key == "tasks.schedule_delay_ms"]


class TestScheduleDelay:
    async def _fire(
        self,
        task: ScheduledTask,
        *,
        scheduler_at: float,
        sent_at: float,
    ) -> RecordingSink:
        sink = RecordingSink()
        broker = InMemoryBroker()
        tq = TaskQueue(broker)
        tq.enable_metrics(
            TaskMetrics(
                sink=sink,
                prometheus=False,
                measure_schedule_delay=True,
                clock=lambda: sent_at,
            )
        )

        @tq.task(name="jobs:tick")
        async def tick() -> None:
            return None

        scheduler = AsyncTaskScheduler(broker, clock=lambda: scheduler_at)
        await tq.connect()
        await scheduler.scheduler.on_ready(scheduler.sources[0], task)
        await tq.disconnect()
        return sink

    async def test_cron_counts_from_the_start_of_the_matched_minute(self) -> None:
        minute = 60.0 * 29_000_000
        task = ScheduledTask(
            task_name="jobs:tick", labels={}, args=[], kwargs={}, cron="* * * * *"
        )
        sink = await self._fire(task, scheduler_at=minute + 42.0, sent_at=minute + 45.0)
        assert _delays(sink) == [45_000.0]
        assert sink.records[0].labels == {"task": "jobs:tick"}

    async def test_cron_offset_timedelta_shifts_the_minute(self) -> None:
        minute = 60.0 * 29_000_000
        task = ScheduledTask(
            task_name="jobs:tick",
            labels={},
            args=[],
            kwargs={},
            cron="* * * * *",
            cron_offset=timedelta(seconds=30),
        )
        sink = await self._fire(task, scheduler_at=minute + 40.0, sent_at=minute + 40.0)
        assert _delays(sink) == [10_000.0]

    async def test_time_schedule_counts_from_its_datetime(self) -> None:
        due = datetime(2026, 12, 21, 17, 0, tzinfo=UTC)
        task = ScheduledTask(
            task_name="jobs:tick", labels={}, args=[], kwargs={}, time=due
        )
        sink = await self._fire(
            task,
            scheduler_at=due.timestamp() + 240.0,
            sent_at=due.timestamp() + 240.0,
        )
        assert _delays(sink) == [240_000.0]

    async def test_naive_time_is_read_as_utc(self) -> None:
        due = datetime(2026, 12, 21, 17, 0)
        task = ScheduledTask(
            task_name="jobs:tick", labels={}, args=[], kwargs={}, time=due
        )
        aware = due.replace(tzinfo=UTC).timestamp()
        sink = await self._fire(task, scheduler_at=aware + 1.0, sent_at=aware + 1.0)
        assert _delays(sink) == [1000.0]

    async def test_off_by_default(self) -> None:
        sink = RecordingSink()
        broker = InMemoryBroker()
        tq = TaskQueue(broker)
        tq.enable_metrics(TaskMetrics(sink=sink, prometheus=False))

        @tq.task(name="jobs:tick")
        async def tick() -> None:
            return None

        scheduler = AsyncTaskScheduler(broker)
        await tq.connect()
        task = ScheduledTask(
            task_name="jobs:tick", labels={}, args=[], kwargs={}, cron="* * * * *"
        )
        await scheduler.scheduler.on_ready(scheduler.sources[0], task)
        await tq.disconnect()
        assert _delays(sink) == []

    def test_interval_first_firing_has_no_due_time(self) -> None:
        scheduler = StampingTaskiqScheduler(InMemoryBroker(), [], clock=lambda: 0.0)
        task = ScheduledTask(
            task_name="t", labels={}, args=[], kwargs={}, interval=timedelta(seconds=5)
        )
        assert scheduler.due_time(task, 100.0) is None
        assert scheduler.due_time(task, 106.5) == 105.0

    async def test_a_retry_is_not_a_late_firing(self) -> None:
        sink = RecordingSink()
        metrics = TaskMetrics(
            sink=sink, prometheus=False, measure_schedule_delay=True, clock=lambda: 9.0
        )
        middleware = metrics.middleware()
        from taskiq.message import TaskiqMessage

        message = TaskiqMessage(
            task_id="1",
            task_name="t",
            labels={SCHEDULED_FOR_LABEL: 1.0, "_retries": 1},
            args=[],
            kwargs={},
        )
        middleware.post_send(message)
        assert _delays(sink) == []

    async def test_the_real_scheduler_loop_stamps_an_interval_task(self) -> None:
        """TaskIQ's own loop fires the interval, and the delay is the stamp's.

        Both clocks read ``time.monotonic`` shifted to the epoch, and record
        every reading. The default ``time.time`` is the wall clock, which on
        a WSL2 host jumps forward by seconds with no stall at all (#1181:
        the old ``delay < 2000`` bound failed with 3585 and 3586 ms, the
        size of the jump), and how late the loop wakes up is the runner's
        load, not the SDK's. So the delay is checked against the readings
        themselves: the second firing is due one interval after the first,
        and the recorded delay is the send's reading minus that, clamped at
        zero — exact under any load or clock jump.
        """
        offset = time.time() - time.monotonic()
        fired_at: list[float] = []
        sent_at: list[float] = []

        def scheduler_clock() -> float:
            fired_at.append(offset + time.monotonic())
            return fired_at[-1]

        def metrics_clock() -> float:
            sent_at.append(offset + time.monotonic())
            return sent_at[-1]

        sink = RecordingSink()
        broker = InMemoryBroker()
        tq = TaskQueue(broker)
        tq.enable_metrics(
            TaskMetrics(
                sink=sink,
                prometheus=False,
                measure_schedule_delay=True,
                clock=metrics_clock,
            )
        )

        @tq.interval(1, name="jobs:every_second")
        async def every_second() -> None:
            return None

        scheduler = tq.scheduler
        assert isinstance(scheduler, StampingTaskiqScheduler)
        scheduler.clock = scheduler_clock

        await tq.connect()
        await tq.start_scheduler()
        try:
            await asyncio.wait_for(_until(lambda: bool(_delays(sink))), timeout=30)
        finally:
            await tq.stop_scheduler()
            await tq.disconnect()
        expected = max(0.0, sent_at[0] - (fired_at[0] + 1.0)) * 1000.0
        assert _delays(sink)[0] == pytest.approx(expected, abs=1e-6)

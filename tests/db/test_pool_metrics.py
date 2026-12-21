"""Tests for tempest_fastapi_sdk.db.pool_metrics (``PoolMetrics``)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Iterator, Mapping
from pathlib import Path

import pytest
from pydantic import JsonValue
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool, NullPool, QueuePool, StaticPool

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.db import (
    POOL_HOLD_KEY,
    POOL_IDLE_KEY,
    POOL_IN_USE_KEY,
    POOL_OVERFLOW_KEY,
    POOL_SIZE_KEY,
    POOL_TIMEOUTS_KEY,
    POOL_WAIT_KEY,
    PoolMetrics,
    PoolSnapshot,
    current_pool_wait_ms,
    track_pool_wait,
)
from tempest_fastapi_sdk.metrics import (
    SINK_LOGGER_NAME,
    MetricRecord,
    RecordingSink,
)

HOLD_SECONDS: float = 0.3
"""How long the first task keeps the only connection in the contention tests."""


def _records(sink: RecordingSink, key: str) -> list[MetricRecord]:
    """Return the records of one key.

    Args:
        sink (RecordingSink): The sink to read.
        key (str): The series key.

    Returns:
        list[MetricRecord]: The records with that key, oldest first.
    """
    return [record for record in sink.records if record.key == key]


@pytest.fixture
def queue_engine(tmp_path: Path) -> Iterator[Engine]:
    """Yield a sync SQLite file engine on a ``QueuePool`` of 2 + 1 overflow.

    Args:
        tmp_path (Path): Per-test directory for the database file.

    Yields:
        Engine: The engine, disposed on teardown.
    """
    engine = create_engine(
        f"sqlite:///{tmp_path / 'pool.db'}",
        poolclass=QueuePool,
        pool_size=2,
        max_overflow=1,
        pool_timeout=0.2,
    )
    yield engine
    engine.dispose()


def _tiny_async_engine(tmp_path: Path, pool_timeout: float) -> AsyncEngine:
    """Build an aiosqlite file engine with exactly one pooled connection.

    Args:
        tmp_path (Path): Per-test directory for the database file.
        pool_timeout (float): Seconds a second caller waits before
            ``TimeoutError``.

    Returns:
        AsyncEngine: ``pool_size=1``, ``max_overflow=0``.
    """
    return create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'tiny.db'}",
        poolclass=AsyncAdaptedQueuePool,
        pool_size=1,
        max_overflow=0,
        pool_timeout=pool_timeout,
    )


@pytest.fixture
async def tiny_async_engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    """Yield a one-connection engine whose second caller times out at 0.2 s.

    Args:
        tmp_path (Path): Per-test directory for the database file.

    Yields:
        AsyncEngine: The engine, disposed on teardown.
    """
    engine = _tiny_async_engine(tmp_path, pool_timeout=0.2)
    yield engine
    await engine.dispose()


@pytest.fixture
async def patient_async_engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    """Yield a one-connection engine whose second caller waits up to 5 s.

    Args:
        tmp_path (Path): Per-test directory for the database file.

    Yields:
        AsyncEngine: The engine, disposed on teardown.
    """
    engine = _tiny_async_engine(tmp_path, pool_timeout=5.0)
    yield engine
    await engine.dispose()


class TestConstruction:
    def test_rejects_a_non_positive_interval(self, queue_engine: Engine) -> None:
        with pytest.raises(ValueError, match="sample_interval_s"):
            PoolMetrics(queue_engine, sink=RecordingSink(), sample_interval_s=0)

    def test_rejects_a_negative_hold_limit(self, queue_engine: Engine) -> None:
        with pytest.raises(ValueError, match="warn_hold_above_ms"):
            PoolMetrics(queue_engine, sink=RecordingSink(), warn_hold_above_ms=-1)


class TestGauges:
    def test_sample_follows_checkouts_and_overflow(self, queue_engine: Engine) -> None:
        sink = RecordingSink()
        meter = PoolMetrics(queue_engine, sink=sink)
        meter.attach()
        assert meter.sample() == PoolSnapshot(size=2, in_use=0, idle=0, overflow=0)
        first = queue_engine.connect()
        second = queue_engine.connect()
        third = queue_engine.connect()
        assert meter.sample() == PoolSnapshot(size=2, in_use=3, idle=0, overflow=1)
        third.close()
        assert meter.sample() == PoolSnapshot(size=2, in_use=2, idle=1, overflow=1)
        first.close()
        second.close()
        gauges = {(g.key, g.value) for g in sink.gauges[-4:]}
        assert gauges == {
            (POOL_SIZE_KEY, 2.0),
            (POOL_IN_USE_KEY, 2.0),
            (POOL_IDLE_KEY, 1.0),
            (POOL_OVERFLOW_KEY, 1.0),
        }
        meter.detach()

    def test_labels_reach_every_series(self, queue_engine: Engine) -> None:
        sink = RecordingSink()
        meter = PoolMetrics(queue_engine, sink=sink, labels={"db": "primary"})
        meter.attach()
        with queue_engine.connect() as conn:
            conn.execute(text("select 1"))
        meter.sample()
        meter.detach()
        assert sink.records
        assert all(r.labels == {"db": "primary"} for r in sink.records)
        assert all(g.labels == {"db": "primary"} for g in sink.gauges)

    async def test_loop_samples_until_stopped(self, queue_engine: Engine) -> None:
        sink = RecordingSink()
        async with PoolMetrics(
            queue_engine, sink=sink, sample_interval_s=0.01
        ) as meter:
            assert meter.attached
            assert meter.sampling
            deadline = time.monotonic() + 5.0
            while len(sink.gauges) < 8 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            assert len(sink.gauges) >= 8
        assert not meter.sampling
        assert not meter.attached
        count = len(sink.gauges)
        await asyncio.sleep(0.05)
        assert len(sink.gauges) == count

    async def test_start_and_stop_are_idempotent(self, queue_engine: Engine) -> None:
        meter = PoolMetrics(queue_engine, sink=RecordingSink(), sample_interval_s=1)
        await meter.start()
        task = meter._task
        await meter.start()
        assert meter._task is task
        await meter.stop()
        await meter.stop()
        meter.detach()
        assert not meter.sampling


class TestWait:
    def test_every_acquisition_is_recorded(self, queue_engine: Engine) -> None:
        sink = RecordingSink()
        meter = PoolMetrics(queue_engine, sink=sink)
        meter.attach()
        for _ in range(3):
            with queue_engine.connect() as conn:
                conn.execute(text("select 1"))
        meter.detach()
        waits = _records(sink, POOL_WAIT_KEY)
        assert len(waits) == 3
        assert all(r.outcome == "ok" and r.duration_ms >= 0 for r in waits)

    async def test_contention_measures_the_real_wait(
        self, patient_async_engine: AsyncEngine
    ) -> None:
        tiny_async_engine = patient_async_engine
        sink = RecordingSink()
        meter = PoolMetrics(tiny_async_engine, sink=sink)
        meter.attach()
        holding = asyncio.Event()
        results: dict[str, float] = {}

        async def holder() -> None:
            with track_pool_wait():
                async with tiny_async_engine.connect() as conn:
                    await conn.execute(text("select 1"))
                    holding.set()
                    await asyncio.sleep(HOLD_SECONDS)
                results["holder"] = current_pool_wait_ms()

        async def waiter() -> None:
            await holding.wait()
            with track_pool_wait():
                async with tiny_async_engine.connect() as conn:
                    await conn.execute(text("select 1"))
                results["waiter"] = current_pool_wait_ms()

        await asyncio.gather(holder(), waiter())
        meter.detach()
        waits = sorted(r.duration_ms for r in _records(sink, POOL_WAIT_KEY))
        assert len(waits) == 2
        assert waits[-1] >= HOLD_SECONDS * 1000 * 0.8
        assert results["waiter"] >= HOLD_SECONDS * 1000 * 0.8
        assert results["holder"] < HOLD_SECONDS * 1000 * 0.5
        assert _records(sink, POOL_TIMEOUTS_KEY) == []

    async def test_pool_timeout_is_recorded(
        self, tiny_async_engine: AsyncEngine
    ) -> None:
        sink = RecordingSink()
        meter = PoolMetrics(tiny_async_engine, sink=sink)
        meter.attach()
        async with tiny_async_engine.connect() as conn:
            await conn.execute(text("select 1"))
            with track_pool_wait():
                with pytest.raises(PoolTimeoutError):
                    async with tiny_async_engine.connect():
                        pass
                waited = current_pool_wait_ms()
        meter.detach()
        timeouts = _records(sink, POOL_TIMEOUTS_KEY)
        assert len(timeouts) == 1
        assert timeouts[0].outcome == "timeout"
        assert timeouts[0].duration_ms >= 150
        assert [r.outcome for r in _records(sink, POOL_WAIT_KEY)] == ["ok", "timeout"]
        assert waited == pytest.approx(timeouts[0].duration_ms)

    def test_wait_is_added_to_every_enclosing_scope(self, queue_engine: Engine) -> None:
        meter = PoolMetrics(queue_engine, sink=RecordingSink())
        meter.attach()
        assert current_pool_wait_ms() == 0.0
        with track_pool_wait():
            queue_engine.connect().close()
            outer_before = current_pool_wait_ms()
            with track_pool_wait():
                queue_engine.connect().close()
                inner = current_pool_wait_ms()
            outer_after = current_pool_wait_ms()
        meter.detach()
        assert outer_before > 0.0
        assert inner > 0.0
        assert outer_after == pytest.approx(outer_before + inner)
        assert current_pool_wait_ms() == 0.0

    def test_dispose_keeps_the_new_pool_instrumented(
        self, queue_engine: Engine
    ) -> None:
        sink = RecordingSink()
        meter = PoolMetrics(queue_engine, sink=sink)
        meter.attach()
        queue_engine.connect().close()
        old_pool = queue_engine.pool
        queue_engine.dispose()
        assert queue_engine.pool is not old_pool
        queue_engine.connect().close()
        meter.detach()
        assert len(_records(sink, POOL_WAIT_KEY)) == 2
        assert "connect" not in queue_engine.pool.__dict__


class TestHold:
    def test_hold_time_is_recorded_and_warned(
        self, queue_engine: Engine, caplog: pytest.LogCaptureFixture
    ) -> None:
        sink = RecordingSink()
        meter = PoolMetrics(queue_engine, sink=sink, warn_hold_above_ms=50)
        meter.attach()
        with caplog.at_level(logging.WARNING, "tempest_fastapi_sdk.db.pool_metrics"):
            with queue_engine.connect():
                time.sleep(0.1)
            with queue_engine.connect():
                pass
        meter.detach()
        holds = [r.duration_ms for r in _records(sink, POOL_HOLD_KEY)]
        assert len(holds) == 2
        assert holds[0] >= 100
        warnings = [
            r for r in caplog.records if r.name == "tempest_fastapi_sdk.db.pool_metrics"
        ]
        assert len(warnings) == 1
        assert warnings[0].pool_hold_ms >= 100


class TestPoolsWithoutCounters:
    @pytest.mark.parametrize("poolclass", [NullPool, StaticPool])
    def test_degrades_to_wait_and_hold(
        self, tmp_path: Path, poolclass: type[NullPool] | type[StaticPool]
    ) -> None:
        engine = create_engine(f"sqlite:///{tmp_path / 'x.db'}", poolclass=poolclass)
        sink = RecordingSink()
        meter = PoolMetrics(engine, sink=sink)
        meter.attach()
        with engine.connect() as conn:
            conn.execute(text("select 1"))
        assert meter.snapshot() is None
        assert meter.sample() is None
        meter.detach()
        engine.dispose()
        assert sink.gauges == []
        assert len(_records(sink, POOL_WAIT_KEY)) == 1
        assert len(_records(sink, POOL_HOLD_KEY)) == 1
        assert _records(sink, POOL_TIMEOUTS_KEY) == []


class TestAttach:
    def test_attach_and_detach_are_idempotent(self, queue_engine: Engine) -> None:
        sink = RecordingSink()
        meter = PoolMetrics(queue_engine, sink=sink)
        meter.detach()
        meter.attach()
        meter.attach()
        assert meter.attached
        queue_engine.connect().close()
        assert len(_records(sink, POOL_WAIT_KEY)) == 1
        assert len(_records(sink, POOL_HOLD_KEY)) == 1
        meter.detach()
        meter.detach()
        assert not meter.attached
        assert "connect" not in queue_engine.pool.__dict__
        queue_engine.connect().close()
        assert len(sink.records) == 2


class _BrokenSink:
    """A sink whose every call raises."""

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
        """Raise.

        Args:
            key (str): Ignored.
            duration_ms (float): Ignored.
            outcome (str): Ignored.
            labels (Mapping[str, str] | None): Ignored.
            exemplar (Mapping[str, JsonValue] | None): Ignored.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("sink down")

    def set_gauge(
        self,
        key: str,
        value: float,
        /,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        """Raise.

        Args:
            key (str): Ignored.
            value (float): Ignored.
            labels (Mapping[str, str] | None): Ignored.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("sink down")


class TestBrokenSink:
    def test_a_raising_sink_never_reaches_the_caller(
        self, queue_engine: Engine, caplog: pytest.LogCaptureFixture
    ) -> None:
        meter = PoolMetrics(queue_engine, sink=_BrokenSink())
        meter.attach()
        with caplog.at_level(logging.WARNING, SINK_LOGGER_NAME):
            with queue_engine.connect() as conn:
                assert conn.execute(text("select 1")).scalar() == 1
            assert meter.sample() is not None
        meter.detach()
        sink_lines = [r for r in caplog.records if r.name == SINK_LOGGER_NAME]
        assert len(sink_lines) == 3


class TestDatabaseManager:
    async def test_manager_sessions_go_through_the_timer(self, tmp_path: Path) -> None:
        db = AsyncDatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'm.db'}")
        await db.connect()
        sink = RecordingSink()
        try:
            async with PoolMetrics(db.engine, sink=sink, sample_interval_s=60) as meter:
                async with db.get_session_context() as session:
                    await session.execute(text("select 1"))
                snapshot = meter.snapshot()
        finally:
            await db.disconnect()
        assert snapshot is not None
        assert len(_records(sink, POOL_WAIT_KEY)) == 1
        assert len(_records(sink, POOL_HOLD_KEY)) == 1

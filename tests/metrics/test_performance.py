"""Tests for :class:`tempest_fastapi_sdk.metrics.PerformanceMetrics` (#1157)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import fakeredis
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tempest_fastapi_sdk.core import LoopLagMonitor
from tempest_fastapi_sdk.db import QueryCounter, current_query_stats, track_queries
from tempest_fastapi_sdk.metrics import (
    AttachableCollector,
    BackgroundCollector,
    PerformanceMetrics,
    RedisLatencyStore,
)


class _Journal:
    """Shared, ordered log of the calls the fakes receive."""

    def __init__(self) -> None:
        """Start empty."""
        self.calls: list[str] = []


class _Counter:
    """Fake ``attach``/``detach`` collector."""

    def __init__(self, journal: _Journal, name: str) -> None:
        """Bind the journal.

        Args:
            journal (_Journal): Where calls are logged.
            name (str): Name used in the log.
        """
        self.journal: _Journal = journal
        self.name: str = name

    def attach(self) -> None:
        """Log the call."""
        self.journal.calls.append(f"attach:{self.name}")

    def detach(self) -> None:
        """Log the call."""
        self.journal.calls.append(f"detach:{self.name}")


class _Background:
    """Fake ``start``/``async stop`` collector."""

    def __init__(
        self, journal: _Journal, name: str, *, fail_stop: bool = False
    ) -> None:
        """Bind the journal.

        Args:
            journal (_Journal): Where calls are logged.
            name (str): Name used in the log.
            fail_stop (bool): Raise from :meth:`stop`.
        """
        self.journal: _Journal = journal
        self.name: str = name
        self.fail_stop: bool = fail_stop

    def start(self) -> None:
        """Log the call."""
        self.journal.calls.append(f"start:{self.name}")

    async def stop(self) -> None:
        """Log the call.

        Raises:
            RuntimeError: When built with ``fail_stop``.
        """
        self.journal.calls.append(f"stop:{self.name}")
        if self.fail_stop:
            raise RuntimeError(f"{self.name} failed")


def _metrics(journal: _Journal, **options: bool) -> PerformanceMetrics:
    """Build metrics over fakes.

    Args:
        journal (_Journal): Where the fakes log.
        **options (bool): ``enabled`` and ``fail_store``.

    Returns:
        PerformanceMetrics: The object under test.
    """
    return PerformanceMetrics(
        store=_Background(journal, "store", fail_stop=options.get("fail_store", False)),
        counters=[_Counter(journal, "queries"), _Counter(journal, "pool")],
        monitors=[_Background(journal, "loop")],
        enabled=options.get("enabled", True),
    )


class TestOrder:
    """Start and stop run in the order the collection needs."""

    async def test_start_then_stop(self) -> None:
        journal = _Journal()
        metrics = _metrics(journal)
        metrics.start()
        assert metrics.started
        await metrics.stop()
        assert journal.calls == [
            "attach:queries",
            "attach:pool",
            "start:store",
            "start:loop",
            "stop:loop",
            "stop:store",
            "detach:pool",
            "detach:queries",
        ]
        assert not metrics.started

    async def test_idempotent(self) -> None:
        journal = _Journal()
        metrics = _metrics(journal)
        await metrics.stop()
        metrics.start()
        metrics.start()
        await metrics.stop()
        await metrics.stop()
        assert journal.calls.count("attach:queries") == 1
        assert journal.calls.count("stop:store") == 1

    async def test_disabled_is_a_no_op(self) -> None:
        journal = _Journal()
        metrics = _metrics(journal, enabled=False)
        async with metrics.lifespan():
            assert not metrics.started
        assert journal.calls == []

    async def test_a_failing_stop_still_detaches(self) -> None:
        journal = _Journal()
        metrics = _metrics(journal, fail_store=True)
        metrics.start()
        with pytest.raises(RuntimeError, match="store failed"):
            await metrics.stop()
        assert journal.calls[-2:] == ["detach:pool", "detach:queries"]

    async def test_async_with(self) -> None:
        journal = _Journal()
        async with _metrics(journal) as metrics:
            assert metrics.started
        assert journal.calls[-1] == "detach:queries"


async def test_real_collectors_match_the_protocols_and_flush_on_stop() -> None:
    """QueryCounter, RedisLatencyStore and LoopLagMonitor run under it."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    redis = fakeredis.FakeAsyncRedis()
    store = RedisLatencyStore(redis, flush_interval_s=3600)  # type: ignore[arg-type]
    counter = QueryCounter(engine)
    monitor = LoopLagMonitor(sink=store, block_threshold_ms=None)
    counters: list[AttachableCollector] = [counter]
    monitors: list[BackgroundCollector] = [monitor]
    try:
        async with PerformanceMetrics(
            store=store, counters=counters, monitors=monitors
        ).lifespan():
            assert counter.attached
            assert monitor.is_running
            with track_queries():
                async with engine.connect() as connection:
                    await connection.execute(text("SELECT 1"))
                assert current_query_stats().count == 1
            store.record("http.request", 12.0)
        assert not counter.attached
        assert not monitor.is_running
        now = datetime.now(UTC)
        summary = await store.summarize(
            "http.request",
            start=now - timedelta(minutes=5),
            end=now + timedelta(minutes=1),
        )
        assert summary.count == 1
    finally:
        await engine.dispose()

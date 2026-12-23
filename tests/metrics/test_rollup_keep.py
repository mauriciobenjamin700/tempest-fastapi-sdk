"""``LatencyRollup``: ``keep_windows``, ``keys``, a sessionmaker, long reads.

Covers #1169 (consolidate without emptying the store the recent pages read),
#1144 (``keys`` on the table), #1137 (the service's own ``async_sessionmaker``)
and #1166 (reading weeks of rows does not stall the event loop). Real SQLite
and ``fakeredis``; helpers and models come from ``test_rollup``.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncGenerator, Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import fakeredis
import pytest
import pytest_asyncio
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.metrics import (
    LatencyRollup,
    UnrolledWindow,
    canonical_labels_hash,
)
from tests.metrics.test_rollup import (
    _T0,
    RouteLatencyModel,
    _Base,
    _Clock,
    _record_minutes,
    _rollup,
    _rows,
    _store,
    db,
    server,
)

__all__: list[str] = ["db", "server"]

_BEGIN: datetime = datetime.fromtimestamp(_T0, UTC)


class TestKeepWindows:
    """``keep_windows=True`` marks instead of deleting (#1169)."""

    async def test_two_flushes_do_not_duplicate_and_store_stays_readable(
        self, server: fakeredis.FakeServer, db: AsyncDatabaseManager
    ) -> None:
        """The row counts once and the store still answers for the hour."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, range(3), [10.0, 20.0])
        await store.flush()
        clock.now = _T0 + 3600
        rollup = _rollup(store, db, keep_windows=True)
        assert await rollup.flush() == 3
        assert await rollup.flush() == 0
        rows = await _rows(db)
        assert [(r.count, r.ack_pending) for r in rows] == [(6, False)]
        hour = {"start": _BEGIN, "end": _BEGIN + timedelta(hours=1)}
        from_store = await store.summarize("http.request", **hour)
        from_table = await rollup.summarize("http.request", **hour)
        assert from_store.count == from_table.count == 6
        assert from_store.sum_ms == from_table.sum_ms

    async def test_late_observation_lands_in_the_same_row(
        self, server: fakeredis.FakeServer, db: AsyncDatabaseManager
    ) -> None:
        """A flush into a marked window is consolidated once, next time."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, range(2), [10.0])
        await store.flush()
        clock.now = _T0 + 3600
        rollup = _rollup(store, db, keep_windows=True)
        await rollup.flush()
        late = _store(server, _Clock())
        late.record("http.request", 500.0, labels={"route": "/items"})
        await late.flush()
        assert await rollup.flush() == 1
        assert await rollup.flush() == 0
        rows = await _rows(db)
        assert [(r.count, r.max_ms) for r in rows] == [(3, 500.0)]

    async def test_crash_between_commit_and_mark_does_not_duplicate(
        self,
        server: fakeredis.FakeServer,
        db: AsyncDatabaseManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The next flush replays the mark from the journal, then reads nothing."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, range(4), [10.0, 20.0])
        await store.flush()
        clock.now = _T0 + 3600
        rollup = _rollup(store, db, keep_windows=True)
        real = store.mark_rolled

        async def crash(items: Iterable[UnrolledWindow]) -> int:
            """Fail like a process killed before the mark."""
            raise ConnectionError("redis went away")

        monkeypatch.setattr(store, "mark_rolled", crash)
        with pytest.raises(ConnectionError):
            await rollup.flush()
        rows = await _rows(db)
        assert [(r.count, r.ack_pending) for r in rows] == [(8, True)]
        assert all("rolled_count" in item for item in rows[0].pending_windows or [])

        monkeypatch.setattr(store, "mark_rolled", real)
        assert await rollup.flush() == 0
        rows = await _rows(db)
        assert [(r.count, r.ack_pending) for r in rows] == [(8, False)]
        assert await store.unrolled_windows() == []

    async def test_crash_after_mark_replays_harmlessly(
        self,
        server: fakeredis.FakeServer,
        db: AsyncDatabaseManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A mark that landed but was not cleared is not applied twice."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, range(2), [10.0])
        await store.flush()
        clock.now = _T0 + 3600
        rollup = _rollup(store, db, keep_windows=True)
        calls = {"n": 0}
        real = rollup._clear_pending

        async def crash_once() -> None:
            """Fail the clear that follows the first mark."""
            calls["n"] += 1
            if calls["n"] == 2:
                raise ConnectionError("database went away")
            await real()

        monkeypatch.setattr(rollup, "_clear_pending", crash_once)
        with pytest.raises(ConnectionError):
            await rollup.flush()
        late = _store(server, _Clock())
        late.record("http.request", 7.0, labels={"route": "/items"})
        await late.flush()
        monkeypatch.setattr(rollup, "_clear_pending", real)
        assert await rollup.flush() == 1
        rows = await _rows(db)
        assert [(r.count, r.ack_pending) for r in rows] == [(3, False)]


class TestKeys:
    """``LatencyRollup.keys`` lists the table's keys by prefix (#1144)."""

    async def test_prefix_and_range(
        self, server: fakeredis.FakeServer, db: AsyncDatabaseManager
    ) -> None:
        """``SELECT DISTINCT key`` filtered by prefix and period."""
        clock = _Clock()
        store = _store(server, clock)
        store.record("tasks.send_email", 1.0)
        store.record("tasks.sync_100%", 1.0)
        store.record("dep.redis", 1.0)
        clock.now = _T0 + 2 * 3600 + 1
        store.record("tasks.late", 1.0)
        await store.flush()
        clock.now = _T0 + 5 * 3600
        rollup = _rollup(store, db)
        await rollup.flush()
        assert await rollup.keys("tasks.") == [
            "tasks.late",
            "tasks.send_email",
            "tasks.sync_100%",
        ]
        assert await rollup.keys("tasks.sync_100%") == ["tasks.sync_100%"]
        assert await rollup.keys("tasks_") == []
        assert await rollup.keys() == [
            "dep.redis",
            "tasks.late",
            "tasks.send_email",
            "tasks.sync_100%",
        ]
        first_hour = await rollup.keys(
            "tasks.", start=_BEGIN, end=_BEGIN + timedelta(hours=1)
        )
        assert first_hour == ["tasks.send_email", "tasks.sync_100%"]
        assert await rollup.keys(start=_BEGIN + timedelta(hours=2)) == ["tasks.late"]
        with pytest.raises(ValueError, match="timezone-aware"):
            await rollup.keys(start=datetime(2026, 1, 1))


class TestServiceSessionMaker:
    """``db`` accepts the service's own ``async_sessionmaker`` (#1137)."""

    async def test_rollup_on_the_service_engine(
        self, server: fakeredis.FakeServer, tmp_path: Path
    ) -> None:
        """Flush, read and purge go through the service's factory."""
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'svc.db'}")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(_Base.metadata.create_all)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            clock = _Clock()
            store = _store(server, clock)
            _record_minutes(store, clock, range(2), [10.0])
            await store.flush()
            clock.now = _T0 + 3600
            rollup = LatencyRollup(store=store, model=RouteLatencyModel, db=factory)
            assert rollup.db.engine is engine
            assert await rollup.flush() == 2
            async with factory() as session:
                assert (
                    len(
                        (await session.execute(select(RouteLatencyModel)))
                        .scalars()
                        .all()
                    )
                    == 1
                )
            assert (
                await rollup.summarize(
                    "http.request", start=_BEGIN, end=_BEGIN + timedelta(hours=1)
                )
            ).count == 2
            assert await rollup.purge(now=_BEGIN + timedelta(days=400)) == 1
            await rollup.db.disconnect()
            async with factory() as session:
                assert (
                    await session.execute(select(RouteLatencyModel))
                ).scalars().all() == []
        finally:
            await engine.dispose()

    def test_unbound_factory_is_refused(self, server: fakeredis.FakeServer) -> None:
        """A factory without an engine cannot be adopted."""
        with pytest.raises(ValueError, match="AsyncEngine"):
            LatencyRollup(
                store=_store(server, _Clock()),
                model=RouteLatencyModel,
                db=async_sessionmaker(class_=AsyncSession),
            )


_LONG_ROUTES: int = 20
_LONG_DAYS: int = 90
_STALL_LIMIT_S: float = 0.5


@pytest_asyncio.fixture
async def long_history(tmp_path: Path) -> AsyncGenerator[AsyncDatabaseManager]:
    """A file database with 90 days of hourly rows for 20 routes (43 200 rows).

    Args:
        tmp_path (Path): Where the database file goes.

    Yields:
        AsyncDatabaseManager: The connected manager.
    """
    manager = AsyncDatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'long.db'}")
    await manager.connect()
    await manager.create_tables(_Base.metadata)
    rows: list[dict[str, object]] = []
    for route in range(_LONG_ROUTES):
        labels = {"method": "GET", "route": f"/r{route}"}
        digest = canonical_labels_hash(labels)
        for hour in range(_LONG_DAYS * 24):
            rows.append(
                {
                    "id": uuid.uuid4(),
                    "key": "http.request",
                    "labels": labels,
                    "labels_hash": digest,
                    "window_start": _BEGIN + timedelta(hours=hour),
                    "window_seconds": 3600,
                    "count": 10,
                    "errors": 1,
                    "sum_ms": 100.0,
                    "min_ms": 1.0,
                    "max_ms": 50.0,
                    "max_exemplar": {"path": "/x"},
                    "buckets": {"5.0": 3, "25.0": 5, "+Inf": 2},
                    "ack_pending": False,
                    "created_at": _BEGIN,
                    "updated_at": _BEGIN,
                }
            )
    async with manager.transaction() as session:
        for offset in range(0, len(rows), 5000):
            await session.execute(
                insert(RouteLatencyModel), rows[offset : offset + 5000]
            )
    del rows
    try:
        yield manager
    finally:
        await manager.disconnect()


async def _longest_stall(read: asyncio.Future[object]) -> float:
    """Measure the most CPU the loop spent between two ticks while ``read`` runs.

    A 1 ms ticker runs next to the read; the gap between two ticks is taken
    in CPU time of this thread (``time.thread_time``), not wall time, so a
    loaded machine that preempts the process does not count as a stall: only
    work the event loop did without yielding does.

    Args:
        read (asyncio.Future[object]): The read, already scheduled.

    Returns:
        float: Longest gap in CPU seconds.
    """
    worst = 0.0
    last = time.thread_time()
    while not read.done():
        await asyncio.sleep(0.001)
        now = time.thread_time()
        worst = max(worst, now - last)
        last = now
    await read
    return worst


class TestLongReads:
    """Reading 90 days does not stall the loop (#1166)."""

    async def test_loop_keeps_running(
        self,
        server: fakeredis.FakeServer,
        long_history: AsyncDatabaseManager,
    ) -> None:
        """No CPU gap between ticks exceeds the limit while 43 200 rows are read.

        Checked for ``windows``, ``summarize`` and ``series``, the best of
        two reads each: the first read of a run can page the heap back in
        from swap on a starved machine, which counts as CPU of this thread
        (a 0.70 s gap seen once in a ``make check`` whose workers were dying
        of memory pressure), while a read that never yields stalls on every
        attempt. On a machine
        at load average ~330, the streamed read gave gaps of 0.10 to 0.13 s
        of CPU and the read of 1.7.1 (whole ORM objects, merge on the loop)
        1.7 to 1.8 s; the limit sits between them.
        """
        rollup = _rollup(_store(server, _Clock()), long_history)
        rows = _LONG_ROUTES * _LONG_DAYS * 24
        stalls: dict[str, float] = {}
        for method in ("windows", "summarize", "series"):
            read = getattr(rollup, method)
            gaps: list[float] = []
            for _ in range(2):
                task = asyncio.ensure_future(
                    read(
                        "http.request",
                        start=_BEGIN,
                        end=_BEGIN + timedelta(days=_LONG_DAYS),
                    )
                )
                gaps.append(await _longest_stall(task))
                result = task.result()
                if method == "windows":
                    assert len(result) == rows
                elif method == "summarize":
                    assert result.count == rows * 10
                else:
                    assert len(result) == _LONG_DAYS * 24
            stalls[method] = min(gaps)
        assert max(stalls.values()) < _STALL_LIMIT_S, stalls

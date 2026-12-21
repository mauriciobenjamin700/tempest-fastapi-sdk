"""Tests for :class:`tempest_fastapi_sdk.metrics.LatencyRollup`.

Real SQLite (``aiosqlite``) for the summary table and ``fakeredis`` (with
``lupa``, which runs the store's Lua scripts) for the windows.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Iterable
from datetime import UTC, datetime, timedelta

import fakeredis
import pytest
import pytest_asyncio
from sqlalchemy import MetaData, func, select
from sqlalchemy.orm import DeclarativeBase

from tempest_fastapi_sdk.db import (
    NAMING_CONVENTION,
    AsyncDatabaseManager,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from tempest_fastapi_sdk.metrics import (
    LatencyRollup,
    LatencySummaryMixin,
    LatencyWindow,
    RedisLatencyStore,
    canonical_labels_hash,
)

_T0: float = 1_767_225_600.0
"""2026-01-01T00:00:00Z, aligned to an hour."""

_BEGIN: datetime = datetime.fromtimestamp(_T0, UTC)


class _Base(DeclarativeBase):
    """Isolated declarative base, so these tables stay out of other tests."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class RouteLatencyModel(
    UUIDPrimaryKeyMixin, TimestampMixin, LatencySummaryMixin, _Base
):
    """The consumer's summary table."""

    __tablename__ = "rollup_route_latency"


class SlowRequestModel(UUIDPrimaryKeyMixin, TimestampMixin, _Base):
    """The consumer's individual samples."""

    __tablename__ = "rollup_slow_request"


class _Clock:
    """A settable epoch clock for the store."""

    def __init__(self, now: float = _T0 + 5) -> None:
        """Start at ``now``.

        Args:
            now (float): Epoch seconds.
        """
        self.now: float = now

    def __call__(self) -> float:
        """Return the current time.

        Returns:
            float: Epoch seconds.
        """
        return self.now


@pytest.fixture
def server() -> fakeredis.FakeServer:
    """A fresh fake Redis server per test.

    Returns:
        fakeredis.FakeServer: The server.
    """
    return fakeredis.FakeServer()


@pytest_asyncio.fixture
async def db() -> AsyncGenerator[AsyncDatabaseManager]:
    """An in-memory SQLite database with the two test tables.

    Yields:
        AsyncDatabaseManager: The connected manager.
    """
    manager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await manager.connect()
    await manager.create_tables(_Base.metadata)
    try:
        yield manager
    finally:
        await manager.disconnect()


def _store(server: fakeredis.FakeServer, clock: _Clock) -> RedisLatencyStore:
    """Build a store on its own client to the shared fake server.

    Args:
        server (fakeredis.FakeServer): The server.
        clock (_Clock): The clock.

    Returns:
        RedisLatencyStore: A store with one-minute windows and a week of TTL,
        so the multi-day scenarios keep every window until the rollup.
    """
    client = fakeredis.FakeAsyncRedis(server=server)
    return RedisLatencyStore(  # type: ignore[arg-type]
        client, clock=clock, ttl_seconds=7 * 86400
    )


def _rollup(
    store: RedisLatencyStore,
    db: AsyncDatabaseManager,
    *,
    granularity: int | timedelta = timedelta(hours=1),
    **options: object,
) -> LatencyRollup:
    """Build a rollup into :class:`RouteLatencyModel`, hourly by default.

    Args:
        store (RedisLatencyStore): The store.
        db (AsyncDatabaseManager): The database.
        granularity (int | timedelta): Period of one row.
        **options (object): Forwarded to :class:`LatencyRollup`.

    Returns:
        LatencyRollup: The rollup.
    """
    return LatencyRollup(
        store=store,
        model=RouteLatencyModel,
        db=db,
        granularity=granularity,
        **options,  # type: ignore[arg-type]
    )


async def _rows(db: AsyncDatabaseManager) -> list[RouteLatencyModel]:
    """Read every summary row, oldest first.

    Args:
        db (AsyncDatabaseManager): The database.

    Returns:
        list[RouteLatencyModel]: The rows.
    """
    async with db.transaction() as session:
        result = await session.execute(
            select(RouteLatencyModel).order_by(
                RouteLatencyModel.window_start, RouteLatencyModel.labels_hash
            )
        )
        return list(result.scalars().all())


def _record_minutes(
    store: RedisLatencyStore,
    clock: _Clock,
    minutes: Iterable[int],
    values: Iterable[float],
    *,
    route: str = "/items",
) -> None:
    """Record ``values`` in each of ``minutes`` after ``_T0``.

    Args:
        store (RedisLatencyStore): The store.
        clock (_Clock): Moved to each minute.
        minutes (Iterable[int]): Minutes after ``_T0``.
        values (Iterable[float]): Durations recorded in every minute.
        route (str): The ``route`` label.
    """
    durations = list(values)
    for minute in minutes:
        clock.now = _T0 + minute * 60 + 1
        for ms in durations:
            store.record(
                "http.request",
                ms + minute,
                outcome="error" if ms > 90 else "ok",
                labels={"route": route},
                exemplar={"minute": minute, "ms": ms},
            )


class TestFlush:
    """Consolidation from Redis into the table."""

    async def test_consolidates_into_hourly_rows(
        self, server: fakeredis.FakeServer, db: AsyncDatabaseManager
    ) -> None:
        """Ten one-minute windows become one hourly row; Redis is drained."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, range(10), [1.0, 50.0, 100.0])
        await store.flush()
        clock.now = _T0 + 3600
        rollup = _rollup(store, db)
        assert await rollup.flush() == 10
        rows = await _rows(db)
        assert len(rows) == 1
        row = rows[0]
        assert row.key == "http.request"
        assert row.labels == {"route": "/items"}
        assert row.labels_hash == canonical_labels_hash({"route": "/items"})
        assert row.window_start == _BEGIN
        assert row.window_seconds == 3600
        assert (row.count, row.errors) == (30, 10)
        assert row.min_ms == 1.0
        assert row.max_ms == 109.0
        assert row.max_exemplar == {"minute": 9, "ms": 100.0}
        assert sum(row.buckets.values()) == 30
        assert row.ack_pending is False
        assert row.pending_windows is None
        assert await store.closed_windows() == []

    async def test_second_flush_is_a_no_op(
        self, server: fakeredis.FakeServer, db: AsyncDatabaseManager
    ) -> None:
        """Running the flush again adds nothing."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, range(3), [5.0, 7.0])
        await store.flush()
        clock.now = _T0 + 3600
        rollup = _rollup(store, db)
        assert await rollup.flush() == 3
        before = [(r.count, r.sum_ms, dict(r.buckets)) for r in await _rows(db)]
        assert await rollup.flush() == 0
        after = [(r.count, r.sum_ms, dict(r.buckets)) for r in await _rows(db)]
        assert before == after == [(6, 5 + 7 + 6 + 8 + 7 + 9, before[0][2])]

    async def test_two_flushes_add_into_the_same_row(
        self, server: fakeredis.FakeServer, db: AsyncDatabaseManager
    ) -> None:
        """A later flush adds to the row of the same hour; min/max merge."""
        clock = _Clock()
        store = _store(server, clock)
        rollup = _rollup(store, db)
        _record_minutes(store, clock, [0], [40.0])
        await store.flush()
        clock.now = _T0 + 600
        assert await rollup.flush() == 1
        _record_minutes(store, clock, [20], [2.0, 95.0])
        await store.flush()
        clock.now = _T0 + 3600
        assert await rollup.flush() == 1
        rows = await _rows(db)
        assert len(rows) == 1
        row = rows[0]
        assert (row.count, row.errors, row.sum_ms) == (3, 1, 40.0 + 22.0 + 115.0)
        assert (row.min_ms, row.max_ms) == (22.0, 115.0)
        assert row.max_exemplar == {"minute": 20, "ms": 95.0}

    async def test_rows_per_hour_and_per_label_set(
        self, server: fakeredis.FakeServer, db: AsyncDatabaseManager
    ) -> None:
        """Each hour and each label set has its own row."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, [0, 59, 60], [10.0])
        _record_minutes(store, clock, [1], [10.0], route="/other")
        await store.flush()
        clock.now = _T0 + 3 * 3600
        assert await _rollup(store, db).flush() == 4
        rows = await _rows(db)
        assert sorted(
            (r.window_start - _BEGIN, r.labels["route"], r.count) for r in rows
        ) == [
            (timedelta(0), "/items", 2),
            (timedelta(0), "/other", 1),
            (timedelta(hours=1), "/items", 1),
        ]

    async def test_drains_in_batches(
        self, server: fakeredis.FakeServer, db: AsyncDatabaseManager
    ) -> None:
        """More closed windows than ``batch_size`` all go in one flush."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, range(7), [3.0])
        await store.flush()
        clock.now = _T0 + 3600
        assert await _rollup(store, db, batch_size=2).flush() == 7
        assert [r.count for r in await _rows(db)] == [7]
        assert await store.closed_windows() == []

    async def test_late_flush_between_read_and_delete(
        self,
        server: fakeredis.FakeServer,
        db: AsyncDatabaseManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Observations flushed into a window after the read are kept, once."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, [0], [10.0, 20.0])
        await store.flush()
        clock.now = _T0 + 3600
        late = _store(server, _Clock())
        real = store.closed_windows
        calls = 0

        async def read_then_late(
            *, before: datetime | None = None, limit: int = 1000
        ) -> list[LatencyWindow]:
            """Read, then let another worker flush into the same window."""
            nonlocal calls
            calls += 1
            found = await real(before=before, limit=limit)
            if calls == 1:
                late.record("http.request", 30.0, labels={"route": "/items"})
                await late.flush()
            return found

        monkeypatch.setattr(store, "closed_windows", read_then_late)
        rollup = _rollup(store, db)
        assert await rollup.flush() == 1
        assert await rollup.flush() == 1
        rows = await _rows(db)
        assert [(r.count, r.sum_ms) for r in rows] == [(3, 60.0)]
        assert await real() == []


class TestCrash:
    """A failure between the commit and the Redis delete."""

    async def test_crash_before_delete_does_not_double_count(
        self,
        server: fakeredis.FakeServer,
        db: AsyncDatabaseManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The next flush replays the delete instead of adding again."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, range(4), [10.0, 20.0])
        await store.flush()
        clock.now = _T0 + 3600
        rollup = _rollup(store, db)
        real = store.delete_windows

        async def crash(windows: Iterable[LatencyWindow]) -> int:
            """Fail like a process killed before the delete."""
            raise ConnectionError("redis went away")

        monkeypatch.setattr(store, "delete_windows", crash)
        with pytest.raises(ConnectionError):
            await rollup.flush()
        rows = await _rows(db)
        assert [(r.count, r.ack_pending) for r in rows] == [(8, True)]
        assert len(rows[0].pending_windows or []) == 4
        assert len(await store.closed_windows()) == 4

        monkeypatch.setattr(store, "delete_windows", real)
        assert await rollup.flush() == 0
        rows = await _rows(db)
        assert [(r.count, r.ack_pending, r.pending_windows) for r in rows] == [
            (8, False, None)
        ]
        assert await store.closed_windows() == []

    async def test_crash_after_delete_replays_harmlessly(
        self,
        server: fakeredis.FakeServer,
        db: AsyncDatabaseManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Replaying a delete whose windows are gone changes nothing."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, range(2), [10.0])
        await store.flush()
        clock.now = _T0 + 3600
        rollup = _rollup(store, db)
        real = rollup._clear_pending
        calls = 0

        async def crash_once() -> None:
            """Fail the first clear after the delete, like a killed process."""
            nonlocal calls
            calls += 1
            if calls == 2:
                raise ConnectionError("database went away")
            await real()

        monkeypatch.setattr(rollup, "_clear_pending", crash_once)
        with pytest.raises(ConnectionError):
            await rollup.flush()
        assert await store.closed_windows() == []
        assert [r.ack_pending for r in await _rows(db)] == [True]
        _record_minutes(store, clock, [70], [5.0])
        await store.flush()
        clock.now = _T0 + 3 * 3600
        assert await rollup.flush() == 1
        assert [(r.count, r.ack_pending) for r in await _rows(db)] == [
            (2, False),
            (1, False),
        ]


class TestReads:
    """``summarize`` and ``series`` from the table."""

    async def test_same_answer_as_the_store(
        self, server: fakeredis.FakeServer, db: AsyncDatabaseManager
    ) -> None:
        """For the same data the table and the store give the same summary."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, range(0, 120, 7), [1.0, 4.0, 30.0, 70.0, 300.0])
        await store.flush()
        end = _BEGIN + timedelta(hours=2)
        from_store = await store.summarize("http.request", start=_BEGIN, end=end)
        store_series = await store.series(
            "http.request", start=_BEGIN, end=end, step_seconds=3600
        )
        clock.now = _T0 + 3 * 3600
        rollup = _rollup(store, db)
        assert await rollup.flush() > 0
        assert await store.closed_windows() == []
        from_table = await rollup.summarize("http.request", start=_BEGIN, end=end)
        assert from_table == from_store
        assert from_table.p95_ms is not None
        table_series = await rollup.series("http.request", start=_BEGIN, end=end)
        assert table_series == store_series
        assert len(table_series) == 2

    async def test_label_filter_and_range(
        self, server: fakeredis.FakeServer, db: AsyncDatabaseManager
    ) -> None:
        """``labels`` is a subset match; the range keeps the start's period."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, [0, 90], [10.0])
        _record_minutes(store, clock, [0], [20.0], route="/other")
        await store.flush()
        clock.now = _T0 + 3 * 3600
        rollup = _rollup(store, db)
        await rollup.flush()
        only_items = await rollup.summarize(
            "http.request",
            start=_BEGIN + timedelta(minutes=30),
            end=_BEGIN + timedelta(hours=1),
            labels={"route": "/items"},
        )
        assert (only_items.count, only_items.sum_ms) == (1, 10.0)
        everything = await rollup.summarize(
            "http.request", start=_BEGIN, end=_BEGIN + timedelta(hours=3)
        )
        assert everything.count == 3
        daily = await rollup.series(
            "http.request",
            start=_BEGIN,
            end=_BEGIN + timedelta(days=1),
            step_seconds=86400,
        )
        assert [(p.start, p.summary.count) for p in daily] == [(_BEGIN, 3)]
        assert (
            await rollup.summarize(
                "missing", start=_BEGIN, end=_BEGIN + timedelta(hours=1)
            )
        ).count == 0

    async def test_naive_and_bad_step(
        self, server: fakeredis.FakeServer, db: AsyncDatabaseManager
    ) -> None:
        """A naive range or a non-positive step is refused."""
        rollup = _rollup(_store(server, _Clock()), db)
        with pytest.raises(ValueError, match="timezone-aware"):
            await rollup.summarize(
                "k", start=datetime(2026, 1, 1), end=_BEGIN + timedelta(hours=1)
            )
        with pytest.raises(ValueError, match="step_seconds"):
            await rollup.series(
                "k", start=_BEGIN, end=_BEGIN + timedelta(hours=1), step_seconds=0
            )


class TestPurge:
    """Retention of summary rows and samples."""

    async def test_purges_rows_and_samples(
        self, server: fakeredis.FakeServer, db: AsyncDatabaseManager
    ) -> None:
        """Rows by ``window_start`` and samples by ``created_at``, in batches."""
        clock = _Clock()
        store = _store(server, clock)
        _record_minutes(store, clock, [0, 60 * 24 * 5], [10.0])
        await store.flush()
        clock.now = _T0 + 6 * 86400
        rollup = _rollup(
            store,
            db,
            retention_days=3,
            sample_model=SlowRequestModel,
            sample_retention_days=1,
            batch_size=2,
        )
        assert await rollup.flush() == 2
        now = _BEGIN + timedelta(days=6)
        async with db.transaction() as session:
            for age_hours in (1, 20, 30, 40, 50):
                session.add(
                    SlowRequestModel(created_at=now - timedelta(hours=age_hours))
                )
        assert await rollup.purge(now=now) == 1 + 3
        assert [r.window_start for r in await _rows(db)] == [_BEGIN + timedelta(days=5)]
        async with db.transaction() as session:
            left = (
                await session.execute(
                    select(func.count()).select_from(SlowRequestModel)
                )
            ).scalar_one()
        assert left == 2
        assert await rollup.purge(now=now) == 0


class TestModelAndValidation:
    """The mixin's table and the constructor's checks."""

    def test_unique_and_indexes(self) -> None:
        """The identity is unique and the read paths are indexed."""
        table = RouteLatencyModel.__table__
        uniques = {
            tuple(c.name for c in constraint.columns)
            for constraint in table.constraints
            if constraint.__class__.__name__ == "UniqueConstraint"
        }
        assert ("key", "labels_hash", "window_start") in uniques
        indexes = {tuple(c.name for c in index.columns) for index in table.indexes}
        assert {("key", "window_start"), ("window_start",), ("ack_pending",)} <= indexes

    def test_labels_hash_ignores_order(self) -> None:
        """The hash is canonical."""
        assert canonical_labels_hash({"a": "1", "b": "2"}) == canonical_labels_hash(
            {"b": "2", "a": "1"}
        )
        assert canonical_labels_hash(None) == canonical_labels_hash({})
        assert len(canonical_labels_hash({"a": "1"})) == 64

    def test_constructor_checks(
        self, server: fakeredis.FakeServer, db: AsyncDatabaseManager
    ) -> None:
        """Granularity, retention, batch size and models are validated."""
        store = _store(server, _Clock())
        with pytest.raises(ValueError, match="multiple"):
            _rollup(store, db, granularity=90)
        with pytest.raises(ValueError, match="positive"):
            _rollup(store, db, granularity=0)
        with pytest.raises(ValueError, match="retention"):
            _rollup(store, db, retention_days=-1)
        with pytest.raises(ValueError, match="batch_size"):
            _rollup(store, db, batch_size=0)
        with pytest.raises(ValueError, match="no column"):
            _rollup(store, db, sample_model=SlowRequestModel, sample_column="nope")
        with pytest.raises(TypeError, match="not a mapped"):
            LatencyRollup(store=store, model=LatencySummaryMixin, db=db)
        assert _rollup(store, db, granularity=120).granularity_seconds == 120

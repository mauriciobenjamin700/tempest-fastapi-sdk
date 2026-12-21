"""Tests for tempest_fastapi_sdk.db.query_counter (``QueryCounter``)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from tempest_fastapi_sdk.db import (
    AsyncDatabaseManager,
    QueryCounter,
    QueryStats,
    current_query_stats,
    track_queries,
)
from tempest_fastapi_sdk.db.query_counter import _any_counter_attached

LOGGER_NAME: str = "tempest_fastapi_sdk.db.query_counter"


@pytest_asyncio.fixture
async def counted_db(
    db: AsyncDatabaseManager,
) -> AsyncGenerator[AsyncDatabaseManager]:
    """Yield the in-memory database with a ``QueryCounter`` attached.

    Args:
        db (AsyncDatabaseManager): The per-test SQLite database.

    Yields:
        AsyncDatabaseManager: The same manager, instrumented.
    """
    counter = QueryCounter(db.engine)
    counter.attach()
    try:
        yield db
    finally:
        counter.detach()


async def run_selects(db: AsyncDatabaseManager, n: int) -> None:
    """Run ``n`` ``SELECT 1`` statements in one session, yielding between them.

    Args:
        db (AsyncDatabaseManager): The database to query.
        n (int): How many statements to run.
    """
    async with db.get_session_context() as session:
        for _ in range(n):
            await session.execute(text("SELECT 1"))
            await asyncio.sleep(0)


async def session_overhead(db: AsyncDatabaseManager) -> int:
    """Measure how many statements a session adds around its own queries.

    The SDK's SQLite manager emits ``BEGIN`` itself on the first statement
    of a session, which the counter sees like any other statement; the
    tests count relative to it.

    Args:
        db (AsyncDatabaseManager): The instrumented database.

    Returns:
        int: Statements issued by an empty session.
    """
    async with db.get_session_context() as session:
        await session.execute(text("SELECT 1"))
    with track_queries():
        await run_selects(db, 1)
        return current_query_stats().count - 1


class TestValidation:
    def test_negative_budget_rejected(self, db: AsyncDatabaseManager) -> None:
        with pytest.raises(ValueError, match="warn_above"):
            QueryCounter(db.engine, warn_above=-1)

    def test_attach_and_detach_are_idempotent(self, db: AsyncDatabaseManager) -> None:
        counter = QueryCounter(db.engine)
        counter.detach()
        assert counter.attached is False
        counter.attach()
        counter.attach()
        assert counter.attached is True
        counter.detach()
        counter.detach()
        assert counter.attached is False


class TestCounting:
    async def test_counts_statements_and_time_in_scope(
        self, counted_db: AsyncDatabaseManager
    ) -> None:
        overhead = await session_overhead(counted_db)
        with track_queries():
            await run_selects(counted_db, 5)
            stats = current_query_stats()
        assert stats.count == 5 + overhead
        assert stats.total_ms > 0.0

    async def test_outside_scope_reads_zero(
        self, counted_db: AsyncDatabaseManager
    ) -> None:
        await run_selects(counted_db, 3)
        assert current_query_stats() == QueryStats(count=0, total_ms=0.0)

    async def test_scope_starts_empty_each_time(
        self, counted_db: AsyncDatabaseManager
    ) -> None:
        overhead = await session_overhead(counted_db)
        with track_queries():
            await run_selects(counted_db, 4)
        with track_queries():
            await run_selects(counted_db, 1)
            assert current_query_stats().count == 1 + overhead

    async def test_detached_counter_counts_nothing(
        self, db: AsyncDatabaseManager
    ) -> None:
        counter = QueryCounter(db.engine)
        counter.attach()
        counter.detach()
        with track_queries():
            await run_selects(db, 3)
            assert current_query_stats().count == 0

    async def test_failing_statement_is_counted(
        self, counted_db: AsyncDatabaseManager
    ) -> None:
        with track_queries():
            with pytest.raises(OperationalError):
                async with counted_db.get_session_context() as session:
                    await session.execute(text("SELECT * FROM missing_table"))
            assert current_query_stats().count >= 1

    async def test_nested_scope_counts_upwards(
        self, counted_db: AsyncDatabaseManager
    ) -> None:
        overhead = await session_overhead(counted_db)
        with track_queries():
            await run_selects(counted_db, 2)
            with track_queries():
                await run_selects(counted_db, 3)
                inner = current_query_stats()
            outer = current_query_stats()
        assert inner.count == 3 + overhead
        assert outer.count == 5 + 2 * overhead
        assert outer.total_ms >= inner.total_ms

    def test_sync_engine_is_counted(self) -> None:
        engine = create_engine("sqlite://")
        counter = QueryCounter(engine)
        counter.attach()
        try:
            with track_queries(), engine.connect() as conn:
                for _ in range(3):
                    conn.execute(text("SELECT 1"))
                assert current_query_stats().count == 3
        finally:
            counter.detach()
            engine.dispose()


class TestIsolation:
    async def test_concurrent_tasks_are_isolated(
        self, counted_db: AsyncDatabaseManager
    ) -> None:
        overhead = await session_overhead(counted_db)

        async def scoped(n: int) -> QueryStats:
            with track_queries():
                await run_selects(counted_db, n)
                return current_query_stats()

        results = await asyncio.gather(*(scoped(n) for n in (1, 7, 3, 12, 5)))
        assert [r.count for r in results] == [n + overhead for n in (1, 7, 3, 12, 5)]

    async def test_child_task_counts_into_parent_scope(
        self, counted_db: AsyncDatabaseManager
    ) -> None:
        overhead = await session_overhead(counted_db)
        with track_queries():
            await asyncio.gather(
                run_selects(counted_db, 2),
                asyncio.create_task(run_selects(counted_db, 4)),
            )
            assert current_query_stats().count == 6 + 2 * overhead


class TestBudgetWarning:
    async def test_crossing_the_budget_logs_once(
        self,
        db: AsyncDatabaseManager,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        counter = QueryCounter(db.engine, warn_above=3)
        counter.attach()
        try:
            with (
                caplog.at_level(logging.WARNING, logger=LOGGER_NAME),
                track_queries(),
            ):
                await run_selects(db, 10)
        finally:
            counter.detach()
        records = [r for r in caplog.records if r.name == LOGGER_NAME]
        assert len(records) == 1
        assert "exceeded 3" in records[0].getMessage()
        assert records[0].query_count == 4
        assert records[0].query_budget == 3

    async def test_within_budget_is_silent(
        self,
        db: AsyncDatabaseManager,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        counter = QueryCounter(db.engine, warn_above=100)
        counter.attach()
        try:
            with (
                caplog.at_level(logging.WARNING, logger=LOGGER_NAME),
                track_queries(),
            ):
                await run_selects(db, 5)
        finally:
            counter.detach()
        assert not [r for r in caplog.records if r.name == LOGGER_NAME]

    async def test_no_scope_never_warns(
        self,
        db: AsyncDatabaseManager,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        counter = QueryCounter(db.engine, warn_above=0)
        counter.attach()
        try:
            with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
                await run_selects(db, 3)
        finally:
            counter.detach()
        assert not [r for r in caplog.records if r.name == LOGGER_NAME]


class TestAnyCounterAttached:
    def test_tracks_attach_and_detach_idempotently(self) -> None:
        engine = create_engine("sqlite://")
        before = _any_counter_attached()
        counter = QueryCounter(engine)
        counter.attach()
        counter.attach()
        assert _any_counter_attached() is True
        counter.detach()
        counter.detach()
        assert _any_counter_attached() is before
        engine.dispose()

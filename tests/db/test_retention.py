"""Tests for :func:`tempest_fastapi_sdk.db.purge_older_than` on real SQLite."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import DateTime, Integer, MetaData, Select, String, event, func, select
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tempest_fastapi_sdk.db import (
    NAMING_CONVENTION,
    AsyncDatabaseManager,
    TimestampMixin,
    UtcDateTime,
    UUIDPrimaryKeyMixin,
    purge_older_than,
)

_NOW: datetime = datetime(2026, 6, 1, tzinfo=UTC)


class _Base(DeclarativeBase):
    """Isolated declarative base for these tables."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class RetentionSampleModel(UUIDPrimaryKeyMixin, TimestampMixin, _Base):
    """A table with a single-column primary key."""

    __tablename__ = "retention_sample"


class RetentionCompositeModel(_Base):
    """A table with a composite primary key."""

    __tablename__ = "retention_composite"

    tenant: Mapped[str] = mapped_column(String(20), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class RetentionNaiveModel(_Base):
    """A table whose timestamp is a plain naive ``DateTime`` (UTC wall clock)."""

    __tablename__ = "retention_naive"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)


@pytest_asyncio.fixture
async def db() -> AsyncGenerator[AsyncDatabaseManager]:
    """An in-memory SQLite database with the test tables.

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


async def _count(db: AsyncDatabaseManager, model: type[_Base]) -> int:
    """Count the rows of a table.

    Args:
        db (AsyncDatabaseManager): The database.
        model (type[_Base]): The model.

    Returns:
        int: Rows.
    """
    async with db.transaction() as session:
        result = await session.execute(select(func.count()).select_from(model))
        return int(result.scalar_one())


async def test_deletes_old_rows_in_batches(db: AsyncDatabaseManager) -> None:
    """Rows older than the retention go, across several batches."""
    async with db.transaction() as session:
        for age_days in range(10):
            session.add(
                RetentionSampleModel(
                    created_at=_NOW - timedelta(days=age_days, hours=1)
                )
            )
    deleted = await purge_older_than(
        db, RetentionSampleModel, "created_at", days=3, batch_size=2, now=_NOW
    )
    assert deleted == 7
    assert await _count(db, RetentionSampleModel) == 3
    assert (
        await purge_older_than(db, RetentionSampleModel, "created_at", days=3, now=_NOW)
        == 0
    )


async def test_composite_primary_key(db: AsyncDatabaseManager) -> None:
    """A composite key is deleted by its tuple."""
    async with db.transaction() as session:
        for seq in range(5):
            session.add(
                RetentionCompositeModel(
                    tenant="a", seq=seq, seen_at=_NOW - timedelta(days=seq)
                )
            )
    assert (
        await purge_older_than(
            db, RetentionCompositeModel, "seen_at", days=1.5, batch_size=2, now=_NOW
        )
        == 3
    )
    async with db.transaction() as session:
        left = (await session.execute(select(RetentionCompositeModel.seq))).scalars()
        assert sorted(left) == [0, 1]


async def test_validation(db: AsyncDatabaseManager) -> None:
    """Unmapped class, unknown column and bad arguments are refused."""
    with pytest.raises(TypeError, match="not a mapped"):
        await purge_older_than(db, object, "created_at", days=1)
    with pytest.raises(ValueError, match="no column"):
        await purge_older_than(db, RetentionSampleModel, "nope", days=1)
    with pytest.raises(ValueError, match="days"):
        await purge_older_than(db, RetentionSampleModel, "created_at", days=-1)
    with pytest.raises(ValueError, match="batch_size"):
        await purge_older_than(
            db, RetentionSampleModel, "created_at", days=1, batch_size=0
        )
    with pytest.raises(ValueError, match="timezone-aware"):
        await purge_older_than(
            db, RetentionSampleModel, "created_at", days=1, now=datetime(2026, 1, 1)
        )


async def test_service_session_maker(db: AsyncDatabaseManager) -> None:
    """The service's ``async_sessionmaker`` works in place of the manager."""
    factory = async_sessionmaker(db.engine, expire_on_commit=False)
    async with factory() as session, session.begin():
        for age_days in range(4):
            session.add(
                RetentionSampleModel(
                    created_at=_NOW - timedelta(days=age_days, hours=1)
                )
            )
    deleted = await purge_older_than(
        factory, RetentionSampleModel, "created_at", days=2, batch_size=1, now=_NOW
    )
    assert deleted == 2
    assert await _count(db, RetentionSampleModel) == 2
    with pytest.raises(ValueError, match="AsyncEngine"):
        await purge_older_than(
            async_sessionmaker(class_=AsyncSession),
            RetentionSampleModel,
            "created_at",
            days=1,
        )


async def test_naive_column_gets_a_naive_cutoff(db: AsyncDatabaseManager) -> None:
    """A plain ``DateTime`` column is compared with naive UTC, an SDK one with aware.

    asyncpg refuses an aware value for ``TIMESTAMP WITHOUT TIME ZONE``, so
    the bound cut-off itself is checked, not only the rows deleted.
    """
    bound: list[datetime] = []

    def capture(
        conn: Connection, clause: Any, multiparams: Any, params: Any, options: Any
    ) -> None:
        """Record the datetime parameters of every ``SELECT``."""
        if isinstance(clause, Select):
            bound.extend(
                value
                for value in clause.compile().params.values()
                if isinstance(value, datetime)
            )

    event.listen(db.engine.sync_engine, "before_execute", capture)
    try:
        async with db.transaction() as session:
            for age_days in range(4):
                session.add(
                    RetentionNaiveModel(
                        id=age_days,
                        seen_at=(_NOW - timedelta(days=age_days, hours=1)).replace(
                            tzinfo=None
                        ),
                    )
                )
        assert (
            await purge_older_than(db, RetentionNaiveModel, "seen_at", days=2, now=_NOW)
            == 2
        )
        assert bound and all(value.tzinfo is None for value in bound)
        assert bound[0] == datetime(2026, 5, 30)
        bound.clear()
        await purge_older_than(db, RetentionSampleModel, "created_at", days=2, now=_NOW)
        assert bound and all(value.tzinfo is not None for value in bound)
    finally:
        event.remove(db.engine.sync_engine, "before_execute", capture)

"""Tests for :func:`tempest_fastapi_sdk.db.purge_older_than` on real SQLite."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import Integer, MetaData, String, func, select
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

"""Delete rows older than a retention period, in batches.

:func:`purge_older_than` is the generic retention job: summary tables, slow
request samples, audit trails. It deletes by primary key in batches of
``batch_size``, each batch in its own transaction, so a large backlog never
holds one long lock on the table nor one huge transaction.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Column, ColumnElement, DateTime, delete, inspect, select, tuple_
from sqlalchemy.exc import NoInspectionAvailable
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapper

from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager
from tempest_fastapi_sdk.utils.datetime import utcnow


def _mapper_of(model: type[object]) -> Mapper[object]:
    """Return the mapper of a mapped class.

    Args:
        model (type[object]): The class.

    Returns:
        Mapper[object]: Its mapper.

    Raises:
        TypeError: When ``model`` is not a mapped SQLAlchemy class.
    """
    try:
        mapper: Mapper[object] | None = inspect(model, raiseerr=False)
    except NoInspectionAvailable:
        mapper = None
    if not isinstance(mapper, Mapper):
        raise TypeError(f"{model!r} is not a mapped SQLAlchemy class")
    return mapper


def _as_manager(
    db: AsyncDatabaseManager | async_sessionmaker[AsyncSession],
) -> AsyncDatabaseManager:
    """Return ``db`` as a manager, adopting a service's session factory.

    Args:
        db (AsyncDatabaseManager | async_sessionmaker[AsyncSession]): The
            manager, or the service's ``async_sessionmaker``.

    Returns:
        AsyncDatabaseManager: ``db`` itself, or a manager over the factory
        (:meth:`AsyncDatabaseManager.from_session_maker`).

    Raises:
        ValueError: When the factory is not bound to an ``AsyncEngine``.
    """
    if isinstance(db, AsyncDatabaseManager):
        return db
    return AsyncDatabaseManager.from_session_maker(db)


def _cutoff_for(column: Column[datetime], cutoff: datetime) -> datetime:
    """Match the cut-off to the column: naive UTC for a naive ``DateTime``.

    A plain ``DateTime`` column without ``timezone=True`` is
    ``TIMESTAMP WITHOUT TIME ZONE``, and asyncpg refuses to bind an aware
    value to it. The SDK's ``UtcDateTime`` / ``NaiveUtcDateTime`` are type
    decorators that convert an aware value themselves, so they get it as is.

    Args:
        column (Column[datetime]): The timestamp column.
        cutoff (datetime): The aware UTC cut-off.

    Returns:
        datetime: ``cutoff``, or its naive UTC form for a naive column.
    """
    if isinstance(column.type, DateTime) and not column.type.timezone:
        return cutoff.astimezone(UTC).replace(tzinfo=None)
    return cutoff


async def purge_older_than(
    db: AsyncDatabaseManager | async_sessionmaker[AsyncSession],
    model: type[object],
    column: str,
    *,
    days: float,
    batch_size: int = 1000,
    now: datetime | None = None,
) -> int:
    """Delete every row whose ``column`` is older than ``days``, in batches.

    Each batch selects up to ``batch_size`` primary keys with
    ``column < now - days`` and deletes them in its own transaction; the loop
    stops at the first batch smaller than ``batch_size``. A crash halfway
    leaves the batches already committed deleted and the rest in place, so
    running it again finishes the job.

    The cut-off is a timezone-aware UTC ``datetime`` for a
    :class:`~tempest_fastapi_sdk.db.UtcDateTime` or
    :class:`~tempest_fastapi_sdk.db.NaiveUtcDateTime` column (the
    ``created_at`` of :class:`~tempest_fastapi_sdk.BaseModel` is one), and
    for a ``DateTime(timezone=True)`` one. A plain ``DateTime`` column
    (``TIMESTAMP WITHOUT TIME ZONE``) gets the same instant as naive UTC, so
    it must hold UTC wall-clock values.

    Args:
        db (AsyncDatabaseManager | async_sessionmaker[AsyncSession]): Where
            the table lives: the SDK's manager, or the service's own
            ``async_sessionmaker``, adopted with
            :meth:`~tempest_fastapi_sdk.db.AsyncDatabaseManager.from_session_maker`
            (each batch opens a session from it, commits on exit and rolls
            back on error).
        model (type[object]): The mapped class (``SlowRequestModel``).
        column (str): Name of the timestamp column (``"created_at"``).
        days (float): Retention in days; rows older than this go.
        batch_size (int): Most rows deleted per transaction.
        now (datetime | None): Reference instant, timezone-aware; ``None``
            uses the current UTC time.

    Returns:
        int: Rows deleted.

    Raises:
        TypeError: When ``model`` is not a mapped class.
        ValueError: When ``column`` is not a column of ``model``, ``days``
            is negative, ``batch_size`` is not positive, ``now`` is naive, or
            a session factory is not bound to an ``AsyncEngine``.
    """
    if days < 0:
        raise ValueError("days must be >= 0")
    if batch_size <= 0:
        raise ValueError("batch_size must be > 0")
    if now is not None and now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    mapper = _mapper_of(model)
    if column not in mapper.columns:
        raise ValueError(f"{mapper.class_.__name__} has no column {column!r}")
    moment: Column[datetime] = mapper.columns[column]
    keys: tuple[ColumnElement[Any], ...] = tuple(mapper.primary_key)
    cutoff = _cutoff_for(
        moment, (utcnow() if now is None else now) - timedelta(days=days)
    )
    manager = _as_manager(db)
    deleted = 0
    while True:
        async with manager.transaction() as session:
            found = (
                await session.execute(
                    select(*keys).where(moment < cutoff).limit(batch_size)
                )
            ).all()
            if not found:
                break
            if len(keys) == 1:
                condition = keys[0].in_([row[0] for row in found])
            else:
                condition = tuple_(*keys).in_([tuple(row) for row in found])
            await session.execute(
                delete(model)
                .where(condition)
                .execution_options(synchronize_session=False)
            )
            deleted += len(found)
        if len(found) < batch_size:
            break
    return deleted


__all__: list[str] = ["purge_older_than"]

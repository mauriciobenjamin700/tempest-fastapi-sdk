"""Delete rows older than a retention period, in batches.

:func:`purge_older_than` is the generic retention job: summary tables, slow
request samples, audit trails. It deletes by primary key in batches of
``batch_size``, each batch in its own transaction, so a large backlog never
holds one long lock on the table nor one huge transaction.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Column, ColumnElement, delete, inspect, select, tuple_
from sqlalchemy.exc import NoInspectionAvailable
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


async def purge_older_than(
    db: AsyncDatabaseManager,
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

    The cut-off is a timezone-aware UTC ``datetime``: ``column`` should be a
    :class:`~tempest_fastapi_sdk.db.UtcDateTime` or
    :class:`~tempest_fastapi_sdk.db.NaiveUtcDateTime` column (the
    ``created_at`` of :class:`~tempest_fastapi_sdk.BaseModel` is one), which
    bind an aware value on both PostgreSQL and SQLite.

    Args:
        db (AsyncDatabaseManager): Where the table lives.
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
            is negative, ``batch_size`` is not positive, or ``now`` is naive.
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
    cutoff = (utcnow() if now is None else now) - timedelta(days=days)
    deleted = 0
    while True:
        async with db.transaction() as session:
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

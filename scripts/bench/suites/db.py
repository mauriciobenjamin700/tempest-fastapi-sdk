"""Repository operations without HTTP: per-call cost and pool behaviour.

Each operation opens its own session from :class:`AsyncDatabaseManager`,
runs one repository call (or the hand-written equivalent), and closes the
session — what one request does, minus FastAPI. Running the same read at
concurrency 1 and 32 shows what the pool does once more operations are in
flight than it holds connections: the manager's default PostgreSQL pool is
``pool_size=10`` plus ``max_overflow=20``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from uuid import UUID

from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from scripts.bench.ops_runner import bench_op
from scripts.bench.scenario import OpResult, Suite
from scripts.bench.scenarios.db import (
    SEED_ROWS,
    BenchItemModel,
    BenchWriteModel,
    postgres_url,
    prepare_database,
    seed_id,
    sqlite_url,
)
from tempest_fastapi_sdk.db import AsyncDatabaseManager, BaseRepository

BATCH_SIZE: int = 100
"""Rows per bulk insert operation."""

SessionWork = Callable[[AsyncSession, int], Awaitable[object]]
"""What one operation does with its session and index."""


def _row_id(index: int) -> UUID:
    """Map an operation index (negative during warm-up) to a seed id.

    Args:
        index (int): Operation index.

    Returns:
        UUID: An id that exists in ``bench_item``.
    """
    return seed_id(abs(index) % SEED_ROWS)


async def _repo_get(session: AsyncSession, index: int) -> object:
    """``get_by_id`` through the repository.

    Args:
        session (AsyncSession): Session.
        index (int): Operation index.

    Returns:
        object: The row.
    """
    return await BaseRepository(session, model=BenchItemModel).get_by_id(_row_id(index))


async def _raw_get(session: AsyncSession, index: int) -> object:
    """The same lookup as a hand-written ``select``.

    Args:
        session (AsyncSession): Session.
        index (int): Operation index.

    Returns:
        object: The row.
    """
    result = await session.execute(
        select(BenchItemModel).where(BenchItemModel.id == _row_id(index))
    )
    return result.scalars().one()


async def _repo_page(session: AsyncSession, index: int) -> object:
    """``paginate`` page 10 of 20 through the repository.

    Args:
        session (AsyncSession): Session.
        index (int): Unused.

    Returns:
        object: The page envelope.
    """
    return await BaseRepository(session, model=BenchItemModel).paginate(
        page=10, page_size=20
    )


async def _raw_page(session: AsyncSession, index: int) -> object:
    """Count the table, then page, as written by hand.

    Args:
        session (AsyncSession): Session.
        index (int): Unused.

    Returns:
        object: Total and rows.
    """
    total = await session.scalar(select(func.count()).select_from(BenchItemModel))
    query = select(BenchItemModel).order_by(BenchItemModel.created_at.desc())
    result = await session.execute(query.offset(180).limit(20))
    return total, list(result.scalars().all())


async def _repo_add(session: AsyncSession, index: int) -> object:
    """``add`` one row through the repository (commit + refresh).

    Args:
        session (AsyncSession): Session.
        index (int): Operation index.

    Returns:
        object: The row.
    """
    return await BaseRepository(session, model=BenchWriteModel).add(
        BenchWriteModel(name=f"op-{index}", quantity=1)
    )


async def _raw_add(session: AsyncSession, index: int) -> object:
    """Insert one row with ``session.add`` + ``commit``.

    Args:
        session (AsyncSession): Session.
        index (int): Operation index.

    Returns:
        object: The row.
    """
    row = BenchWriteModel(name=f"op-{index}", quantity=1)
    session.add(row)
    await session.commit()
    return row


async def _repo_add_all(session: AsyncSession, index: int) -> object:
    """``add_all`` a batch through the repository (one refresh per row).

    Args:
        session (AsyncSession): Session.
        index (int): Operation index.

    Returns:
        object: The rows.
    """
    rows = [BenchWriteModel(name=f"b-{index}", quantity=i) for i in range(BATCH_SIZE)]
    return await BaseRepository(session, model=BenchWriteModel).add_all(rows)


async def _repo_bulk_values(session: AsyncSession, index: int) -> object:
    """``bulk_create_values`` a batch through the repository.

    Args:
        session (AsyncSession): Session.
        index (int): Operation index.

    Returns:
        object: What the repository returns.
    """
    rows = [{"name": f"v-{index}", "quantity": i} for i in range(BATCH_SIZE)]
    return await BaseRepository(session, model=BenchWriteModel).bulk_create_values(rows)


async def _raw_bulk_insert(session: AsyncSession, index: int) -> object:
    """Insert a batch with one executemany ``insert`` + ``commit``.

    Args:
        session (AsyncSession): Session.
        index (int): Operation index.

    Returns:
        object: ``None``.
    """
    rows = [{"name": f"r-{index}", "quantity": i} for i in range(BATCH_SIZE)]
    await session.execute(insert(BenchWriteModel), rows)
    await session.commit()
    return None


def _per_session(
    db: AsyncDatabaseManager, work: SessionWork
) -> Callable[[int], Awaitable[object]]:
    """Wrap ``work`` so each call opens and closes its own session.

    Args:
        db (AsyncDatabaseManager): Manager.
        work (SessionWork): What to do with the session.

    Returns:
        Callable[[int], Awaitable[object]]: The operation for ``bench_op``.
    """

    async def operation(index: int) -> object:
        """Run one unit of work on a fresh session.

        Args:
            index (int): Operation index.

        Returns:
            object: What ``work`` returned.
        """
        session = await db.get_session()
        try:
            return await work(session, index)
        finally:
            await session.close()

    return operation


async def _run(db_url: str, backend: str, quick: bool) -> list[OpResult]:
    """Measure every operation on one backend.

    Args:
        db_url (str): Database URL.
        backend (str): Name used in result labels.
        quick (bool): Smaller counts for a smoke pass.

    Returns:
        list[OpResult]: One result per operation and concurrency.
    """
    reads = 500 if quick else 20_000
    writes = 200 if quick else 5_000
    batches = 20 if quick else 500
    warmup = 20 if quick else 200
    db = AsyncDatabaseManager(db_url)
    await db.connect()
    try:
        await prepare_database(db)
        plan: list[tuple[str, SessionWork, int, int, str]] = [
            ("raw_get", _raw_get, reads, 1, "select by id"),
            ("repo_get_by_id", _repo_get, reads, 1, "BaseRepository.get_by_id"),
            ("raw_get", _raw_get, reads, 32, "select by id"),
            ("repo_get_by_id", _repo_get, reads, 32, "BaseRepository.get_by_id"),
            ("raw_page", _raw_page, reads, 1, "count(table) + offset/limit, 10k rows"),
            (
                "repo_paginate",
                _repo_page,
                reads,
                1,
                "paginate: count(ordered subquery) + offset/limit",
            ),
            ("raw_add", _raw_add, writes, 1, "add + commit"),
            ("repo_add", _repo_add, writes, 1, "add: commit + refresh"),
            ("raw_add", _raw_add, writes, 32, "add + commit"),
            ("repo_add", _repo_add, writes, 32, "add: commit + refresh"),
            (
                "raw_bulk_insert",
                _raw_bulk_insert,
                batches,
                1,
                f"executemany, {BATCH_SIZE} rows/op",
            ),
            (
                "repo_bulk_create_values",
                _repo_bulk_values,
                batches,
                1,
                f"{BATCH_SIZE} rows/op",
            ),
            ("repo_add_all", _repo_add_all, batches, 1, f"{BATCH_SIZE} rows/op"),
        ]
        results: list[OpResult] = []
        for name, work, operations, concurrency, note in plan:
            results.append(
                await bench_op(
                    "db",
                    f"{backend}_{name}",
                    _per_session(db, work),
                    operations=operations,
                    concurrency=concurrency,
                    warmup=warmup,
                    note=note,
                )
            )
        return results
    finally:
        await db.disconnect()


async def run_sqlite(env: Mapping[str, str], quick: bool) -> list[OpResult]:
    """Suite runner on the SQLite file.

    Args:
        env (Mapping[str, str]): Service env (unused).
        quick (bool): Smoke pass.

    Returns:
        list[OpResult]: Results.
    """
    return await _run(sqlite_url(), "sqlite", quick)


async def run_postgres(env: Mapping[str, str], quick: bool) -> list[OpResult]:
    """Suite runner on the runner's PostgreSQL container.

    Args:
        env (Mapping[str, str]): Service env; ``BENCH_POSTGRES_URL`` is read
            from the process environment the runner set.
        quick (bool): Smoke pass.

    Returns:
        list[OpResult]: Results.
    """
    return await _run(postgres_url(), "postgres", quick)


_HERE = "scripts.bench.suites.db"

SUITES: list[Suite] = [
    Suite(
        name="db_sqlite_ops",
        area="db",
        description="repository vs raw SQLAlchemy on SQLite, no HTTP",
        runner=f"{_HERE}:run_sqlite",
    ),
    Suite(
        name="db_postgres_ops",
        area="db",
        description="repository vs raw SQLAlchemy on PostgreSQL, no HTTP",
        runner=f"{_HERE}:run_postgres",
        services=("postgres",),
    ),
]

__all__: list[str] = ["SUITES", "run_postgres", "run_sqlite"]

"""``deletion_impact`` against the delete it predicts, over generated schemas.

Each seed builds a schema and its rows, asks for the impact of every record and
then deletes that record for real inside a transaction that is rolled back,
once with a ``DELETE`` statement and once with ``session.delete``. The two must
agree on whether the delete fails and, when it does not, on every table.

SQLite runs in the default suite. PostgreSQL, whose trigger order is what
decides some of the refusals, needs ``TEST_POSTGRES_URL`` or a docker daemon
(``make test-docker``); it works in a schema of its own.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections import Counter
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Column, ForeignKey, Integer, Table, insert, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import StaticPool

from tempest_fastapi_sdk.db import enable_sqlite_foreign_keys
from tests.db._deletion_graphs import check_record, check_seed

SQLITE_SEEDS: range = range(15)
POSTGRES_SEEDS: range = range(30)
POSTGRES_IMAGES: tuple[str, ...] = ("postgres:16-alpine", "postgres:18-alpine")
POSTGRES_CONTAINER: str = "tempest-deletion-impact-live"
POSTGRES_SCHEMA: str = "deletion_graphs"


def _assert_agreement(outcomes: list[str]) -> None:
    """Fail on a wrong prediction, or when the seeds stopped covering a case.

    Args:
        outcomes (list[str]): What ``check_seed`` returned.
    """
    wrong = [line for line in outcomes if ": WRONG" in line]
    assert not wrong, "\n".join(wrong[:10])
    seen = Counter(line.split(" ", 2)[2] for line in outcomes)
    for case in ("db: ok", "db: blocked", "orm: ok", "orm: blocked"):
        assert seen[case] >= 50, seen


async def test_sqlite_deletes_what_was_predicted() -> None:
    outcomes: list[str] = []
    for seed in SQLITE_SEEDS:
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        enable_sqlite_foreign_keys(engine)
        try:
            outcomes += await check_seed(engine, seed)
        finally:
            await engine.dispose()
    _assert_agreement(outcomes)


def _shared_child(tables: tuple[str, str], ondelete: str | None) -> type[Any]:
    """Build a record whose two children both own a third row.

    ``leaf`` cascades from ``owner`` and is held by ``holder``, so the delete
    of the root goes through only when ``owner`` is dealt with first.

    Args:
        tables (tuple[str, str]): ``owner`` and ``holder``, in the order to
            declare them.
        ondelete (str | None): Action of the key to ``holder``.

    Returns:
        type[Any]: The mapped class of the root.
    """

    class Base(DeclarativeBase):
        """Schema of one case."""

    class Root(Base):
        """The record."""

        __tablename__ = "root"
        id: Mapped[int] = mapped_column(primary_key=True)

    for name in tables:
        Table(
            name,
            Base.metadata,
            Column("id", Integer, primary_key=True),
            Column("root_id", ForeignKey("root.id", ondelete="CASCADE")),
        )
    Table(
        "leaf",
        Base.metadata,
        Column("id", Integer, primary_key=True),
        Column("owner_id", ForeignKey("owner.id", ondelete="CASCADE")),
        Column("holder_id", ForeignKey("holder.id", ondelete=ondelete)),
    )
    return Root


async def _outcome_by_order(engine: AsyncEngine, ondelete: str | None) -> list[str]:
    """Delete the root of :func:`_shared_child`, its tables created either way.

    The models declare the tables in one order and then in the other, as they
    may after a few migrations: the order that counts is the database's.

    Args:
        engine (AsyncEngine): The database.
        ondelete (str | None): Action of the key that holds ``leaf``.

    Returns:
        list[str]: ``ok``, ``blocked`` or ``WRONG`` with ``owner`` created
        first, then with ``holder`` created first.
    """
    outcomes: list[str] = []
    orders: list[tuple[str, str]] = [("owner", "holder"), ("holder", "owner")]
    for created in orders:
        metadata = _shared_child(created, ondelete).metadata
        async with engine.begin() as connection:
            await connection.run_sync(metadata.create_all)
            await connection.execute(insert(metadata.tables["root"]), {"id": 1})
            for name in created:
                await connection.execute(
                    insert(metadata.tables[name]), {"id": 1, "root_id": 1}
                )
            await connection.execute(
                insert(metadata.tables["leaf"]),
                {"id": 1, "owner_id": 1, "holder_id": 1},
            )
        roots = [_shared_child(declared, ondelete) for declared in orders]
        either = {
            await check_record(engine, root.metadata, root, 1, orm_cascade=False)
            for root in roots
        }
        outcomes.append(" and ".join(sorted(either)))
        async with engine.begin() as connection:
            await connection.run_sync(metadata.drop_all)
    return outcomes


async def test_sqlite_runs_the_actions_in_reverse_order_of_creation() -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    enable_sqlite_foreign_keys(engine)
    try:
        assert await _outcome_by_order(engine, "RESTRICT") == ["blocked", "ok"]
        assert await _outcome_by_order(engine, None) == ["ok", "ok"]
    finally:
        await engine.dispose()


@pytest.fixture(scope="module", params=POSTGRES_IMAGES)
def postgres_url(request: pytest.FixtureRequest) -> Iterator[str]:
    """Yield a PostgreSQL URL: ``TEST_POSTGRES_URL`` or a fresh container.

    Args:
        request (pytest.FixtureRequest): Carries the image to start.

    Yields:
        str: An async SQLAlchemy URL.
    """
    configured = os.environ.get("TEST_POSTGRES_URL")
    if configured:
        if request.param != POSTGRES_IMAGES[0]:
            pytest.skip("TEST_POSTGRES_URL is one server")
        yield configured
        return
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not installed")
    started = subprocess.run(
        [
            *("docker", "run", "-d", "--rm", "--name", POSTGRES_CONTAINER),
            *("-e", "POSTGRES_PASSWORD=probe", "-e", "POSTGRES_DB=probe"),
            *("-p", "127.0.0.1::5432", request.param),
        ],
        capture_output=True,
        text=True,
    )
    if started.returncode != 0:
        pytest.skip(f"could not start {request.param}: {started.stderr.strip()}")
    try:
        probe = [
            *("docker", "exec", POSTGRES_CONTAINER),
            *("pg_isready", "-h", "127.0.0.1", "-U", "postgres"),
        ]
        for _ in range(60):
            if subprocess.run(probe, capture_output=True).returncode == 0:
                break
            time.sleep(1)
        else:
            pytest.skip("postgres never became ready")
        published = subprocess.run(
            ["docker", "port", POSTGRES_CONTAINER, "5432/tcp"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()[0]
        yield f"postgresql+asyncpg://postgres:probe@{published}/probe"
    finally:
        subprocess.run(["docker", "rm", "-f", POSTGRES_CONTAINER], capture_output=True)


@pytest.mark.docker
async def test_postgres_deletes_what_was_predicted(postgres_url: str) -> None:
    engine = create_async_engine(
        postgres_url,
        connect_args={"server_settings": {"search_path": POSTGRES_SCHEMA}},
    )
    drop = text(f"DROP SCHEMA IF EXISTS {POSTGRES_SCHEMA} CASCADE")
    outcomes: list[str] = []
    try:
        for seed in POSTGRES_SEEDS:
            async with engine.begin() as connection:
                await connection.execute(drop)
                await connection.execute(text(f"CREATE SCHEMA {POSTGRES_SCHEMA}"))
            outcomes += await check_seed(engine, seed)
            await engine.dispose()
        async with engine.begin() as connection:
            await connection.execute(drop)
    finally:
        await engine.dispose()
    _assert_agreement(outcomes)


@pytest.mark.docker
async def test_postgres_runs_the_actions_in_order_of_creation(
    postgres_url: str,
) -> None:
    """``NO ACTION`` is refused by the order too, unlike in SQLite."""
    engine = create_async_engine(
        postgres_url,
        connect_args={"server_settings": {"search_path": POSTGRES_SCHEMA}},
    )
    drop = text(f"DROP SCHEMA IF EXISTS {POSTGRES_SCHEMA} CASCADE")
    try:
        async with engine.begin() as connection:
            await connection.execute(drop)
            await connection.execute(text(f"CREATE SCHEMA {POSTGRES_SCHEMA}"))
        for ondelete in ("RESTRICT", None):
            assert await _outcome_by_order(engine, ondelete) == ["ok", "blocked"]
        async with engine.begin() as connection:
            await connection.execute(drop)
    finally:
        await engine.dispose()

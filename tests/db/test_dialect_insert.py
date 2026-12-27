"""``dialect_insert`` and ``bulk_upsert(returning=..., set_=..., commit=...)`` (#913).

Runs on SQLite and on PostgreSQL. PostgreSQL comes from
``TEST_POSTGRES_URL`` when it is set, otherwise from a throwaway
``postgres:16-alpine`` container; without docker the PostgreSQL half is
skipped.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import (
    ColumnElement,
    String,
    case,
    create_engine,
    create_mock_engine,
    select,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import Insert as PostgreSQLInsert
from sqlalchemy.dialects.sqlite import Insert as SQLiteInsert
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from tempest_fastapi_sdk.db import (
    BaseRepository,
    IntegerPrimaryKeyMixin,
    NaiveTimestampMixin,
    dialect_insert,
)

POSTGRES_IMAGE: str = "postgres:16-alpine"
POSTGRES_CONTAINER: str = "tempest-dialect-insert-live"
POSTGRES_PORT: int = 55913


class UpsertBase(DeclarativeBase):
    """Declarative base local to this module."""


class ErrorCount(IntegerPrimaryKeyMixin, NaiveTimestampMixin, UpsertBase):
    """An error fingerprint counted on every occurrence."""

    __tablename__ = "error_count_913"

    fingerprint: Mapped[str] = mapped_column(String(32), unique=True)
    occurrences: Mapped[int] = mapped_column(default=1)
    level: Mapped[str] = mapped_column(String(16), default="info")


@pytest.fixture(scope="module")
def postgres_url() -> Iterator[str]:
    """Yield a PostgreSQL URL: ``TEST_POSTGRES_URL`` or a fresh container.

    Yields:
        str: An async SQLAlchemy URL.
    """
    configured = os.environ.get("TEST_POSTGRES_URL")
    if configured:
        yield configured
        return
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not installed")
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        pytest.skip("docker daemon not reachable")
    subprocess.run(["docker", "rm", "-f", POSTGRES_CONTAINER], capture_output=True)
    started = subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            POSTGRES_CONTAINER,
            "-e",
            "POSTGRES_PASSWORD=probe",
            "-e",
            "POSTGRES_DB=probe",
            "-p",
            f"127.0.0.1:{POSTGRES_PORT}:5432",
            POSTGRES_IMAGE,
        ],
        capture_output=True,
        text=True,
    )
    if started.returncode != 0:
        pytest.skip(f"could not start {POSTGRES_IMAGE}: {started.stderr.strip()}")
    try:
        for _ in range(60):
            ready = subprocess.run(
                ["docker", "exec", POSTGRES_CONTAINER, "pg_isready", "-U", "postgres"],
                capture_output=True,
            )
            if ready.returncode == 0:
                break
            time.sleep(1)
        else:
            pytest.skip("postgres never became ready")
        time.sleep(1)
        yield f"postgresql+asyncpg://postgres:probe@127.0.0.1:{POSTGRES_PORT}/probe"
    finally:
        subprocess.run(["docker", "rm", "-f", POSTGRES_CONTAINER], capture_output=True)


@pytest_asyncio.fixture(
    params=["sqlite", pytest.param("postgres", marks=pytest.mark.docker)],
)
async def engine(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> AsyncIterator[AsyncEngine]:
    """Yield an engine with the error-count table, on each dialect.

    Args:
        request (pytest.FixtureRequest): Carries the dialect parameter.
        tmp_path (Path): Directory for the SQLite file.

    Yields:
        AsyncEngine: The engine; the table is dropped afterwards.
    """
    if request.param == "sqlite":
        built = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'upsert.db'}")
    else:
        built = create_async_engine(request.getfixturevalue("postgres_url"))
    async with built.begin() as connection:
        await connection.run_sync(UpsertBase.metadata.drop_all)
        await connection.run_sync(UpsertBase.metadata.create_all)
    yield built
    async with built.begin() as connection:
        await connection.run_sync(UpsertBase.metadata.drop_all)
    await built.dispose()


@pytest.fixture
def maker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Return a session factory on the parametrized engine.

    Args:
        engine (AsyncEngine): The engine.

    Returns:
        async_sessionmaker[AsyncSession]: The factory.
    """
    return async_sessionmaker(engine, expire_on_commit=False)


def _repo(session: AsyncSession) -> BaseRepository[ErrorCount, object, int]:
    """Build the integer-keyed error-count repository.

    Args:
        session (AsyncSession): The session to bind.

    Returns:
        BaseRepository[ErrorCount, object, int]: The repository.
    """
    return BaseRepository(session, model=ErrorCount)


class TestDialectInsert:
    async def test_picks_the_session_dialect(
        self, maker: async_sessionmaker[AsyncSession], engine: AsyncEngine
    ) -> None:
        expected = (
            PostgreSQLInsert if engine.dialect.name == "postgresql" else SQLiteInsert
        )
        async with maker() as session:
            assert type(dialect_insert(session, ErrorCount)) is expected
        assert type(dialect_insert(engine, ErrorCount)) is expected
        async with engine.connect() as connection:
            assert type(dialect_insert(connection, ErrorCount)) is expected

    def test_sync_session_connection_and_engine(self) -> None:
        engine = create_engine("sqlite://")
        assert type(dialect_insert(engine, ErrorCount)) is SQLiteInsert
        with engine.connect() as connection:
            assert type(dialect_insert(connection, ErrorCount)) is SQLiteInsert
        with Session(engine) as session:
            assert type(dialect_insert(session, ErrorCount)) is SQLiteInsert
        engine.dispose()

    def test_unsupported_dialect_raises(self) -> None:
        mysql = create_mock_engine("mysql://", lambda *args, **kwargs: None)
        with pytest.raises(NotImplementedError, match="'mysql' has no ON CONFLICT"):
            dialect_insert(mysql, ErrorCount)  # type: ignore[arg-type]

    def test_postgres_sql_with_case_and_returning(self) -> None:
        engine = create_async_engine("postgresql+asyncpg://u:p@127.0.0.1:1/db")
        stmt = dialect_insert(engine, ErrorCount).values(fingerprint="a")
        stmt = stmt.on_conflict_do_update(
            index_elements=["fingerprint"],
            set_={
                "occurrences": ErrorCount.occurrences + 1,
                "level": case(
                    (ErrorCount.occurrences >= 2, "error"),
                    else_=stmt.excluded.level,
                ),
            },
        ).returning(ErrorCount)
        sql = str(stmt.compile(dialect=postgresql.dialect()))
        assert "ON CONFLICT (fingerprint) DO UPDATE SET" in sql
        import re

        assert re.search(
            r"occurrences = \(error_count_913\.occurrences \+ "
            r"%\(occurrences_1\)s(?:::INTEGER)?\)",
            sql,
        )
        assert "CASE WHEN (error_count_913.occurrences >=" in sql
        assert "ELSE excluded.level END" in sql
        assert "RETURNING error_count_913.fingerprint" in sql

    async def test_do_update_with_case_returns_the_row(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        async with maker() as session:
            for _ in range(3):
                stmt = dialect_insert(session, ErrorCount).values(
                    fingerprint="boom", level="warning"
                )
                stmt = stmt.on_conflict_do_update(
                    index_elements=["fingerprint"],
                    set_={
                        "occurrences": ErrorCount.occurrences + 1,
                        "level": case(
                            (ErrorCount.occurrences >= 2, "error"),
                            else_=stmt.excluded.level,
                        ),
                    },
                ).returning(ErrorCount)
                row = (
                    await session.scalars(
                        stmt, execution_options={"populate_existing": True}
                    )
                ).one()
            await session.commit()
        assert (row.occurrences, row.level) == (3, "error")

    async def test_do_nothing_tells_whether_it_inserted(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        async with maker() as session:
            results: list[int | None] = []
            for _ in range(2):
                stmt = (
                    dialect_insert(session, ErrorCount)
                    .values(fingerprint="once")
                    .on_conflict_do_nothing(index_elements=["fingerprint"])
                    .returning(ErrorCount.id)
                )
                results.append((await session.execute(stmt)).scalar_one_or_none())
            await session.commit()
        assert results == [1, None]


class TestBulkUpsertReturning:
    async def test_rows_returns_updated_instances(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        async with maker() as session:
            repo = _repo(session)
            loaded = await repo.add(ErrorCount(fingerprint="a", occurrences=1))
            rows = await repo.bulk_upsert(
                [{"fingerprint": "a", "occurrences": 5}, {"fingerprint": "b"}],
                conflict_columns=["fingerprint"],
                update_columns=["occurrences"],
                returning="rows",
            )
        by_key = {row.fingerprint: row for row in rows}
        assert set(by_key) == {"a", "b"}
        assert by_key["a"].occurrences == 5
        assert by_key["a"] is loaded
        assert loaded.occurrences == 5

    async def test_rows_are_readable_after_commit_expires_them(
        self, engine: AsyncEngine
    ) -> None:
        async with AsyncSession(engine) as session:
            rows = await _repo(session).bulk_upsert(
                [{"fingerprint": "a", "occurrences": 4}],
                conflict_columns=["fingerprint"],
                returning="rows",
            )
            assert rows[0].occurrences == 4

    async def test_ids_and_count_modes(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        async with maker() as session:
            repo = _repo(session)
            ids = await repo.bulk_upsert(
                [{"fingerprint": "a"}, {"fingerprint": "b"}],
                conflict_columns=["fingerprint"],
                returning="ids",
            )
            count = await repo.bulk_upsert(
                [{"fingerprint": "a"}, {"fingerprint": "c"}],
                conflict_columns=["fingerprint"],
                on_conflict="nothing",
                returning="count",
            )
        assert sorted(ids) == [1, 2]
        assert count == 1

    async def test_set_callable_increments_with_excluded(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        async with maker() as session:
            repo = _repo(session)
            for _ in range(2):
                await repo.bulk_upsert(
                    [{"fingerprint": "a", "occurrences": 2}],
                    conflict_columns=["fingerprint"],
                    set_=lambda excluded: {
                        "occurrences": ErrorCount.occurrences + excluded.occurrences
                    },
                )
            assert (await repo.get({"fingerprint": "a"})).occurrences == 4

    async def test_set_mapping_with_expression(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        async with maker() as session:
            repo = _repo(session)
            for _ in range(3):
                await repo.bulk_upsert(
                    [{"fingerprint": "a"}],
                    conflict_columns=["fingerprint"],
                    set_={"occurrences": ErrorCount.occurrences + 1},
                )
            assert (await repo.get({"fingerprint": "a"})).occurrences == 3


class TestBulkUpsertConflictWhere:
    async def test_a_row_that_fails_it_is_left_alone(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        """Only the matching conflict and the new row come back."""
        async with maker() as session:
            repo = _repo(session)
            await repo.add_all(
                [
                    ErrorCount(fingerprint="open", level="info"),
                    ErrorCount(fingerprint="closed", level="final"),
                ]
            )
            rows = await repo.bulk_upsert(
                [
                    {"fingerprint": name, "occurrences": 9}
                    for name in ("open", "closed", "new")
                ],
                conflict_columns=["fingerprint"],
                update_columns=["occurrences"],
                conflict_where=ErrorCount.level != "final",
                returning="rows",
            )
            stored = {row.fingerprint: row.occurrences for row in await repo.list()}
        assert {row.fingerprint for row in rows} == {"open", "new"}
        assert stored == {"open": 9, "closed": 1, "new": 9}

    async def test_it_adds_to_the_scope_of_the_repository(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        """A caller cannot widen what a scoped repository may update."""

        class Scoped(BaseRepository[ErrorCount]):
            """Updates only rows seen once."""

            def _upsert_conflict_where(self) -> ColumnElement[bool]:
                """Return the scope.

                Returns:
                    ColumnElement[bool]: The predicate.
                """
                return ErrorCount.occurrences == 1

        async with maker() as session:
            await _repo(session).add_all(
                [
                    ErrorCount(fingerprint="a", occurrences=1),
                    ErrorCount(fingerprint="b", occurrences=2),
                    ErrorCount(fingerprint="c", occurrences=1, level="final"),
                ]
            )
            ids = await Scoped(session, model=ErrorCount).bulk_upsert(
                [{"fingerprint": name, "occurrences": 9} for name in ("a", "b", "c")],
                conflict_columns=["fingerprint"],
                conflict_where=ErrorCount.level != "final",
                returning="ids",
            )
        assert len(ids) == 1

    async def test_with_nothing_is_refused(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        """There is no update for it to restrict."""
        async with maker() as session:
            with pytest.raises(ValueError, match="conflict_where only applies"):
                await _repo(session).bulk_upsert(
                    [{"fingerprint": "a"}],
                    conflict_columns=["fingerprint"],
                    on_conflict="nothing",
                    conflict_where=ErrorCount.level != "final",
                )


class TestBulkUpsertCommit:
    async def test_commit_false_leaves_the_transaction_open(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        async with maker() as session:
            repo = _repo(session)
            await repo.bulk_upsert(
                [{"fingerprint": "a"}],
                conflict_columns=["fingerprint"],
                on_conflict="nothing",
                commit=False,
            )
            assert session.in_transaction()
            await session.rollback()
        async with maker() as session:
            assert (await session.scalars(select(ErrorCount))).all() == []

    async def test_commit_true_persists(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        async with maker() as session:
            await _repo(session).bulk_upsert(
                [{"fingerprint": "a"}],
                conflict_columns=["fingerprint"],
                on_conflict="nothing",
            )
        async with maker() as session:
            assert len((await session.scalars(select(ErrorCount))).all()) == 1


class TestBulkUpsertValidation:
    async def test_set_with_update_columns_is_refused(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        async with maker() as session:
            with pytest.raises(ValueError, match="set_ replaces update_columns"):
                await _repo(session).bulk_upsert(
                    [{"fingerprint": "a"}],
                    conflict_columns=["fingerprint"],
                    update_columns=["level"],
                    set_={"level": "x"},
                )

    async def test_returning_with_returning_ids_is_refused(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        async with maker() as session:
            with pytest.raises(ValueError, match="returning replaces returning_ids"):
                await _repo(session).bulk_upsert(  # type: ignore[call-overload]
                    [{"fingerprint": "a"}],
                    conflict_columns=["fingerprint"],
                    returning="rows",
                    returning_ids=True,
                )

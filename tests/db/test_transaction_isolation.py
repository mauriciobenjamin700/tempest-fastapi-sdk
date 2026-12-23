"""``transaction(isolation_level=...)`` on SQLite and on a real PostgreSQL.

SQLite runs on every checkout. The PostgreSQL class carries the ``docker``
marker (``make test-docker``): PostgreSQL comes from ``TEST_POSTGRES_URL``
when set, otherwise from a ``postgres:16-alpine`` container started once
per module.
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
from sqlalchemy import String, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository
from tempest_fastapi_sdk.db.transaction import savepoint, transaction

POSTGRES_IMAGE: str = "postgres:16-alpine"
POSTGRES_CONTAINER: str = "tempest-tx-isolation"
POSTGRES_PORT: int = 55813


class IsolatedRow(BaseModel):
    """Row of the isolation tests."""

    __tablename__ = "isolation_rows_for_tx_test"

    label: Mapped[str] = mapped_column(String(64), nullable=False)


async def _labels(session: AsyncSession) -> list[str]:
    """Read every label.

    Args:
        session (AsyncSession): The session to query through.

    Returns:
        list[str]: The labels, sorted.
    """
    result = await session.execute(select(IsolatedRow.label))
    return sorted(result.scalars().all())


@pytest_asyncio.fixture
async def db(tmp_path: Path) -> AsyncIterator[AsyncDatabaseManager]:
    """Yield a manager on a SQLite file.

    Args:
        tmp_path (Path): Directory of the database file.

    Yields:
        AsyncDatabaseManager: The manager, tables created.
    """
    manager = AsyncDatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'tx.db'}")
    await manager.connect()
    await manager.create_tables()
    yield manager
    await manager.disconnect()


class TestSqlite:
    """SQLite is serializable already, so a level changes nothing."""

    @pytest.mark.parametrize(
        "level",
        ["SERIALIZABLE", "REPEATABLE READ", "READ COMMITTED", "READ UNCOMMITTED"],
    )
    async def test_accepts_every_level_and_commits(
        self, db: AsyncDatabaseManager, level: str
    ) -> None:
        async with (
            db.get_session_context() as session,
            transaction(session, isolation_level=level),  # type: ignore[arg-type]
        ):
            await BaseRepository(session, model=IsolatedRow).add(
                IsolatedRow(label=level)
            )
        async with db.get_session_context() as session:
            assert await _labels(session) == [level]

    async def test_block_keeps_its_snapshot(self, db: AsyncDatabaseManager) -> None:
        async with (
            db.get_session_context() as reader,
            transaction(reader, isolation_level="REPEATABLE READ"),
        ):
            assert await _labels(reader) == []
            async with db.get_session_context() as writer:
                writer.add(IsolatedRow(label="late"))
            assert await _labels(reader) == []

    async def test_a_savepoint_still_holds_after_a_level(
        self, db: AsyncDatabaseManager
    ) -> None:
        async with db.get_session_context() as session:
            async with transaction(session, isolation_level="SERIALIZABLE"):
                pass
            with pytest.raises(LookupError):
                async with transaction(session):
                    async with savepoint(session):
                        session.add(IsolatedRow(label="pending"))
                    raise LookupError
        async with db.get_session_context() as session:
            assert await _labels(session) == []

    async def test_repository_passes_the_level_through(
        self, db: AsyncDatabaseManager
    ) -> None:
        async with db.get_session_context() as session:
            repo = BaseRepository(session, model=IsolatedRow)
            async with repo.transaction(isolation_level="REPEATABLE READ"):
                async with repo.transaction():
                    await repo.add(IsolatedRow(label="nested"))
                async with repo.transaction(isolation_level="REPEATABLE READ"):
                    pass


class TestRefusals:
    """Requests that could not be honoured raise instead of being ignored."""

    async def test_inner_block_asking_another_level(
        self, db: AsyncDatabaseManager
    ) -> None:
        async with (
            db.get_session_context() as session,
            transaction(session, isolation_level="REPEATABLE READ"),
        ):
            with pytest.raises(RuntimeError, match="already open"):
                async with transaction(session, isolation_level="SERIALIZABLE"):
                    pass

    async def test_inner_block_asking_a_level_of_a_plain_outer(
        self, db: AsyncDatabaseManager
    ) -> None:
        async with db.get_session_context() as session, transaction(session):
            with pytest.raises(RuntimeError, match="already open"):
                async with transaction(session, isolation_level="SERIALIZABLE"):
                    pass

    async def test_level_of_a_finished_block_is_forgotten(
        self, db: AsyncDatabaseManager
    ) -> None:
        async with db.get_session_context() as session:
            async with transaction(session, isolation_level="SERIALIZABLE"):
                pass
            async with transaction(session):
                with pytest.raises(RuntimeError, match="already open"):
                    async with transaction(session, isolation_level="SERIALIZABLE"):
                        pass

    async def test_session_that_already_ran_a_query(
        self, db: AsyncDatabaseManager
    ) -> None:
        async with db.get_session_context() as session:
            await session.execute(text("SELECT 1"))
            with pytest.raises(RuntimeError, match="already in a transaction"):
                async with transaction(session, isolation_level="SERIALIZABLE"):
                    pass

    @pytest.mark.parametrize("level", ["AUTOCOMMIT", "SNAPSHOT"])
    async def test_level_that_is_not_one(
        self, db: AsyncDatabaseManager, level: str
    ) -> None:
        async with db.get_session_context() as session:
            with pytest.raises(ValueError, match="isolation_level"):
                async with transaction(session, isolation_level=level):  # type: ignore[arg-type]
                    pass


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
            f"{POSTGRES_PORT}:5432",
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
                [
                    "docker",
                    "exec",
                    POSTGRES_CONTAINER,
                    "pg_isready",
                    "-h",
                    "127.0.0.1",
                    "-U",
                    "postgres",
                ],
                capture_output=True,
            )
            if ready.returncode == 0:
                break
            time.sleep(1)
        yield (f"postgresql+asyncpg://postgres:probe@127.0.0.1:{POSTGRES_PORT}/probe")
    finally:
        subprocess.run(["docker", "rm", "-f", POSTGRES_CONTAINER], capture_output=True)


@pytest_asyncio.fixture
async def pg(postgres_url: str) -> AsyncIterator[AsyncDatabaseManager]:
    """Yield a manager on PostgreSQL with one empty table and one connection.

    Args:
        postgres_url (str): Where the server is.

    Yields:
        AsyncDatabaseManager: The manager.
    """
    manager = AsyncDatabaseManager(postgres_url, pool_size=2, max_overflow=0)
    await manager.connect()
    async with manager.get_session_context() as session:
        connection = await session.connection()
        await connection.run_sync(
            lambda sync: IsolatedRow.__table__.drop(sync, checkfirst=True)  # type: ignore[attr-defined]
        )
        await connection.run_sync(
            lambda sync: IsolatedRow.__table__.create(sync)  # type: ignore[attr-defined]
        )
    yield manager
    await manager.disconnect()


async def _level(session: AsyncSession) -> str:
    """Return the isolation level the server reports.

    Args:
        session (AsyncSession): The session to ask through.

    Returns:
        str: ``SHOW transaction_isolation``.
    """
    return str((await session.execute(text("SHOW transaction_isolation"))).scalar_one())


@pytest.mark.docker
class TestPostgres:
    """The level reaches the server and leaves with the transaction."""

    async def _write(self, db: AsyncDatabaseManager, label: str) -> None:
        """Commit one row on another session.

        Args:
            db (AsyncDatabaseManager): The manager.
            label (str): The label.
        """
        async with db.get_session_context() as session:
            session.add(IsolatedRow(label=label))

    async def test_repeatable_read_keeps_one_snapshot(
        self, pg: AsyncDatabaseManager
    ) -> None:
        async with pg.get_session_context() as reader:
            async with transaction(reader, isolation_level="REPEATABLE READ"):
                assert await _level(reader) == "repeatable read"
                assert await _labels(reader) == []
                await self._write(pg, "late")
                assert await _labels(reader) == []
            assert await _labels(reader) == ["late"]

    async def test_default_block_sees_the_concurrent_commit(
        self, pg: AsyncDatabaseManager
    ) -> None:
        async with pg.get_session_context() as reader, transaction(reader):
            assert await _labels(reader) == []
            await self._write(pg, "late")
            assert await _labels(reader) == ["late"]

    async def test_level_does_not_leak_to_the_next_transaction(
        self, pg: AsyncDatabaseManager
    ) -> None:
        async with pg.get_session_context() as session:
            async with transaction(session, isolation_level="SERIALIZABLE"):
                assert await _level(session) == "serializable"
            assert await _level(session) == "read committed"

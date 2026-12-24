"""Database of the sync tests."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from tempest_fastapi_sdk import AsyncDatabaseManager
from tests._postgres import postgres_server
from tests.sync._app import TABLES, SyncTable


@pytest.fixture(scope="session")
def sync_postgres_url() -> Iterator[str]:
    """Yield a PostgreSQL URL.

    Yields:
        str: An async SQLAlchemy URL.
    """
    with postgres_server("tempest-sync-live", 55925) as url:
        yield url


@pytest_asyncio.fixture(
    params=["sqlite", pytest.param("postgres", marks=pytest.mark.docker)]
)
async def db(
    request: pytest.FixtureRequest, tmp_path: Path
) -> AsyncIterator[AsyncDatabaseManager]:
    """Yield a database with the tables created, on each dialect.

    Args:
        request (pytest.FixtureRequest): Carries the dialect.
        tmp_path (Path): Directory for the SQLite file.

    Yields:
        AsyncDatabaseManager: The connected manager.
    """

    def create(connection: Any) -> None:
        SyncTable.metadata.drop_all(connection, tables=TABLES)
        SyncTable.metadata.create_all(connection, tables=TABLES)

    def drop(connection: Any) -> None:
        SyncTable.metadata.drop_all(connection, tables=TABLES)

    url = (
        f"sqlite+aiosqlite:///{tmp_path / 'sync.db'}"
        if request.param == "sqlite"
        else request.getfixturevalue("sync_postgres_url")
    )
    manager = AsyncDatabaseManager(url)
    await manager.connect()
    async with manager.engine.begin() as connection:
        await connection.run_sync(create)
    yield manager
    async with manager.engine.begin() as connection:
        await connection.run_sync(drop)
    await manager.disconnect()

"""Tables and database fixture of the invitation tests."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tests._postgres import postgres_server
from tests.invitations._app import TABLES


def _create(connection: Any) -> None:
    """Recreate every table empty.

    Args:
        connection (Any): A sync connection.
    """
    BaseModel.metadata.drop_all(connection, tables=TABLES)
    BaseModel.metadata.create_all(connection, tables=TABLES)


def _drop(connection: Any) -> None:
    """Drop every table.

    Args:
        connection (Any): A sync connection.
    """
    BaseModel.metadata.drop_all(connection, tables=TABLES)


@pytest.fixture(scope="session")
def invitations_postgres_url() -> Iterator[str]:
    """Yield a PostgreSQL URL.

    Yields:
        str: An async SQLAlchemy URL.
    """
    with postgres_server("r112-convite-pg", 55961) as url:
        yield url


@pytest_asyncio.fixture(
    params=["sqlite", pytest.param("postgres", marks=pytest.mark.docker)]
)
async def db(
    request: pytest.FixtureRequest, tmp_path: Path
) -> AsyncIterator[AsyncDatabaseManager]:
    """Yield a database with the tables created, on each dialect.

    A file, not ``:memory:``, so each session has its own connection.

    Args:
        request (pytest.FixtureRequest): Carries the dialect.
        tmp_path (Path): Directory for the SQLite file.

    Yields:
        AsyncDatabaseManager: The connected manager.
    """
    url = (
        f"sqlite+aiosqlite:///{tmp_path / 'invitations.db'}"
        if request.param == "sqlite"
        else request.getfixturevalue("invitations_postgres_url")
    )
    manager = AsyncDatabaseManager(url)
    await manager.connect()
    async with manager.engine.begin() as connection:
        await connection.run_sync(_create)
    yield manager
    async with manager.engine.begin() as connection:
        await connection.run_sync(_drop)
    await manager.disconnect()

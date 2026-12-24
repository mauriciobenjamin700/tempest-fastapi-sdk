"""Database fixture of the notification-center tests."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
import pytest_asyncio

from tempest_fastapi_sdk import AsyncDatabaseManager
from tests._postgres import postgres_server
from tests.notifications._app import create_tables, drop_tables
from tests.queue.test_fanout_live import amqp_url as amqp_url


@pytest.fixture(scope="session")
def notifications_postgres_url() -> Iterator[str]:
    """Yield a PostgreSQL URL.

    Yields:
        str: An async SQLAlchemy URL.
    """
    with postgres_server("tempest-notifications-live", 55922) as url:
        yield url


@pytest_asyncio.fixture(
    params=["sqlite", pytest.param("postgres", marks=pytest.mark.docker)]
)
async def db(
    request: pytest.FixtureRequest, tmp_path: Path
) -> AsyncIterator[AsyncDatabaseManager]:
    """Yield a database with the tables created, on each dialect.

    A file, not ``:memory:``: the center opens sessions of its own, and an
    in-memory SQLite would hand all of them the same connection.

    Args:
        request (pytest.FixtureRequest): Carries the dialect.
        tmp_path (Path): Directory for the SQLite file.

    Yields:
        AsyncDatabaseManager: The connected manager.
    """
    url = (
        f"sqlite+aiosqlite:///{tmp_path / 'notices.db'}"
        if request.param == "sqlite"
        else request.getfixturevalue("notifications_postgres_url")
    )
    manager = AsyncDatabaseManager(url)
    await manager.connect()
    async with manager.engine.begin() as connection:
        await connection.run_sync(create_tables)
    yield manager
    async with manager.engine.begin() as connection:
        await connection.run_sync(drop_tables)
    await manager.disconnect()

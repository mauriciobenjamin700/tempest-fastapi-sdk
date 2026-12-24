"""Tables, files and database of the legal document tests."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tests._postgres import postgres_server
from tests.legal._app import TABLES


@pytest.fixture
def publish(tmp_path: Path) -> Callable[..., Path]:
    """Return a function that writes one version file.

    Args:
        tmp_path (Path): Holds the documents.

    Returns:
        Callable[..., Path]: ``publish(kind, version, text)``, answering the
        documents' root.
    """
    root = tmp_path / "legal"

    def write(kind: str, version: int, text: str) -> Path:
        folder = root / kind
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"v{version}.md").write_text(
            f"---\npublished_at: 2026-12-0{version}T09:00:00-03:00\n---\n{text}\n",
            encoding="utf-8",
        )
        return root

    return write


@pytest.fixture(scope="session")
def legal_postgres_url() -> Iterator[str]:
    """Yield a PostgreSQL URL.

    Yields:
        str: An async SQLAlchemy URL.
    """
    with postgres_server("tempest-legal-live", 55924) as url:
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
        BaseModel.metadata.drop_all(connection, tables=TABLES)
        BaseModel.metadata.create_all(connection, tables=TABLES)

    def drop(connection: Any) -> None:
        BaseModel.metadata.drop_all(connection, tables=TABLES)

    url = (
        f"sqlite+aiosqlite:///{tmp_path / 'legal.db'}"
        if request.param == "sqlite"
        else request.getfixturevalue("legal_postgres_url")
    )
    manager = AsyncDatabaseManager(url)
    await manager.connect()
    async with manager.engine.begin() as connection:
        await connection.run_sync(create)
    yield manager
    async with manager.engine.begin() as connection:
        await connection.run_sync(drop)
    await manager.disconnect()

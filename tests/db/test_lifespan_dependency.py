"""``AsyncDatabaseManager.lifespan()`` and its FastAPI lifespan dependency."""

from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.db import AsyncDatabaseManager


class TestDatabaseLifespan:
    """The context manager and the dependency built on it."""

    async def test_lifespan_connects_and_disconnects(self) -> None:
        """``lifespan()`` yields the connected manager and disposes on exit."""
        db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
        assert db.is_connected is False
        async with db.lifespan() as live:
            assert live is db
            assert db.is_connected is True
            assert await db.health_check() is True
        assert db.is_connected is False

    def test_lifespan_dependency_opens_once_for_the_app(self) -> None:
        """The engine opens at startup, survives requests, closes at shutdown."""
        db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
        database = Annotated[AsyncDatabaseManager, db.lifespan_dependency]
        app = FastAPI(dependencies=[db.lifespan_dependency])
        engines: list[int] = []

        @app.get("/one")
        async def one(
            manager: database,
            session: Annotated[AsyncSession, Depends(db.session_dependency)],
        ) -> int:
            engines.append(id(manager.engine))
            result = await session.execute(text("SELECT 1"))
            return int(result.scalar_one())

        assert db.is_connected is False
        with TestClient(app) as client:
            assert db.is_connected is True
            assert client.get("/one").json() == 1
            assert client.get("/one").json() == 1
        assert db.is_connected is False
        assert len(set(engines)) == 1

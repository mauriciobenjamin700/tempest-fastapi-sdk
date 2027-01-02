"""``QueryScopeMiddleware`` and ``install_query_warning`` (#1356)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import event, text

from tempest_fastapi_sdk.api import QueryScopeMiddleware, install_query_warning
from tempest_fastapi_sdk.db import (
    AsyncDatabaseManager,
    QueryCounter,
    current_query_stats,
)
from tempest_fastapi_sdk.settings import DatabaseSettings

LOGGER: str = "tempest_fastapi_sdk.db.query_counter"


def build_app(db: AsyncDatabaseManager, *, warn_repeated: int | None) -> FastAPI:
    """Build an app whose lifespan connects ``db``, as a service does.

    Args:
        db (AsyncDatabaseManager): A manager that is not connected.
        warn_repeated (int | None): Forwarded to ``install_query_warning``.

    Returns:
        FastAPI: The app.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[dict[str, str]]:
        await db.connect()
        yield {"greeting": "hi"}
        await db.disconnect()

    app = FastAPI(lifespan=lifespan)

    @app.get("/repeat/{times}")
    async def repeat(times: int, request: Request) -> dict[str, str | int]:
        async with db.get_session_context() as session:
            for value in range(times):
                await session.execute(text(f"SELECT {value}"))
        return {
            "greeting": request.state.greeting,
            "count": current_query_stats().count,
        }

    install_query_warning(app, db, warn_repeated=warn_repeated)
    return app


def warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the warnings of the counter.

    Args:
        caplog (pytest.LogCaptureFixture): Captured logs.

    Returns:
        list[str]: The messages.
    """
    return [r.getMessage() for r in caplog.records if r.name == LOGGER]


@pytest.fixture
def manager() -> AsyncDatabaseManager:
    """Return a manager that is not connected yet.

    Returns:
        AsyncDatabaseManager: In-memory SQLite.
    """
    return AsyncDatabaseManager("sqlite+aiosqlite://")


class TestInstall:
    def test_one_warning_with_sql_and_caller(
        self, manager: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        with TestClient(build_app(manager, warn_repeated=3)) as client:
            assert client.get("/repeat/2").status_code == 200
            assert warnings(caplog) == []
            assert client.get("/repeat/5").json()["greeting"] == "hi"
            (message,) = warnings(caplog)
            assert "repeated 3 times" in message and "SELECT ?" in message
            assert "test_query_scope.py" in message and "in repeat" in message
            client.get("/repeat/3")
        assert len(warnings(caplog)) == 2

    def test_none_installs_nothing(
        self, manager: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        app = build_app(manager, warn_repeated=None)
        assert app.user_middleware == []
        with TestClient(app) as client:
            assert client.get("/repeat/9").json()["count"] == 0
        assert warnings(caplog) == []

    async def test_counter_leaves_with_the_lifespan(
        self, manager: AsyncDatabaseManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        counters: list[QueryCounter] = []
        attach = QueryCounter.attach

        def spy(self: QueryCounter) -> None:
            counters.append(self)
            attach(self)

        monkeypatch.setattr(QueryCounter, "attach", spy)
        app = build_app(manager, warn_repeated=3)
        async with app.router.lifespan_context(app):
            (counter,) = counters
            assert counter.attached
            engine = manager.engine.sync_engine
            assert event.contains(engine, "before_cursor_execute", counter._before)
        assert not counter.attached
        assert not event.contains(engine, "before_cursor_execute", counter._before)

    async def test_connected_by_a_lifespan_dependency(
        self, manager: AsyncDatabaseManager
    ) -> None:
        app = FastAPI(dependencies=[manager.lifespan_dependency])
        install_query_warning(app, manager, warn_repeated=3)
        async with app.router.lifespan_context(app):
            assert manager.is_connected

    async def test_database_never_connected(
        self, manager: AsyncDatabaseManager
    ) -> None:
        app = FastAPI()
        install_query_warning(app, manager, warn_repeated=3)
        with pytest.raises(RuntimeError, match="not connected"):
            async with app.router.lifespan_context(app):
                pass

    def test_limit_below_two_is_refused(self, manager: AsyncDatabaseManager) -> None:
        with pytest.raises(ValueError, match="warn_repeated"):
            install_query_warning(FastAPI(), manager, warn_repeated=1)


class TestMiddleware:
    async def test_each_request_has_its_scope(self, db: AsyncDatabaseManager) -> None:
        app = FastAPI()
        app.add_middleware(QueryScopeMiddleware)

        @app.get("/")
        async def one() -> int:
            async with db.engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
            return current_query_stats().count

        counter = QueryCounter(db.engine)
        counter.attach()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as http:
            first = (await http.get("/")).json()
            assert first > 0
            assert (await http.get("/")).json() == first
        counter.detach()


class TestSettings:
    def test_off_by_default_and_ignored_in_production(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Flagged(DatabaseSettings):
            """A service that decides production by a field."""

            LIVE: bool = False

            def is_production(self) -> bool:
                """Read the field.

                Returns:
                    bool: The field.
                """
                return self.LIVE

        url = "postgresql+asyncpg://u:p@h/d"
        assert DatabaseSettings().query_warning_kwargs() == {"warn_repeated": None}
        monkeypatch.setenv("QUERY_WARN_REPEATED", "3")
        development = Flagged(DATABASE_URL=url)
        assert development.query_warning_kwargs() == {"warn_repeated": 3}
        live = Flagged(DATABASE_URL=url, LIVE=True)
        assert live.query_warning_kwargs() == {"warn_repeated": None}

    def test_below_two_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            DatabaseSettings(QUERY_WARN_REPEATED=1)

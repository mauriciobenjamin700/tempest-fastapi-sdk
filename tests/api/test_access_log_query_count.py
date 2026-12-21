"""Tests for ``AccessLogMiddleware(include_query_count=True)``."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import text

from tempest_fastapi_sdk.api import AccessLogMiddleware
from tempest_fastapi_sdk.db import (
    AsyncDatabaseManager,
    QueryCounter,
    current_query_stats,
)

LOGGER_NAME: str = "tempest.access.query_count"


@pytest_asyncio.fixture
async def counted_db(
    db: AsyncDatabaseManager,
) -> AsyncGenerator[AsyncDatabaseManager]:
    """Yield the in-memory database with a ``QueryCounter`` attached.

    Args:
        db (AsyncDatabaseManager): The per-test SQLite database.

    Yields:
        AsyncDatabaseManager: The same manager, instrumented.
    """
    counter = QueryCounter(db.engine)
    counter.attach()
    try:
        yield db
    finally:
        counter.detach()


def build_app(
    db: AsyncDatabaseManager, *, include_query_count: bool = False
) -> FastAPI:
    """Build an app whose ``/queries/{n}`` route runs ``n`` statements.

    Args:
        db (AsyncDatabaseManager): The instrumented database.
        include_query_count (bool): Forwarded to :class:`AccessLogMiddleware`.

    Returns:
        FastAPI: The configured application.
    """
    app: FastAPI = FastAPI()

    @app.get("/queries/{n}")
    async def queries(n: int) -> dict[str, int]:
        async with db.get_session_context() as session:
            for _ in range(n):
                await session.execute(text("SELECT 1"))
                await asyncio.sleep(0)
        return {"seen": current_query_stats().count}

    @app.get("/none")
    async def none() -> dict[str, int]:
        return {"seen": current_query_stats().count}

    app.add_middleware(
        AccessLogMiddleware,
        logger_name=LOGGER_NAME,
        include_query_count=include_query_count,
    )
    return app


def access_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return the access log records the middleware wrote.

    Args:
        caplog (pytest.LogCaptureFixture): The log capture fixture.

    Returns:
        list[logging.LogRecord]: Records emitted on :data:`LOGGER_NAME`.
    """
    return [r for r in caplog.records if r.name == LOGGER_NAME]


class TestQueryCountField:
    async def test_default_record_has_no_query_fields(
        self,
        counted_db: AsyncDatabaseManager,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        app = build_app(counted_db)
        transport = httpx.ASGITransport(app=app)
        with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                response = await client.get("/queries/3")
        assert response.json() == {"seen": 0}
        (record,) = access_records(caplog)
        assert not hasattr(record, "query_count")
        assert not hasattr(record, "query_ms")

    async def test_opt_in_adds_count_and_time(
        self,
        counted_db: AsyncDatabaseManager,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        app = build_app(counted_db, include_query_count=True)
        transport = httpx.ASGITransport(app=app)
        with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                response = await client.get("/queries/3")
        (record,) = access_records(caplog)
        assert record.query_count == response.json()["seen"]
        assert record.query_count >= 3
        assert isinstance(record.query_ms, float)
        assert record.query_ms > 0.0

    async def test_request_without_queries_logs_zero(
        self,
        counted_db: AsyncDatabaseManager,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        app = build_app(counted_db, include_query_count=True)
        transport = httpx.ASGITransport(app=app)
        with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                await client.get("/none")
        (record,) = access_records(caplog)
        assert record.query_count == 0
        assert record.query_ms == 0.0

    async def test_concurrent_requests_are_isolated(
        self,
        counted_db: AsyncDatabaseManager,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        app = build_app(counted_db, include_query_count=True)
        transport = httpx.ASGITransport(app=app)
        sizes = (1, 9, 4, 15, 2, 7)
        with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                await client.get("/queries/1")
                caplog.clear()
                responses = await asyncio.gather(
                    *(client.get(f"/queries/{n}") for n in sizes)
                )
        overhead = responses[0].json()["seen"] - 1
        by_path = {r.http_path: r.query_count for r in access_records(caplog)}
        assert by_path == {f"/queries/{n}": n + overhead for n in sizes}
        assert [r.json()["seen"] for r in responses] == [n + overhead for n in sizes]

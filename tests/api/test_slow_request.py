"""Tests for ``SlowRequestMiddleware`` and ``SlowRequestSample``."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncGenerator, AsyncIterator, Mapping
from datetime import UTC
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from fastapi import Depends, FastAPI, Request
from fastapi.responses import StreamingResponse
from pydantic import JsonValue
from sqlalchemy import AsyncAdaptedQueuePool, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from starlette.types import Message, Receive, Scope, Send

from tempest_fastapi_sdk.api import (
    AccessLogMiddleware,
    RequestIDMiddleware,
    SlowRequestMiddleware,
    SlowRequestSample,
)
from tempest_fastapi_sdk.api.middlewares import UNMATCHED_ROUTE_LABEL
from tempest_fastapi_sdk.core.timing import timed
from tempest_fastapi_sdk.db import AsyncDatabaseManager, PoolMetrics, QueryCounter
from tempest_fastapi_sdk.metrics import RecordingSink

SLOW_LOGGER: str = "tempest.slow_request"


class Collector:
    """Async ``on_slow`` callback that keeps every sample it receives.

    Attributes:
        samples (list[SlowRequestSample]): Samples in arrival order.
        received (asyncio.Event): Set on the first sample.
    """

    def __init__(self) -> None:
        """Initialize an empty collector."""
        self.samples: list[SlowRequestSample] = []
        self.received: asyncio.Event = asyncio.Event()

    async def __call__(self, sample: SlowRequestSample) -> None:
        """Store ``sample``.

        Args:
            sample (SlowRequestSample): The reported sample.
        """
        self.samples.append(sample)
        self.received.set()


def set_principal(request: Request) -> None:
    """Dependency standing in for auth: stores the principal on the state.

    Args:
        request (Request): The current request.
    """
    request.state.user_id = "user-42"


@timed("service")
async def slow_service(delay: float) -> None:
    """Instrumented service call that sleeps ``delay`` seconds.

    Args:
        delay (float): Seconds to sleep.
    """
    await asyncio.sleep(delay)


def build_app() -> FastAPI:
    """Build an app with fast, slow, failing and streaming routes.

    Returns:
        FastAPI: The application, without middleware.
    """
    app: FastAPI = FastAPI()

    @app.get("/fast")
    async def fast() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/orders/{order_id}", dependencies=[Depends(set_principal)])
    async def order(order_id: int) -> dict[str, int]:
        await slow_service(0.02)
        return {"id": order_id}

    @app.get("/boom")
    async def boom() -> dict[str, bool]:
        await asyncio.sleep(0.02)
        raise RuntimeError("handler failed")

    @app.get("/stream")
    async def stream() -> StreamingResponse:
        async def chunks() -> AsyncIterator[bytes]:
            for index in range(3):
                await asyncio.sleep(0.05)
                yield f"chunk-{index}\n".encode()

        return StreamingResponse(chunks(), media_type="text/plain")

    return app


async def get(app: FastAPI, path: str) -> httpx.Response:
    """Send one GET through ``app`` in-process.

    Args:
        app (FastAPI): The application under test.
        path (str): Path to request.

    Returns:
        httpx.Response: The response.
    """
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        return await c.get(path)


class TestThreshold:
    async def test_fast_request_is_not_reported(self) -> None:
        collector = Collector()
        app = build_app()
        app.add_middleware(
            SlowRequestMiddleware, threshold_ms=10_000, on_slow=collector
        )
        response = await get(app, "/fast")
        assert response.status_code == 200
        assert collector.samples == []

    async def test_slow_request_is_reported_with_its_fields(self) -> None:
        collector = Collector()
        app = build_app()
        app.add_middleware(SlowRequestMiddleware, threshold_ms=10, on_slow=collector)
        response = await get(app, "/orders/7")
        assert response.status_code == 200
        (sample,) = collector.samples
        assert sample.method == "GET"
        assert sample.route == "/orders/{order_id}"
        assert sample.path == "/orders/7"
        assert sample.status == 200
        assert sample.duration_ms >= 10
        assert sample.threshold_ms == 10
        assert sample.started_at.tzinfo is UTC
        assert sample.error is None
        assert sample.request_id is None
        assert sample.attributes == {}

    async def test_zero_threshold_reports_every_request(self) -> None:
        collector = Collector()
        app = build_app()
        app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=collector)
        await get(app, "/fast")
        assert [s.route for s in collector.samples] == ["/fast"]

    def test_negative_threshold_is_refused(self) -> None:
        with pytest.raises(ValueError, match="threshold_ms"):
            SlowRequestMiddleware(build_app(), threshold_ms=-1, on_slow=Collector())


class TestRoute:
    async def test_unmatched_paths_share_one_route(self) -> None:
        collector = Collector()
        app = build_app()
        app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=collector)
        await get(app, "/wp-admin/setup.php")
        await get(app, "/.env")
        assert [(s.route, s.status) for s in collector.samples] == [
            (UNMATCHED_ROUTE_LABEL, 404),
            (UNMATCHED_ROUTE_LABEL, 404),
        ]
        assert UNMATCHED_ROUTE_LABEL == "<unmatched>"

    async def test_exempt_path_is_never_reported(self) -> None:
        collector = Collector()
        app = build_app()
        app.add_middleware(
            SlowRequestMiddleware,
            threshold_ms=0,
            on_slow=collector,
            exempt_paths=("/fast",),
            exempt_prefixes=("/orders",),
        )
        await get(app, "/fast")
        await get(app, "/orders/1")
        assert collector.samples == []


class TestCallback:
    async def test_sync_callback_runs_off_the_event_loop_thread(self) -> None:
        threads: list[int] = []

        def on_slow(sample: SlowRequestSample) -> None:
            threads.append(threading.get_ident())

        app = build_app()
        app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=on_slow)
        await get(app, "/fast")
        assert len(threads) == 1
        assert threads[0] != threading.get_ident()

    async def test_async_function_callback_is_awaited(self) -> None:
        seen: list[str] = []

        async def on_slow(sample: SlowRequestSample) -> None:
            await asyncio.sleep(0)
            seen.append(sample.route)

        app = build_app()
        app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=on_slow)
        await get(app, "/fast")
        assert seen == ["/fast"]

    async def test_callback_exception_is_logged_and_response_kept(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        async def on_slow(sample: SlowRequestSample) -> None:
            raise RuntimeError("queue is down")

        app = build_app()
        app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=on_slow)
        with caplog.at_level(logging.ERROR, logger=SLOW_LOGGER):
            response = await get(app, "/orders/3")
        assert response.status_code == 200
        assert response.json() == {"id": 3}
        (record,) = [r for r in caplog.records if r.name == SLOW_LOGGER]
        assert "on_slow callback failed" in record.getMessage()
        assert record.exc_info is not None
        assert isinstance(record.exc_info[1], RuntimeError)

    async def test_callback_runs_after_the_last_body_message(self) -> None:
        events: list[str] = []

        async def on_slow(sample: SlowRequestSample) -> None:
            events.append("on_slow")

        middleware = SlowRequestMiddleware(build_app(), threshold_ms=0, on_slow=on_slow)

        async def receive() -> Message:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: Message) -> None:
            if message["type"] == "http.response.body" and not message.get(
                "more_body", False
            ):
                events.append("last_body")
            else:
                events.append(message["type"])

        scope: Scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/fast",
            "raw_path": b"/fast",
            "root_path": "",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 1),
            "server": ("test", 80),
        }
        await middleware(scope, receive, send)
        assert events == ["http.response.start", "last_body", "on_slow"]


class TestFailingRequest:
    async def test_exception_propagates_and_is_reported_in_background(self) -> None:
        collector = Collector()

        async def failing_app(scope: Scope, receive: Receive, send: Send) -> None:
            await asyncio.sleep(0.01)
            raise RuntimeError("handler failed")

        middleware = SlowRequestMiddleware(
            failing_app, threshold_ms=0, on_slow=collector
        )

        async def receive() -> Message:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: Message) -> None:
            return None

        scope: Scope = {"type": "http", "method": "POST", "path": "/jobs"}
        with pytest.raises(RuntimeError, match="handler failed"):
            await middleware(scope, receive, send)
        await asyncio.wait_for(collector.received.wait(), timeout=1)
        (sample,) = collector.samples
        assert sample.status == 500
        assert sample.error == "RuntimeError"
        assert sample.route == UNMATCHED_ROUTE_LABEL

    async def test_server_still_answers_500(self) -> None:
        collector = Collector()
        app = build_app()
        app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=collector)
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.get("/boom")
        assert response.status_code == 500
        await asyncio.wait_for(collector.received.wait(), timeout=1)
        (sample,) = collector.samples
        assert (sample.route, sample.status, sample.error) == (
            "/boom",
            500,
            "RuntimeError",
        )


class TestAttributes:
    async def test_extractor_reads_state_set_by_a_dependency(self) -> None:
        collector = Collector()

        def attributes(request: Request) -> Mapping[str, JsonValue]:
            return {"principal_id": getattr(request.state, "user_id", None)}

        app = build_app()
        app.add_middleware(
            SlowRequestMiddleware,
            threshold_ms=0,
            on_slow=collector,
            attributes=attributes,
        )
        await get(app, "/orders/5")
        await get(app, "/fast")
        assert [s.attributes for s in collector.samples] == [
            {"principal_id": "user-42"},
            {"principal_id": None},
        ]

    async def test_extractor_failure_reports_without_attributes(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        collector = Collector()

        def attributes(request: Request) -> Mapping[str, JsonValue]:
            raise KeyError("user")

        app = build_app()
        app.add_middleware(
            SlowRequestMiddleware,
            threshold_ms=0,
            on_slow=collector,
            attributes=attributes,
        )
        with caplog.at_level(logging.ERROR, logger=SLOW_LOGGER):
            response = await get(app, "/fast")
        assert response.status_code == 200
        (sample,) = collector.samples
        assert sample.attributes == {}
        assert any(
            "attributes extractor failed" in r.getMessage() for r in caplog.records
        )

    async def test_non_json_attributes_are_dropped(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        collector = Collector()

        def attributes(request: Request) -> Mapping[str, JsonValue]:
            return {"principal": object()}  # type: ignore[dict-item]

        app = build_app()
        app.add_middleware(
            SlowRequestMiddleware,
            threshold_ms=0,
            on_slow=collector,
            attributes=attributes,
        )
        with caplog.at_level(logging.ERROR, logger=SLOW_LOGGER):
            response = await get(app, "/fast")
        assert response.status_code == 200
        (sample,) = collector.samples
        assert sample.attributes == {}
        assert any("not JSON values" in r.getMessage() for r in caplog.records)


class TestStreaming:
    async def test_duration_covers_the_whole_stream(self) -> None:
        collector = Collector()
        app = build_app()
        app.add_middleware(SlowRequestMiddleware, threshold_ms=100, on_slow=collector)
        response = await get(app, "/stream")
        assert response.text == "chunk-0\nchunk-1\nchunk-2\n"
        (sample,) = collector.samples
        assert sample.route == "/stream"
        assert sample.duration_ms >= 150


class TestLayersAndRequestId:
    async def test_layers_come_from_timed(self) -> None:
        collector = Collector()
        app = build_app()
        app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=collector)
        await get(app, "/orders/1")
        await get(app, "/fast")
        first, second = collector.samples
        assert set(first.layers) == {"service_ms"}
        assert first.layers["service_ms"] >= 20
        assert second.layers == {}

    async def test_reuses_the_access_log_accumulator(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        collector = Collector()
        app = build_app()
        app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=collector)
        app.add_middleware(
            AccessLogMiddleware,
            logger_name="tempest.access.slow",
            include_layer_timings=True,
        )
        with caplog.at_level(logging.INFO, logger="tempest.access.slow"):
            await get(app, "/orders/1")
        (record,) = [r for r in caplog.records if r.name == "tempest.access.slow"]
        (sample,) = collector.samples
        assert getattr(record, "layers", None) == sample.layers

    @pytest.mark.parametrize("request_id_outside", [True, False])
    async def test_request_id_is_carried(self, request_id_outside: bool) -> None:
        collector = Collector()
        app = build_app()
        if request_id_outside:
            app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=collector)
            app.add_middleware(RequestIDMiddleware)
        else:
            app.add_middleware(RequestIDMiddleware)
            app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=collector)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.get("/fast", headers={"X-Request-ID": "abc-123"})
        assert response.headers["X-Request-ID"] == "abc-123"
        (sample,) = collector.samples
        assert sample.request_id == "abc-123"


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


def build_query_app(db: AsyncDatabaseManager) -> FastAPI:
    """Build an app whose ``/queries/{n}`` route runs ``n`` statements.

    Args:
        db (AsyncDatabaseManager): The database to query.

    Returns:
        FastAPI: The application, without middleware.
    """
    app: FastAPI = FastAPI()

    @app.get("/queries/{n}")
    async def queries(n: int) -> dict[str, int]:
        async with db.get_session_context() as session:
            for _ in range(n):
                await session.execute(text("SELECT 1"))
        return {"n": n}

    return app


class TestQueryCount:
    async def test_counts_when_a_counter_is_attached(
        self, counted_db: AsyncDatabaseManager
    ) -> None:
        collector = Collector()
        app = build_query_app(counted_db)
        app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=collector)
        await get(app, "/queries/1")
        await get(app, "/queries/6")
        first, second = collector.samples
        assert first.query_count is not None
        assert second.query_count == first.query_count + 5
        assert second.query_ms is not None
        assert second.query_ms > 0.0

    async def test_none_without_any_counter(self, db: AsyncDatabaseManager) -> None:
        collector = Collector()
        app = build_query_app(db)
        app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=collector)
        await get(app, "/queries/3")
        (sample,) = collector.samples
        assert sample.query_count is None
        assert sample.query_ms is None

    async def test_nested_under_access_log_both_see_the_same_count(
        self,
        counted_db: AsyncDatabaseManager,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        collector = Collector()
        app = build_query_app(counted_db)
        app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=collector)
        app.add_middleware(
            AccessLogMiddleware,
            logger_name="tempest.access.slow.q",
            include_query_count=True,
        )
        with caplog.at_level(logging.INFO, logger="tempest.access.slow.q"):
            await get(app, "/queries/4")
        (record,) = [r for r in caplog.records if r.name == "tempest.access.slow.q"]
        (sample,) = collector.samples
        assert getattr(record, "query_count", None) == sample.query_count


class TestNonHttpScopes:
    async def test_lifespan_passes_through(self) -> None:
        seen: list[str] = []

        async def inner(scope: Scope, receive: Receive, send: Send) -> None:
            seen.append(scope["type"])

        middleware = SlowRequestMiddleware(inner, threshold_ms=0, on_slow=Collector())

        async def receive() -> Message:
            return {"type": "lifespan.startup"}

        async def send(message: Message) -> None:
            return None

        await middleware({"type": "lifespan"}, receive, send)
        assert seen == ["lifespan"]


def build_pool_app(engine: AsyncEngine) -> FastAPI:
    """Build an app whose ``/hold`` route keeps a connection for 0.1 s.

    Args:
        engine (AsyncEngine): A one-connection engine.

    Returns:
        FastAPI: The application, without middleware.
    """
    app: FastAPI = FastAPI()

    @app.get("/hold")
    async def hold() -> dict[str, bool]:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
            await asyncio.sleep(0.1)
        return {"ok": True}

    return app


@pytest_asyncio.fixture
async def one_connection_engine(tmp_path: Path) -> AsyncGenerator[AsyncEngine]:
    """Yield an engine whose pool holds a single connection.

    Args:
        tmp_path (Path): Per-test directory for the database file.

    Yields:
        AsyncEngine: ``pool_size=1``, ``max_overflow=0``.
    """
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'pool.db'}",
        poolclass=AsyncAdaptedQueuePool,
        pool_size=1,
        max_overflow=0,
    )
    try:
        yield engine
    finally:
        await engine.dispose()


class TestPoolWait:
    async def test_second_request_reports_its_wait(
        self, one_connection_engine: AsyncEngine
    ) -> None:
        collector = Collector()
        app = build_pool_app(one_connection_engine)
        app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=collector)
        meter = PoolMetrics(one_connection_engine, sink=RecordingSink())
        meter.attach()
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                await asyncio.gather(client.get("/hold"), client.get("/hold"))
        finally:
            meter.detach()
        waits = sorted(s.pool_wait_ms or 0.0 for s in collector.samples)
        assert all(s.pool_wait_ms is not None for s in collector.samples)
        assert waits[-1] >= 50

    async def test_none_without_pool_metrics(
        self, one_connection_engine: AsyncEngine
    ) -> None:
        collector = Collector()
        app = build_pool_app(one_connection_engine)
        app.add_middleware(SlowRequestMiddleware, threshold_ms=0, on_slow=collector)
        await get(app, "/hold")
        (sample,) = collector.samples
        assert sample.pool_wait_ms is None

"""Pure-ASGI behaviour of the observability middlewares (issue #948).

``RequestIDMiddleware``, ``PrometheusMiddleware`` and
``GracefulShutdownMiddleware.wrap`` used to run on ``BaseHTTPMiddleware``.
These tests pin what changed with the rewrite and what had to stay.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import ClassVar

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.responses import JSONResponse, StreamingResponse
from httpx import ASGITransport, AsyncClient
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.testclient import TestClient
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tempest_fastapi_sdk.api import (
    PrometheusMiddleware,
    RequestIDMiddleware,
    make_prometheus_registry,
)
from tempest_fastapi_sdk.api.middlewares.graceful import (
    GracefulShutdownMiddleware,
)
from tempest_fastapi_sdk.core import get_request_id


class _SeenAtResponseStart:
    """Record the request id visible when ``http.response.start`` passes."""

    seen: ClassVar[list[str | None]] = []

    def __init__(self, app: ASGIApp) -> None:
        """Wrap ``app``.

        Args:
            app (ASGIApp): The downstream application.
        """
        self.app: ASGIApp = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Forward the call, noting the context variable at response start.

        Args:
            scope (Scope): The ASGI scope.
            receive (Receive): The receive channel.
            send (Send): The send channel.
        """

        async def _send(message: Message) -> None:
            if message["type"] == "http.response.start":
                _SeenAtResponseStart.seen.append(get_request_id())
            await send(message)

        await self.app(scope, receive, _send)


@pytest.mark.parametrize(
    "cls",
    [RequestIDMiddleware, PrometheusMiddleware],
)
def test_middleware_is_not_a_base_http_middleware(cls: type) -> None:
    assert not issubclass(cls, BaseHTTPMiddleware)


class TestRequestID:
    async def test_outer_send_wrapper_sees_the_bound_id(self) -> None:
        _SeenAtResponseStart.seen = []
        app = FastAPI()
        app.add_middleware(RequestIDMiddleware)
        app.add_middleware(_SeenAtResponseStart)

        @app.get("/p")
        async def p() -> dict[str, str]:
            return {}

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as client:
            response = await client.get("/p", headers={"X-Request-ID": "rid-1"})
        assert response.headers["x-request-id"] == "rid-1"
        assert _SeenAtResponseStart.seen == ["rid-1"]

    async def test_overrides_a_header_the_handler_set(self) -> None:
        app = FastAPI()
        app.add_middleware(RequestIDMiddleware)

        @app.get("/p")
        async def p() -> JSONResponse:
            return JSONResponse({}, headers={"X-Request-ID": "from-handler"})

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as client:
            response = await client.get("/p", headers={"X-Request-ID": "rid-2"})
        assert response.headers.get_list("x-request-id") == ["rid-2"]

    async def test_streamed_body_sees_the_id(self) -> None:
        app = FastAPI()
        app.add_middleware(RequestIDMiddleware)

        @app.get("/s")
        async def s() -> StreamingResponse:
            async def body() -> AsyncIterator[bytes]:
                await asyncio.sleep(0)
                yield str(get_request_id()).encode()

            return StreamingResponse(body())

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as client:
            response = await client.get("/s", headers={"X-Request-ID": "rid-3"})
        assert response.text == "rid-3"
        assert get_request_id() is None

    def test_custom_header_name_is_read_case_insensitively(self) -> None:
        app = FastAPI()
        app.add_middleware(RequestIDMiddleware, header_name="X-Trace-Id")

        @app.get("/p")
        async def p() -> dict[str, str | None]:
            return {"rid": get_request_id()}

        with TestClient(app) as client:
            response = client.get("/p", headers={"x-trace-id": "trace-9"})
        assert response.json() == {"rid": "trace-9"}
        assert response.headers["X-Trace-Id"] == "trace-9"

    def test_lifespan_and_websocket_pass_through(self) -> None:
        started: list[bool] = []

        @asynccontextmanager
        async def lifespan(_: FastAPI) -> AsyncIterator[None]:
            started.append(True)
            yield

        app = FastAPI(lifespan=lifespan)
        app.add_middleware(RequestIDMiddleware)

        @app.websocket("/ws")
        async def ws(websocket: WebSocket) -> None:
            await websocket.accept()
            await websocket.send_text(str(get_request_id()))
            await websocket.close()

        with TestClient(app) as client, client.websocket_connect("/ws") as socket:
            assert socket.receive_text() == "None"
        assert started == [True]


class TestPrometheus:
    async def test_duration_covers_the_streamed_body(self) -> None:
        registry = make_prometheus_registry()
        app = FastAPI()
        app.add_middleware(PrometheusMiddleware, registry=registry)

        @app.get("/s")
        async def s() -> StreamingResponse:
            async def body() -> AsyncIterator[bytes]:
                yield b"a"
                await asyncio.sleep(0.2)
                yield b"b"

            return StreamingResponse(body())

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as client:
            response = await client.get("/s")
        assert response.text == "ab"
        total = registry.get_sample_value(
            "http_request_duration_seconds_sum",
            {"method": "GET", "path": "/s"},
        )
        assert total is not None
        assert total >= 0.2
        assert (
            registry.get_sample_value(
                "http_requests_total",
                {"method": "GET", "path": "/s", "status": "200"},
            )
            == 1.0
        )

    async def test_exception_counts_as_500_and_releases_the_gauge(self) -> None:
        registry = make_prometheus_registry()
        app = FastAPI()
        app.add_middleware(PrometheusMiddleware, registry=registry)

        @app.get("/boom")
        async def boom() -> None:
            raise RuntimeError("boom")

        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://t",
        ) as client:
            response = await client.get("/boom")
        assert response.status_code == 500
        assert (
            registry.get_sample_value(
                "http_requests_total",
                {"method": "GET", "path": "/boom", "status": "500"},
            )
            == 1.0
        )
        assert (
            registry.get_sample_value(
                "http_requests_in_progress",
                {"method": "GET"},
            )
            == 0.0
        )

    def test_websocket_passes_through_unmeasured(self) -> None:
        registry = make_prometheus_registry()
        app = FastAPI()
        app.add_middleware(PrometheusMiddleware, registry=registry)

        @app.websocket("/ws")
        async def ws(websocket: WebSocket) -> None:
            await websocket.accept()
            await websocket.send_text("hi")
            await websocket.close()

        with TestClient(app) as client, client.websocket_connect("/ws") as socket:
            assert socket.receive_text() == "hi"
        assert (
            registry.get_sample_value(
                "http_requests_in_progress",
                {"method": "GET"},
            )
            is None
        )


def _streaming_app(
    shutdown: GracefulShutdownMiddleware,
    seen: list[int],
    *,
    use_wrap: bool,
) -> FastAPI:
    """Build an app whose streamed body records ``shutdown.in_flight``.

    Args:
        shutdown (GracefulShutdownMiddleware): The helper under test.
        seen (list[int]): Receives the in-flight count read mid-body.
        use_wrap (bool): Wire :meth:`wrap` when ``True``, the legacy
            ``dispatch`` otherwise.

    Returns:
        FastAPI: The wired app.
    """
    app = FastAPI()
    if use_wrap:
        app.add_middleware(shutdown.wrap)
    else:
        app.add_middleware(BaseHTTPMiddleware, dispatch=shutdown.dispatch)

    @app.get("/ping")
    async def ping() -> dict[str, str]:
        return {"ok": "yes"}

    @app.get("/s")
    async def s() -> StreamingResponse:
        async def body() -> AsyncIterator[bytes]:
            yield b"a"
            seen.append(shutdown.in_flight)
            yield b"b"

        return StreamingResponse(body())

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.send_text("hi")
        await websocket.close()

    return app


class TestGracefulWrap:
    def test_serves_then_refuses_with_503(self) -> None:
        shutdown = GracefulShutdownMiddleware(retry_after=7)
        with TestClient(_streaming_app(shutdown, [], use_wrap=True)) as client:
            assert client.get("/ping").status_code == 200
            assert shutdown.in_flight == 0
            shutdown.begin_drain()
            response = client.get("/ping")
        assert response.status_code == 503
        assert response.headers["retry-after"] == "7"
        assert response.headers["connection"] == "close"
        assert response.json() == {"detail": "Server is shutting down."}

    def test_exempt_prefix_still_served_while_draining(self) -> None:
        shutdown = GracefulShutdownMiddleware(exempt_prefixes=("/pi",))
        with TestClient(_streaming_app(shutdown, [], use_wrap=True)) as client:
            shutdown.begin_drain()
            assert client.get("/ping").status_code == 200

    def test_streamed_body_counts_as_in_flight(self) -> None:
        shutdown = GracefulShutdownMiddleware()
        seen: list[int] = []
        with TestClient(_streaming_app(shutdown, seen, use_wrap=True)) as client:
            assert client.get("/s").text == "ab"
        assert seen == [1]
        assert shutdown.in_flight == 0

    def test_dispatch_releases_the_count_before_the_body(self) -> None:
        shutdown = GracefulShutdownMiddleware()
        seen: list[int] = []
        with TestClient(_streaming_app(shutdown, seen, use_wrap=False)) as client:
            assert client.get("/s").text == "ab"
        assert seen == [0]

    def test_websocket_is_not_refused_while_draining(self) -> None:
        shutdown = GracefulShutdownMiddleware()
        with TestClient(_streaming_app(shutdown, [], use_wrap=True)) as client:
            shutdown.begin_drain()
            with client.websocket_connect("/ws") as socket:
                assert socket.receive_text() == "hi"
        assert shutdown.in_flight == 0

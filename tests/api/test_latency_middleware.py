"""Tests for :class:`tempest_fastapi_sdk.api.middlewares.LatencyMiddleware`."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import fakeredis
import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import JsonValue

from tempest_fastapi_sdk.api import LatencyMiddleware
from tempest_fastapi_sdk.api.middlewares import (
    DEFAULT_LATENCY_KEY,
    UNMATCHED_ROUTE_LABEL,
)
from tempest_fastapi_sdk.metrics import (
    SINK_LOGGER_NAME,
    LatencySummary,
    RecordingSink,
    RedisLatencyStore,
)


def _app(sink: object, **options: object) -> FastAPI:
    """Build an app with a few routes behind the middleware.

    Args:
        sink (object): The sink.
        **options (object): Forwarded to the middleware.

    Returns:
        FastAPI: The app.
    """
    app = FastAPI()

    @app.get("/items/{item_id}")
    async def item(item_id: int, request: Request) -> dict[str, int]:
        request.state.user_id = "u-42"
        return {"id": item_id}

    @app.get("/boom")
    async def boom() -> JSONResponse:
        return JSONResponse({"detail": "down"}, status_code=503)

    @app.get("/raise")
    async def raises() -> None:
        raise RuntimeError("bug")

    @app.get("/timeout")
    async def times_out() -> None:
        raise TimeoutError

    @app.get("/health")
    async def health() -> PlainTextResponse:
        return PlainTextResponse("ok")

    app.add_middleware(LatencyMiddleware, sink=sink, **options)  # type: ignore[arg-type]
    return app


async def _get(app: FastAPI, path: str) -> int:
    """Issue one GET and return the status.

    Args:
        app (FastAPI): The app.
        path (str): The path.

    Returns:
        int: The status (500 when the app raised).
    """
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        return (await client.get(path)).status_code


class TestRecords:
    """What one request records."""

    async def test_route_template_and_method(self) -> None:
        """The label is the template, the key the default."""
        sink = RecordingSink()
        assert await _get(_app(sink), "/items/7") == 200
        [record] = sink.records
        assert record.key == DEFAULT_LATENCY_KEY == "http.request"
        assert record.labels == {"method": "GET", "route": "/items/{item_id}"}
        assert record.outcome == "ok"
        assert record.duration_ms > 0
        assert record.exemplar["status"] == 200
        assert record.exemplar["path"] == "/items/7"
        at = datetime.fromisoformat(str(record.exemplar["at"]))
        assert abs(datetime.now(UTC) - at) < timedelta(minutes=1)

    async def test_unmatched_route(self) -> None:
        """A 404 shares one stable label instead of the raw URL."""
        sink = RecordingSink()
        assert await _get(_app(sink), "/nope/123") == 404
        assert sink.records[0].labels["route"] == UNMATCHED_ROUTE_LABEL
        assert sink.records[0].outcome == "ok"

    async def test_5xx_is_error(self) -> None:
        """A 5xx response is an error outcome."""
        sink = RecordingSink()
        assert await _get(_app(sink), "/boom") == 503
        assert sink.records[0].outcome == "error"
        assert sink.records[0].exemplar["status"] == 503

    async def test_exception_is_classified(self) -> None:
        """A propagating exception is error, a timeout is timeout."""
        sink = RecordingSink()
        app = _app(sink)
        assert await _get(app, "/raise") == 500
        assert await _get(app, "/timeout") == 500
        assert [r.outcome for r in sink.records] == ["error", "timeout"]
        assert sink.records[0].exemplar["status"] == 500

    async def test_attributes(self) -> None:
        """``attributes`` sees the request state the handler left."""
        sink = RecordingSink()

        def principal(request: Request) -> Mapping[str, JsonValue]:
            return {"principal_id": getattr(request.state, "user_id", None)}

        await _get(_app(sink, attributes=principal), "/items/1")
        assert sink.records[0].exemplar["principal_id"] == "u-42"

    async def test_attributes_failure_is_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A raising ``attributes`` keeps the record and logs."""
        sink = RecordingSink()

        def broken(request: Request) -> Mapping[str, JsonValue]:
            raise KeyError("x")

        with caplog.at_level(logging.WARNING, logger=SINK_LOGGER_NAME):
            assert await _get(_app(sink, attributes=broken), "/items/1") == 200
        assert len(sink.records) == 1
        assert "attributes callable raised" in caplog.text

    async def test_exempt(self) -> None:
        """Exempt paths and prefixes are not recorded."""
        sink = RecordingSink()
        app = _app(sink, exempt_paths=("/health",), exempt_prefixes=("/items",))
        await _get(app, "/health")
        await _get(app, "/items/1")
        await _get(app, "/boom")
        assert [r.labels["route"] for r in sink.records] == ["/boom"]

    async def test_custom_key(self) -> None:
        """``key`` replaces the default."""
        sink = RecordingSink()
        await _get(_app(sink, key="http.public"), "/items/1")
        assert sink.records[0].key == "http.public"

    async def test_broken_sink_never_reaches_response(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A sink that raises is logged; the response is untouched."""

        class _Broken:
            def record(self, *args: object, **kwargs: object) -> None:
                raise RuntimeError("store down")

            def set_gauge(self, *args: object, **kwargs: object) -> None:
                raise RuntimeError("store down")

        with caplog.at_level(logging.WARNING, logger=SINK_LOGGER_NAME):
            assert await _get(_app(_Broken()), "/items/1") == 200
        assert "_Broken" in caplog.text

    async def test_non_http_scope_passes_through(self) -> None:
        """Lifespan scopes are forwarded untouched."""
        sink = RecordingSink()
        seen: list[str] = []

        async def inner(scope: object, receive: object, send: object) -> None:
            seen.append(scope["type"])  # type: ignore[index]

        middleware = LatencyMiddleware(inner, sink=sink)
        await middleware({"type": "lifespan"}, None, None)  # type: ignore[arg-type,unused-ignore]
        assert seen == ["lifespan"]
        assert sink.records == []


async def test_with_redis_store_and_admin_route() -> None:
    """End to end: middleware into the store, an admin route reading it."""
    store = RedisLatencyStore(fakeredis.FakeAsyncRedis())
    app = _app(store)

    @app.get("/admin/latency")
    async def latency(route: str) -> LatencySummary:
        await store.flush()
        now = datetime.now(UTC)
        return await store.summarize(
            "http.request",
            start=now - timedelta(minutes=5),
            end=now + timedelta(minutes=1),
            labels={"route": route},
        )

    await asyncio.gather(*(_get(app, f"/items/{n}") for n in range(5)))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        body = (
            await client.get("/admin/latency", params={"route": "/items/{item_id}"})
        ).json()
    assert body["count"] == 5
    assert body["errors"] == 0
    assert body["max_exemplar"]["status"] == 200
    assert body["p99_ms"] <= body["max_ms"]

"""Tests for :mod:`tempest_fastapi_sdk.api.routing` and its readers (#1164).

FastAPI hands ``scope["route"]`` the route as declared, without the
prefixes of the routers that include it; every SDK reader of the route
template must report the full path instead.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI, Request
from starlette.types import Scope

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.alerts import route_of
from tempest_fastapi_sdk.api import (
    LatencyMiddleware,
    MemoryRateLimitStore,
    SlowRequestMiddleware,
    SlowRequestSample,
    make_rate_limit_dependency,
)
from tempest_fastapi_sdk.api.routing import (
    EFFECTIVE_ROUTE_CONTEXT_KEY,
    FASTAPI_SCOPE_KEY,
    effective_route,
    route_template,
)
from tempest_fastapi_sdk.metrics import RecordingSink


def _nested_app(seen: list[Scope]) -> FastAPI:
    """Build an app whose route sits under three levels of prefix.

    ``APIRouter(prefix="/inner")`` is included into ``/mid`` with
    ``prefix="/v1"``, and that into the app with ``prefix="/api"``.

    Args:
        seen (list[Scope]): Receives the scope of every request served.

    Returns:
        FastAPI: The app.
    """
    inner = APIRouter(prefix="/inner", tags=["inner"])

    @inner.get("/events/{event_id}")
    async def event(event_id: int, request: Request) -> dict[str, int]:
        seen.append(request.scope)
        return {"id": event_id}

    mid = APIRouter(prefix="/mid")
    mid.include_router(inner, prefix="/v1", tags=["included"])
    app = FastAPI()
    app.include_router(mid, prefix="/api")
    return app


async def _get(app: FastAPI, path: str) -> httpx.Response:
    """Issue one GET against the app.

    Args:
        app (FastAPI): The app.
        path (str): The path.

    Returns:
        httpx.Response: The response.
    """
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        return await client.get(path)


class TestRouteTemplate:
    """``route_template`` returns the prefixed template."""

    async def test_nested_include_keeps_every_prefix(self) -> None:
        seen: list[Scope] = []
        await _get(_nested_app(seen), "/api/mid/v1/inner/events/3")
        assert route_template(seen[0]) == "/api/mid/v1/inner/events/{event_id}"

    async def test_fastapi_still_publishes_the_effective_context(self) -> None:
        """Breaks when FastAPI renames the private key the helper reads.

        Without the key the helper falls back to ``scope["route"]``, whose
        path has no prefix: the labels would silently shrink again.
        """
        seen: list[Scope] = []
        await _get(_nested_app(seen), "/api/mid/v1/inner/events/3")
        fastapi_scope = seen[0][FASTAPI_SCOPE_KEY]
        assert EFFECTIVE_ROUTE_CONTEXT_KEY in fastapi_scope
        assert seen[0]["route"].path == "/inner/events/{event_id}"

    async def test_effective_route_carries_include_tags(self) -> None:
        seen: list[Scope] = []
        await _get(_nested_app(seen), "/api/mid/v1/inner/events/3")
        assert set(getattr(effective_route(seen[0]), "tags", [])) == {
            "inner",
            "included",
        }

    async def test_path_format_strips_convertors(self) -> None:
        seen: list[Scope] = []
        router = APIRouter()

        @router.get("/files/{name:path}")
        async def file(name: str, request: Request) -> dict[str, str]:
            seen.append(request.scope)
            return {"name": name}

        app = FastAPI()
        app.include_router(router, prefix="/api")
        await _get(app, "/api/files/a/b.txt")
        assert route_template(seen[0]) == "/api/files/{name:path}"
        assert route_template(seen[0], path_format=True) == "/api/files/{name}"

    def test_falls_back_to_scope_route(self) -> None:
        class _Route:
            path: str = "/plain/{i}"

        scope: Scope = {"type": "http", "route": _Route()}
        assert route_template(scope) == "/plain/{i}"

    def test_unmatched_is_none(self) -> None:
        assert route_template({"type": "http"}) is None
        assert effective_route({"type": "http"}) is None


def _versioned_app(**middleware: object) -> FastAPI:
    """Mount one router under ``/api/v1`` and ``/api/v2``.

    Args:
        **middleware (object): ``cls`` and the keyword arguments of the
            middleware under test.

    Returns:
        FastAPI: The app.
    """
    router = APIRouter()

    @router.get("/events/{i}")
    async def event(i: int) -> dict[str, int]:
        return {"i": i}

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.include_router(router, prefix="/api/v2")
    middleware_cls = middleware.pop("cls")
    app.add_middleware(middleware_cls, **middleware)  # type: ignore[arg-type]
    return app


class TestReaders:
    """Every SDK reader of the route template sees the prefix."""

    async def test_latency_labels_carry_the_include_prefix(self) -> None:
        sink = RecordingSink()
        app = _versioned_app(cls=LatencyMiddleware, sink=sink)
        await _get(app, "/api/v1/events/1")
        await _get(app, "/api/v2/events/1")
        routes = [dict(record.labels)["route"] for record in sink.records]
        assert routes == ["/api/v1/events/{i}", "/api/v2/events/{i}"]

    async def test_slow_request_sample_carries_the_include_prefix(self) -> None:
        samples: list[SlowRequestSample] = []
        app = _versioned_app(
            cls=SlowRequestMiddleware,
            threshold_ms=0.0,
            on_slow=samples.append,
        )
        await _get(app, "/api/v2/events/1")
        assert [sample.route for sample in samples] == ["/api/v2/events/{i}"]

    async def test_alert_route_of_carries_the_include_prefix(self) -> None:
        seen: list[Scope] = []
        app = _nested_app(seen)
        await _get(app, "/api/mid/v1/inner/events/3")
        request = Request(seen[0])
        assert route_of(request) == "/api/mid/v1/inner/events/{event_id}"

    async def test_rate_limit_counts_each_router_apart(self) -> None:
        limit = make_rate_limit_dependency(
            MemoryRateLimitStore(), max_requests=1, window_seconds=60
        )
        orders = APIRouter(dependencies=[Depends(limit)])
        users = APIRouter(dependencies=[Depends(limit)])

        @orders.get("/{i}")
        async def order(i: int) -> dict[str, int]:
            return {"i": i}

        @users.get("/{i}")
        async def user(i: int) -> dict[str, int]:
            return {"i": i}

        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(orders, prefix="/api/orders")
        app.include_router(users, prefix="/api/users")
        assert (await _get(app, "/api/orders/3")).status_code == 200
        assert (await _get(app, "/api/users/3")).status_code == 200
        assert (await _get(app, "/api/users/3")).status_code == 429


@pytest.mark.parametrize("prefix", ["/api", "/api/v9"])
async def test_include_router_prefix_only(prefix: str) -> None:
    """A prefix given only to ``include_router`` still reaches the label."""
    sink = RecordingSink()
    router = APIRouter()

    @router.get("/ping")
    async def ping() -> dict[str, str]:
        return {"ok": "yes"}

    app = FastAPI()
    app.include_router(router, prefix=prefix)
    app.add_middleware(LatencyMiddleware, sink=sink)
    await _get(app, f"{prefix}/ping")
    assert dict(sink.records[0].labels)["route"] == f"{prefix}/ping"

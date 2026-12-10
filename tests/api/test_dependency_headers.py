"""``DependencyHeadersMiddleware`` carries dependency headers to any response (#978).

FastAPI copies the headers a dependency writes to its injected ``Response``
only when the endpoint returns data. These tests pin that the SDK's
dependencies keep their headers when the endpoint returns a ``Response`` of
its own, once the middleware is installed.
"""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from httpx import ASGITransport, AsyncClient

from tempest_fastapi_sdk.api import (
    CSRF_COOKIE_NAME,
    DependencyHeadersMiddleware,
    MemoryRateLimitStore,
    carry_dependency_headers,
    make_csrf_token_dependency,
    make_rate_limit_dependency,
    make_token_dependency,
)


def _chunks() -> Iterator[bytes]:
    """Yield a two-chunk body.

    Yields:
        bytes: One chunk.
    """
    yield b"a"
    yield b"b"


def _app(*, middleware: bool = True) -> FastAPI:
    """Build an app whose routes sit behind the SDK's header-writing dependencies.

    Args:
        middleware (bool): Install ``DependencyHeadersMiddleware``.

    Returns:
        FastAPI: The app.
    """
    app = FastAPI()
    if middleware:
        app.add_middleware(DependencyHeadersMiddleware)
    gate = [Depends(make_token_dependency("s"))]

    @app.get("/data", dependencies=gate)
    def data() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/json", dependencies=gate)
    def json_route() -> JSONResponse:
        return JSONResponse({"ok": True})

    @app.get("/stream", dependencies=gate)
    def stream() -> StreamingResponse:
        return StreamingResponse(_chunks())

    @app.get("/own-cache-control", dependencies=gate)
    def own_cache_control() -> JSONResponse:
        return JSONResponse({"ok": True}, headers={"Cache-Control": "max-age=60"})

    @app.get("/csrf")
    def csrf(token: str = Depends(make_csrf_token_dependency())) -> JSONResponse:
        return JSONResponse({"csrf": token})

    limiter = make_rate_limit_dependency(
        store=MemoryRateLimitStore(), max_requests=5, window_seconds=60
    )

    @app.get("/limited", dependencies=[Depends(limiter)])
    def limited() -> JSONResponse:
        return JSONResponse({})

    return app


class TestTokenDependency:
    async def test_json_response_keeps_no_store(self) -> None:
        async with AsyncClient(
            transport=ASGITransport(app=_app()), base_url="http://t"
        ) as c:
            response = await c.get("/json", headers={"X-Token": "s"})
        assert response.headers.get_list("cache-control") == ["no-store"]

    async def test_streaming_response_keeps_no_store(self) -> None:
        async with AsyncClient(
            transport=ASGITransport(app=_app()), base_url="http://t"
        ) as c:
            response = await c.get("/stream", headers={"X-Token": "s"})
        assert response.headers.get_list("cache-control") == ["no-store"]
        assert response.content == b"ab"

    async def test_data_route_is_not_duplicated(self) -> None:
        async with AsyncClient(
            transport=ASGITransport(app=_app()), base_url="http://t"
        ) as c:
            response = await c.get("/data", headers={"X-Token": "s"})
        assert response.headers.get_list("cache-control") == ["no-store"]
        assert response.headers.get_list("content-length") == ["11"]

    async def test_refusal_carries_no_store(self) -> None:
        async with AsyncClient(
            transport=ASGITransport(app=_app()), base_url="http://t"
        ) as c:
            response = await c.get("/json", headers={"X-Token": "wrong"})
        assert response.status_code == 401
        assert response.headers.get_list("cache-control") == ["no-store"]

    async def test_route_cache_control_is_kept_alongside(self) -> None:
        async with AsyncClient(
            transport=ASGITransport(app=_app()), base_url="http://t"
        ) as c:
            response = await c.get("/own-cache-control", headers={"X-Token": "s"})
        assert response.headers.get_list("cache-control") == [
            "max-age=60",
            "no-store",
        ]

    async def test_without_the_middleware_fastapi_drops_it(self) -> None:
        async with AsyncClient(
            transport=ASGITransport(app=_app(middleware=False)), base_url="http://t"
        ) as c:
            data = await c.get("/data", headers={"X-Token": "s"})
            own = await c.get("/json", headers={"X-Token": "s"})
        assert data.headers.get("cache-control") == "no-store"
        assert own.headers.get("cache-control") is None


class TestOtherDependencies:
    async def test_csrf_cookie_reaches_an_own_response(self) -> None:
        async with AsyncClient(
            transport=ASGITransport(app=_app()), base_url="http://t"
        ) as c:
            response = await c.get("/csrf")
        assert response.cookies[CSRF_COOKIE_NAME] == response.json()["csrf"]

    async def test_rate_limit_headers_reach_an_own_response(self) -> None:
        async with AsyncClient(
            transport=ASGITransport(app=_app()), base_url="http://t"
        ) as c:
            response = await c.get("/limited")
        assert response.headers["ratelimit-limit"] == "5"
        assert response.headers["ratelimit-remaining"] == "4"


class TestCarry:
    async def test_consumer_dependency_can_carry_its_headers(self) -> None:
        def stamp(request: Request, response: Response) -> None:
            response.headers["X-Stamp"] = "1"
            carry_dependency_headers(request, response)

        app = FastAPI()
        app.add_middleware(DependencyHeadersMiddleware)

        @app.get("/", dependencies=[Depends(stamp)])
        def root() -> JSONResponse:
            return JSONResponse({})

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            response = await c.get("/")
        assert response.headers["x-stamp"] == "1"

    async def test_carry_without_the_middleware_is_a_no_op(self) -> None:
        def stamp(request: Request, response: Response) -> None:
            carry_dependency_headers(request, response)

        app = FastAPI()

        @app.get("/", dependencies=[Depends(stamp)])
        def root() -> dict[str, bool]:
            return {"ok": True}

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            response = await c.get("/")
        assert response.status_code == 200

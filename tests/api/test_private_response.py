"""``mark_private_response`` reaches every status of the marked route (#1223).

Headers written on an injected ``Response`` are copied by FastAPI to the
``2xx`` only: the ``404`` of the same route left without ``Cache-Control`` and
``Vary``, and a shared cache could store it for the next reader.
"""

from __future__ import annotations

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from httpx import ASGITransport, AsyncClient, Response

from tempest_fastapi_sdk import NotFoundException, register_exception_handlers
from tempest_fastapi_sdk.api import (
    MemoryResponseCacheStore,
    PrivateResponseMiddleware,
    ResponseCacheMiddleware,
    mark_private_response,
)


async def _reader(request: Request) -> None:
    """Mark the request, as the dependency that resolves the reader does.

    Args:
        request (Request): The request being served.
    """
    mark_private_response(request)


def _app(*, middleware_first: bool = True) -> FastAPI:
    """Build an app with a marked route that can fail, and an unmarked one.

    Args:
        middleware_first (bool): Install the middleware before the exception
            handlers instead of after.

    Returns:
        FastAPI: The app.
    """
    app = FastAPI()
    if middleware_first:
        app.add_middleware(PrivateResponseMiddleware)
    register_exception_handlers(app)
    if not middleware_first:
        app.add_middleware(PrivateResponseMiddleware)

    @app.get("/items/{outcome}", dependencies=[Depends(_reader)])
    async def item(outcome: str, page: int = 1) -> dict[str, bool]:
        if outcome == "missing":
            raise NotFoundException(message="gone")
        if outcome == "teapot":
            raise HTTPException(status_code=418)
        if outcome == "crash":
            raise RuntimeError("bug")
        return {"is_favorite": True}

    @app.get("/public")
    async def public() -> dict[str, str]:
        return {}

    return app


async def _get(app: FastAPI, path: str, headers: dict[str, str]) -> Response:
    """Issue one GET.

    Args:
        app (FastAPI): The app.
        path (str): Request path.
        headers (dict[str, str]): Request headers.

    Returns:
        Response: The answer, a ``500`` included.
    """
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        return await client.get(path, headers=headers)


BEARER: dict[str, str] = {"authorization": "Bearer x"}
COOKIE: dict[str, str] = {"cookie": "access_token=x"}


@pytest.mark.parametrize("middleware_first", [True, False])
@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/items/ok", 200),
        ("/items/missing", 404),
        ("/items/teapot", 418),
        ("/items/ok?page=x", 422),
        ("/items/crash", 500),
    ],
)
async def test_every_status_of_a_marked_route_carries_them(
    path: str, status: int, middleware_first: bool
) -> None:
    app = _app(middleware_first=middleware_first)
    response = await _get(app, path, BEARER)
    assert response.status_code == status
    assert response.headers["cache-control"] == "private"
    assert response.headers["vary"] == "Authorization"


@pytest.mark.parametrize("path", ["/public", "/nowhere"])
async def test_an_unmarked_response_is_left_alone(path: str) -> None:
    response = await _get(_app(), path, BEARER)
    assert "cache-control" not in response.headers
    assert "vary" not in response.headers


@pytest.mark.parametrize(
    ("headers", "vary"),
    [
        (COOKIE, "Authorization, Cookie"),
        ({**BEARER, **COOKIE}, "Authorization"),
        ({}, "Authorization"),
    ],
)
async def test_vary_names_the_cookie_when_the_token_came_in_one(
    headers: dict[str, str], vary: str
) -> None:
    for path in ("/items/ok", "/items/missing"):
        assert (await _get(_app(), path, headers)).headers["vary"] == vary


async def test_explicit_vary_replaces_the_default_and_marks_add_up() -> None:
    app = FastAPI()
    app.add_middleware(PrivateResponseMiddleware)

    @app.get("/x")
    async def x(request: Request) -> str:
        mark_private_response(request, vary=("Authorization", "Cookie"))
        mark_private_response(request, vary=("X-Tenant", "cookie"))
        return ""

    response = await _get(app, "/x", {})
    assert response.headers["vary"] == "Authorization, Cookie, X-Tenant"


@pytest.mark.parametrize(
    ("sent", "expected"),
    [
        ("public, max-age=60, s-maxage=600", "private, max-age=60"),
        ("max-age=60", "private, max-age=60"),
        ("no-store", "no-store"),
        ("private, max-age=5", "private, max-age=5"),
    ],
)
async def test_what_the_route_set_is_merged(sent: str, expected: str) -> None:
    app = FastAPI()
    app.add_middleware(PrivateResponseMiddleware)

    @app.get("/x", dependencies=[Depends(_reader)])
    async def x() -> JSONResponse:
        headers = {"Cache-Control": sent, "Vary": "Accept-Encoding, authorization"}
        return JSONResponse({}, headers=headers)

    response = await _get(app, "/x", BEARER)
    assert response.headers.get_list("cache-control") == [expected]
    assert response.headers.get_list("vary") == ["Accept-Encoding, authorization"]


async def test_vary_star_is_kept() -> None:
    app = FastAPI()
    app.add_middleware(PrivateResponseMiddleware)

    @app.get("/x", dependencies=[Depends(_reader)])
    async def x() -> JSONResponse:
        return JSONResponse({}, headers={"Vary": "*"})

    assert (await _get(app, "/x", BEARER)).headers["vary"] == "*"


async def test_a_mark_from_a_mounted_app_and_a_stream_reaches_it() -> None:
    inner = FastAPI()

    @inner.get("/x", dependencies=[Depends(_reader)])
    async def x() -> StreamingResponse:
        return StreamingResponse(iter([b"a", b"b"]))

    app = FastAPI()
    app.add_middleware(PrivateResponseMiddleware)
    app.mount("/inner", inner)
    response = await _get(app, "/inner/x", BEARER)
    assert response.text == "ab"
    assert response.headers["cache-control"] == "private"


async def test_inside_the_response_cache_it_keeps_the_body_out_of_the_store() -> None:
    """The cache sees ``private`` and neither stores nor hashes the body."""
    store = MemoryResponseCacheStore()
    app = _app()
    app.add_middleware(ResponseCacheMiddleware, store=store)
    for _ in range(2):
        response = await _get(app, "/items/ok", {})
        assert "x-cache" not in response.headers
        assert "etag" not in response.headers
    assert (await _get(app, "/public", {})).headers["x-cache"] == "MISS"


async def test_outside_the_response_cache_the_304_carries_them() -> None:
    app = FastAPI()
    app.add_middleware(ResponseCacheMiddleware)
    app.add_middleware(PrivateResponseMiddleware)

    @app.get("/x", dependencies=[Depends(_reader)])
    async def x() -> str:
        return "a"

    first = await _get(app, "/x", BEARER)
    headers = {**BEARER, "if-none-match": first.headers["etag"]}
    again = await _get(app, "/x", headers)
    assert again.status_code == 304
    assert again.headers["cache-control"].startswith("private")
    assert again.headers["vary"] == "Authorization"


async def test_without_the_middleware_the_mark_does_nothing() -> None:
    app = FastAPI()

    @app.get("/x", dependencies=[Depends(_reader)])
    async def x() -> str:
        return ""

    response = await _get(app, "/x", BEARER)
    assert response.status_code == 200
    assert "vary" not in response.headers

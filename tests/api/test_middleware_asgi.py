"""``ResponseCacheMiddleware`` and ``IdempotencyMiddleware`` are pure ASGI.

On ``BaseHTTPMiddleware`` every request paid for a task and a memory stream
even when the body was never read, and the idempotency middleware rebuilt
the live response from ``dict(raw_headers)`` — a handler that set two
cookies reached the client with one. These tests fail on that code.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI, Response
from httpx import ASGITransport, AsyncClient
from starlette.middleware.base import BaseHTTPMiddleware

from tempest_fastapi_sdk.api import (
    IDEMPOTENCY_HEADER,
    IdempotencyMiddleware,
    MemoryIdempotencyStore,
    MemoryResponseCacheStore,
    ResponseCacheMiddleware,
)


@pytest.mark.parametrize("middleware", [ResponseCacheMiddleware, IdempotencyMiddleware])
def test_is_not_a_base_http_middleware(middleware: type) -> None:
    """Neither middleware routes the request through ``call_next``."""
    assert not issubclass(middleware, BaseHTTPMiddleware)


async def test_idempotent_response_keeps_every_set_cookie() -> None:
    """Two ``Set-Cookie`` headers on the first response both reach the client.

    Each request uses a fresh client: a shared one would send the cookies
    back, and a ``Cookie`` header changes the caller identity.
    """
    app = FastAPI()
    app.add_middleware(IdempotencyMiddleware, store=MemoryIdempotencyStore())
    calls: list[int] = []

    @app.post("/login")
    async def login(response: Response) -> dict[str, bool]:
        calls.append(1)
        response.set_cookie("access", "a")
        response.set_cookie("refresh", "r")
        return {"ok": True}

    headers = {IDEMPOTENCY_HEADER: "k1", "Authorization": "Bearer alice"}
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://t") as c:
        first = await c.post("/login", headers=headers)
    async with AsyncClient(transport=transport, base_url="http://t") as c:
        replay = await c.post("/login", headers=headers)
    assert len(first.headers.get_list("set-cookie")) == 2
    assert replay.headers.get_list("set-cookie") == []
    assert replay.json() == {"ok": True}
    assert calls == [1]


@pytest.mark.parametrize(
    ("middleware", "kwargs", "method"),
    [
        (ResponseCacheMiddleware, {"store": MemoryResponseCacheStore()}, "GET"),
        (
            IdempotencyMiddleware,
            {"store": MemoryIdempotencyStore(), "allow_anonymous": True},
            "POST",
        ),
    ],
)
async def test_handler_exception_still_answers_500(
    middleware: Any, kwargs: dict[str, object], method: str
) -> None:
    """An exception in the handler propagates to the server error handler."""
    app = FastAPI()
    app.add_middleware(middleware, **kwargs)

    @app.api_route("/boom", methods=[method])
    async def boom() -> dict[str, bool]:
        raise RuntimeError("boom")

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://t") as c:
        response = await c.request(method, "/boom", headers={IDEMPOTENCY_HEADER: "k"})
    assert response.status_code == 500

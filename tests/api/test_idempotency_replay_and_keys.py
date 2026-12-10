"""Repeated headers, key scoping and lock lifetime of idempotency (#981)."""

from __future__ import annotations

import asyncio

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient

from tempest_fastapi_sdk.api import (
    IDEMPOTENCY_HEADER,
    IdempotencyMiddleware,
    MemoryIdempotencyStore,
)
from tempest_fastapi_sdk.api.middlewares.idempotency import _cache_key


def _login_app(calls: list[int]) -> FastAPI:
    """Build an app whose login sets two cookies and two ``Link`` headers.

    Args:
        calls (list[int]): Appended to on every handler run.

    Returns:
        FastAPI: The configured application.
    """
    app = FastAPI()
    app.add_middleware(
        IdempotencyMiddleware,
        store=MemoryIdempotencyStore(),
        ttl_seconds=60,
        principal_resolver=lambda request: "fixed",
    )

    @app.post("/login")
    async def login() -> Response:
        calls.append(1)
        response = JSONResponse({"ok": True})
        response.set_cookie("access", "a")
        response.set_cookie("refresh", "r")
        response.headers.append("link", "</a>; rel=a")
        response.headers.append("link", "</b>; rel=b")
        return response

    return app


class TestRepeatedHeaders:
    """A header sent twice by the handler is sent twice by the middleware."""

    async def test_first_response_keeps_every_set_cookie(self) -> None:
        """Both cookies reach the caller that ran the handler."""
        calls: list[int] = []
        async with AsyncClient(
            transport=ASGITransport(app=_login_app(calls)), base_url="http://t"
        ) as c:
            first = await c.post("/login", headers={IDEMPOTENCY_HEADER: "k1"})
        assert first.headers.get_list("set-cookie") == [
            "access=a; Path=/; SameSite=lax",
            "refresh=r; Path=/; SameSite=lax",
        ]

    async def test_replay_keeps_every_link_header(self) -> None:
        """The replay sends both ``Link`` headers, and no cookie."""
        calls: list[int] = []
        async with AsyncClient(
            transport=ASGITransport(app=_login_app(calls)), base_url="http://t"
        ) as c:
            first = await c.post("/login", headers={IDEMPOTENCY_HEADER: "k1"})
            replay = await c.post("/login", headers={IDEMPOTENCY_HEADER: "k1"})
        assert calls == [1]
        assert replay.headers.get_list("link") == ["</a>; rel=a", "</b>; rel=b"]
        assert replay.headers.get_list("set-cookie") == []
        assert replay.headers["content-type"] == "application/json"
        assert replay.content == first.content


class TestCacheKey:
    """The parts of the key cannot run into each other."""

    def test_colon_in_path_and_key_do_not_collide(self) -> None:
        """Path ``/a:b`` + key ``c`` and path ``/a`` + key ``b:c`` differ."""
        assert _cache_key("p", "POST", "/a:b", "c") != _cache_key(
            "p", "POST", "/a", "b:c"
        )

    def test_escape_character_cannot_forge_a_separator(self) -> None:
        """A literal ``%3A`` is not the escaped form of ``:``."""
        assert _cache_key("p", "POST", "/a%3Ab", "c") != _cache_key(
            "p", "POST", "/a:b", "c"
        )

    def test_plain_parts_keep_the_old_format(self) -> None:
        """Entries written before the escaping are still found."""
        assert _cache_key("ab12", "POST", "/orders", "6f1c") == "ab12:POST:/orders:6f1c"

    async def test_same_caller_is_not_refused_for_a_colon_collision(self) -> None:
        """The second request runs instead of meeting a ``422``."""
        app = FastAPI()
        app.add_middleware(
            IdempotencyMiddleware,
            store=MemoryIdempotencyStore(),
            ttl_seconds=60,
            principal_resolver=lambda request: "fixed",
        )

        @app.post("/{rest:path}")
        async def anything(rest: str) -> dict[str, str]:
            return {"rest": rest}

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            first = await c.post("/a:b", headers={IDEMPOTENCY_HEADER: "c"})
            second = await c.post("/a", headers={IDEMPOTENCY_HEADER: "b:c"})
        assert first.json() == {"rest": "a:b"}
        assert second.status_code == 200
        assert second.json() == {"rest": "a"}


class TestLockLifetime:
    """The lock outlives its holder while anyone waits for it."""

    async def test_lock_is_kept_while_a_request_waits(self) -> None:
        """A third request joins the waiter's lock instead of a fresh one."""
        middleware = IdempotencyMiddleware(
            FastAPI(),
            store=MemoryIdempotencyStore(),
            ttl_seconds=60,
            allow_anonymous=True,
        )
        first = await middleware._lock_for("k1")
        await first.acquire()
        second = await middleware._lock_for("k1")
        waiter = asyncio.create_task(second.acquire())
        await asyncio.sleep(0)
        first.release()
        await middleware._release_lock("k1")
        third = await middleware._lock_for("k1")
        await waiter
        assert third is first
        assert third.locked()
        second.release()
        await middleware._release_lock("k1")
        await middleware._release_lock("k1")
        assert middleware._locks == {}

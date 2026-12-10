"""``SessionMiddleware`` runs as plain ASGI (#948).

It used to inherit from ``BaseHTTPMiddleware``, which ran the route in a
child task and relayed every body chunk through an in-memory stream.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, cast

from starlette.requests import Request
from starlette.types import Message, Receive, Scope, Send

from tempest_fastapi_sdk.sessions import SessionAuth, SessionMiddleware
from tempest_fastapi_sdk.settings import SessionSettings


class _FakeAuth:
    """Resolve every cookie to a fixed marker."""

    def __init__(self) -> None:
        """Start with no lookups recorded."""
        self.cookies: list[str] = []

    async def resolve(self, cookie: str) -> str:
        """Record the lookup and return a marker.

        Args:
            cookie (str): The cookie value.

        Returns:
            str: ``"session-for-<cookie>"``.
        """
        self.cookies.append(cookie)
        return f"session-for-{cookie}"


def _middleware(app: Any, auth: _FakeAuth) -> SessionMiddleware:
    """Wrap ``app`` with a session middleware backed by ``auth``.

    Args:
        app (Any): The ASGI app.
        auth (_FakeAuth): The fake resolver.

    Returns:
        SessionMiddleware: The middleware.
    """
    return SessionMiddleware(
        app,
        session_auth=cast("SessionAuth", auth),
        settings=cast("SessionSettings", SimpleNamespace(SESSION_COOKIE_NAME="sid")),
    )


def _scope(scope_type: str = "http", cookie: bytes | None = None) -> Scope:
    """Build a minimal scope.

    Args:
        scope_type (str): ``"http"``, ``"websocket"`` or ``"lifespan"``.
        cookie (bytes | None): Raw ``Cookie`` header value.

    Returns:
        Scope: The scope.
    """
    headers = [(b"cookie", cookie)] if cookie is not None else []
    return {
        "type": scope_type,
        "method": "GET",
        "path": "/",
        "headers": headers,
        "query_string": b"",
    }


async def _receive() -> Message:
    """Return an empty request body.

    Returns:
        Message: The ``http.request`` message.
    """
    return {"type": "http.request", "body": b"", "more_body": False}


async def _send(message: Message) -> None:
    """Discard a message.

    Args:
        message (Message): The message.
    """


async def test_route_sees_the_session_in_the_callers_task() -> None:
    seen: list[tuple[asyncio.Task[Any] | None, object, object]] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope, receive)
        seen.append(
            (
                asyncio.current_task(),
                request.state.session,
                request.state.session_id_plaintext,
            )
        )
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    auth = _FakeAuth()
    await _middleware(app, auth)(_scope(cookie=b"sid=abc"), _receive, _send)
    assert seen == [(asyncio.current_task(), "session-for-abc", "abc")]


async def test_no_cookie_sets_none_without_lookup() -> None:
    seen: list[object] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(Request(scope).state.session)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    auth = _FakeAuth()
    await _middleware(app, auth)(_scope(), _receive, _send)
    assert seen == [None]
    assert auth.cookies == []


async def test_websocket_and_lifespan_skip_the_lookup() -> None:
    reached: list[str] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        reached.append(scope["type"])

    auth = _FakeAuth()
    middleware = _middleware(app, auth)
    for kind in ("websocket", "lifespan"):
        await middleware(_scope(kind, cookie=b"sid=abc"), _receive, _send)
    assert reached == ["websocket", "lifespan"]
    assert auth.cookies == []

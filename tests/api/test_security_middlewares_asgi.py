"""``RateLimitMiddleware`` and ``CSRFMiddleware`` run as plain ASGI (#948).

Both used to inherit from ``BaseHTTPMiddleware``, whose ``call_next`` runs
the downstream app in a child task and relays the body through an
in-memory stream. The tests pin the observable consequence of being plain
ASGI — the route runs in the caller's own task — plus the behaviors the
rewrite had to keep: the headers stamped on the response start, the
rejection envelopes, exception propagation and non-HTTP passthrough.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tempest_fastapi_sdk.api.middlewares.csrf import CSRFMiddleware
from tempest_fastapi_sdk.api.middlewares.rate_limit import RateLimitMiddleware


def _http_scope(
    method: str = "GET",
    path: str = "/x",
    headers: list[tuple[bytes, bytes]] | None = None,
) -> Scope:
    """Build a minimal HTTP scope.

    Args:
        method (str): Request method.
        path (str): Request path.
        headers (list[tuple[bytes, bytes]] | None): Raw request headers.

    Returns:
        Scope: The scope.
    """
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"t"), *(headers or [])],
        "client": ("127.0.0.1", 1234),
        "server": ("t", 80),
    }


async def _receive() -> Message:
    """Return an empty request body.

    Returns:
        Message: The ``http.request`` message.
    """
    return {"type": "http.request", "body": b"", "more_body": False}


async def _call(
    app: ASGIApp, scope: Scope, receive: Receive = _receive
) -> list[Message]:
    """Run ``app`` once and collect what it sends.

    Args:
        app (ASGIApp): The app under test.
        scope (Scope): The connection scope.
        receive (Receive): The ``receive`` callable.

    Returns:
        list[Message]: Every message sent.
    """
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, send)
    return sent


def _task_recording_app(
    seen: list[asyncio.Task[Any] | None],
    headers: list[tuple[bytes, bytes]] | None = None,
) -> ASGIApp:
    """Build an app that records the task it runs in.

    Args:
        seen (list[asyncio.Task[Any] | None]): Receives the current task.
        headers (list[tuple[bytes, bytes]] | None): Response headers.

    Returns:
        ASGIApp: The app.
    """

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(asyncio.current_task())
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/plain"), *(headers or [])],
            }
        )
        await send({"type": "http.response.body", "body": b"ok"})

    return app


def _headers(message: Message) -> dict[str, str]:
    """Decode the headers of a response start message.

    Args:
        message (Message): The ``http.response.start`` message.

    Returns:
        dict[str, str]: Lower-cased header names to values.
    """
    return {k.decode().lower(): v.decode() for k, v in message["headers"]}


MiddlewareFactory = Callable[[ASGIApp], ASGIApp]

_FACTORIES: dict[str, tuple[MiddlewareFactory, Scope]] = {
    "rate_limit": (
        lambda app: RateLimitMiddleware(app, max_requests=10),
        _http_scope(),
    ),
    "csrf": (
        lambda app: CSRFMiddleware(app),
        _http_scope(
            "POST",
            headers=[(b"cookie", b"csrf_token=abc"), (b"x-csrf-token", b"abc")],
        ),
    ),
}


@pytest.mark.parametrize("name", sorted(_FACTORIES))
async def test_route_runs_in_the_callers_task(name: str) -> None:
    factory, scope = _FACTORIES[name]
    seen: list[asyncio.Task[Any] | None] = []
    await _call(factory(_task_recording_app(seen)), scope)
    assert seen == [asyncio.current_task()]


@pytest.mark.parametrize("name", sorted(_FACTORIES))
@pytest.mark.parametrize("kind", ["lifespan", "websocket"])
async def test_non_http_scopes_pass_straight_through(name: str, kind: str) -> None:
    factory, _ = _FACTORIES[name]
    reached: list[Scope] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        reached.append(scope)

    scope: Scope = {"type": kind, "path": "/x", "headers": []}
    await factory(app)(scope, _receive, _noop_send)
    assert reached == [scope]


async def _noop_send(message: Message) -> None:
    """Discard a message.

    Args:
        message (Message): The message.
    """


@pytest.mark.parametrize("name", sorted(_FACTORIES))
async def test_downstream_exception_propagates(name: str) -> None:
    factory, scope = _FACTORIES[name]

    async def boom(scope: Scope, receive: Receive, send: Send) -> None:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        await _call(factory(boom), scope)


async def test_rate_limit_headers_replace_the_routes_own() -> None:
    seen: list[asyncio.Task[Any] | None] = []
    inner = _task_recording_app(seen, headers=[(b"ratelimit-limit", b"999")])
    sent = await _call(RateLimitMiddleware(inner, max_requests=5), _http_scope())
    start = sent[0]
    names = [k.decode().lower() for k, _ in start["headers"]]
    assert names.count("ratelimit-limit") == 1
    assert _headers(start)["ratelimit-limit"] == "5"
    assert _headers(start)["ratelimit-remaining"] == "4"
    assert sent[1]["body"] == b"ok"


async def test_rate_limit_without_headers_leaves_the_response_alone() -> None:
    seen: list[asyncio.Task[Any] | None] = []
    sent = await _call(
        RateLimitMiddleware(
            _task_recording_app(seen),
            max_requests=5,
            limit_headers=False,
        ),
        _http_scope(),
    )
    assert "ratelimit-limit" not in _headers(sent[0])


async def test_rate_limit_rejects_with_envelope_and_never_calls_the_app() -> None:
    seen: list[asyncio.Task[Any] | None] = []
    middleware = RateLimitMiddleware(_task_recording_app(seen), max_requests=1)
    await _call(middleware, _http_scope())
    sent = await _call(middleware, _http_scope())
    assert len(seen) == 1
    assert sent[0]["status"] == 429
    headers = _headers(sent[0])
    assert headers["retry-after"] == headers["ratelimit-reset"]
    assert headers["ratelimit-remaining"] == "0"
    assert b'"code":"TOO_MANY_REQUESTS"' in sent[1]["body"]


async def test_rate_limit_exempt_path_skips_counting() -> None:
    seen: list[asyncio.Task[Any] | None] = []
    middleware = RateLimitMiddleware(
        _task_recording_app(seen), max_requests=1, exempt_paths=("/health",)
    )
    for _ in range(3):
        sent = await _call(middleware, _http_scope(path="/health"))
        assert sent[0]["status"] == 200
        assert "ratelimit-limit" not in _headers(sent[0])


@pytest.mark.parametrize(
    ("headers", "detail"),
    [
        ([], b"CSRF token missing."),
        (
            [(b"cookie", b"csrf_token=abc"), (b"x-csrf-token", b"xyz")],
            b"CSRF token mismatch.",
        ),
    ],
)
async def test_csrf_rejection_envelope(
    headers: list[tuple[bytes, bytes]], detail: bytes
) -> None:
    seen: list[asyncio.Task[Any] | None] = []
    sent = await _call(
        CSRFMiddleware(_task_recording_app(seen)), _http_scope("POST", headers=headers)
    )
    assert seen == []
    assert sent[0]["status"] == 403
    assert detail in sent[1]["body"]
    assert b'"code":"CSRF_VALIDATION_FAILED"' in sent[1]["body"]


@pytest.mark.parametrize(("method", "path"), [("GET", "/x"), ("POST", "/webhooks/in")])
async def test_csrf_safe_method_and_excluded_path_pass(method: str, path: str) -> None:
    seen: list[asyncio.Task[Any] | None] = []
    middleware = CSRFMiddleware(
        _task_recording_app(seen), exclude_paths=("/webhooks/",)
    )
    sent = await _call(middleware, _http_scope(method, path))
    assert sent[0]["status"] == 200
    assert len(seen) == 1

"""Middleware that buffers a body must not buffer one that never ends.

The ``hangs_without_the_guard`` tests fail on the code that shipped through
0.285.0: with the ``is_unbounded_stream`` check removed, the response start
never reaches the client and ``asyncio.wait_for`` cancels the wait, which is
the production symptom (the proxy's read timeout, then ``504``) reproduced
in-process.

The counterpart tests matter as much: a guard that skips *everything* would
also make the hang tests pass, so each middleware is additionally asserted
to still do its job on a materialized body.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tempest_fastapi_sdk.api.middlewares._streaming import (
    capture_response,
    is_unbounded_stream,
    response_media_type,
)
from tempest_fastapi_sdk.api.middlewares.idempotency import (
    IdempotencyMiddleware,
    MemoryIdempotencyStore,
)
from tempest_fastapi_sdk.api.middlewares.response_cache import (
    MemoryResponseCacheStore,
    ResponseCacheMiddleware,
)


def _scope(
    path: str, method: str, headers: list[tuple[bytes, bytes]] | None = None
) -> Scope:
    """Build a bare HTTP scope for a middleware called directly.

    Args:
        path (str): The request path.
        method (str): The HTTP method.
        headers (list[tuple[bytes, bytes]] | None): Raw header pairs.

    Returns:
        Scope: The ASGI scope.
    """
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": headers or [],
        "scheme": "http",
        "server": ("test", 80),
        "client": ("1.2.3.4", 1234),
    }


async def _receive() -> Message:
    """Deliver an empty request body.

    Returns:
        Message: The single ``http.request`` message.
    """
    return {"type": "http.request", "body": b"", "more_body": False}


async def _sse_app(scope: Scope, receive: Receive, send: Send) -> None:
    """Answer with an SSE tick and then block, the way a live stream does.

    Args:
        scope (Scope): The ASGI scope.
        receive (Receive): The ASGI receive callable.
        send (Send): The ASGI send callable.
    """
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"text/event-stream; charset=utf-8")],
        }
    )
    await send(
        {"type": "http.response.body", "body": b"data: tick\n\n", "more_body": True}
    )
    await asyncio.Event().wait()


def _json_app(calls: list[int]) -> ASGIApp:
    """Return an app that answers a materialized JSON body and counts calls.

    Args:
        calls (list[int]): Appended to on every call.

    Returns:
        ASGIApp: The app.
    """

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        calls.append(1)
        await JSONResponse({"ok": True})(scope, receive, send)

    return app


async def _first_messages(
    middleware: Callable[[Scope, Receive, Send], Awaitable[None]],
    scope: Scope,
    count: int,
) -> list[Message]:
    """Run ``middleware`` until ``count`` messages reach the client.

    Args:
        middleware (Callable[[Scope, Receive, Send], Awaitable[None]]): The
            ASGI callable under test.
        scope (Scope): The request scope.
        count (int): How many sent messages to wait for.

    Returns:
        list[Message]: The messages the client received.

    Raises:
        TimeoutError: When fewer than ``count`` arrive within two seconds.
    """
    sent: list[Message] = []
    enough = asyncio.Event()

    async def send(message: Message) -> None:
        sent.append(message)
        if len(sent) >= count:
            enough.set()

    async def run() -> None:
        await middleware(scope, _receive, send)

    task: asyncio.Task[None] = asyncio.create_task(run())
    try:
        await asyncio.wait_for(enough.wait(), timeout=2.0)
    finally:
        task.cancel()
        with pytest.raises((asyncio.CancelledError, Exception)):
            await task
    return sent


async def _run(
    middleware: Callable[[Scope, Receive, Send], Awaitable[None]], scope: Scope
) -> list[Message]:
    """Run ``middleware`` to completion and return what the client received.

    Args:
        middleware (Callable[[Scope, Receive, Send], Awaitable[None]]): The
            ASGI callable under test.
        scope (Scope): The request scope.

    Returns:
        list[Message]: The sent messages.
    """
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    await asyncio.wait_for(middleware(scope, _receive, send), timeout=2.0)
    return sent


def _headers(message: Message) -> dict[bytes, bytes]:
    """Return a start message's headers as a dict.

    Args:
        message (Message): An ``http.response.start`` message.

    Returns:
        dict[bytes, bytes]: The headers, last value winning.
    """
    return dict(message["headers"])


class TestUnboundedStreamDetection:
    """The predicate reads the raw headers of the start message."""

    def test_sse_is_unbounded(self) -> None:
        """An SSE body is never safe to buffer."""
        headers = [(b"content-type", b"text/event-stream; charset=utf-8")]
        assert is_unbounded_stream(headers) is True
        assert response_media_type(headers) == "text/event-stream"

    def test_sse_with_a_length_is_still_unbounded(self) -> None:
        """The media type alone disqualifies, whatever the length says."""
        headers = [
            (b"content-type", b"text/event-stream"),
            (b"content-length", b"12"),
        ]
        assert is_unbounded_stream(headers) is True

    def test_materialized_json_is_bounded(self) -> None:
        """A body with a declared length is safe to buffer."""
        headers = list(JSONResponse({"ok": True}).raw_headers)
        assert is_unbounded_stream(headers) is False

    def test_missing_length_is_unbounded(self) -> None:
        """No ``Content-Length`` means nothing bounds the body."""
        assert is_unbounded_stream([(b"content-type", b"application/json")]) is True


class TestResponseCacheStreamPassthrough:
    """``ResponseCacheMiddleware`` hangs on SSE without the guard."""

    @pytest.mark.asyncio
    async def test_hangs_without_the_guard(self) -> None:
        """The SSE start and first frame reach the client, uncached."""
        middleware = ResponseCacheMiddleware(_sse_app, store=MemoryResponseCacheStore())
        sent = await _first_messages(middleware, _scope("/api/sse/stream", "GET"), 2)
        assert sent[0]["type"] == "http.response.start"
        assert b"etag" not in _headers(sent[0])
        assert b"x-cache" not in _headers(sent[0])
        assert sent[1]["body"] == b"data: tick\n\n"

    @pytest.mark.asyncio
    async def test_still_caches_a_materialized_body(self) -> None:
        """The guard must not disable caching for ordinary responses."""
        calls: list[int] = []
        middleware = ResponseCacheMiddleware(
            _json_app(calls), store=MemoryResponseCacheStore()
        )
        first = await _run(middleware, _scope("/api/items", "GET"))
        second = await _run(middleware, _scope("/api/items", "GET"))
        assert _headers(first[0])[b"x-cache"] == b"MISS"
        assert _headers(second[0])[b"x-cache"] == b"HIT"
        assert _headers(first[0])[b"etag"] == _headers(second[0])[b"etag"]
        assert calls == [1]


class TestIdempotencyStreamPassthrough:
    """``IdempotencyMiddleware`` hangs on a streamed POST without the guard."""

    @pytest.mark.asyncio
    async def test_hangs_without_the_guard(self) -> None:
        """A streamed POST with an idempotency key is passed straight through."""
        middleware = IdempotencyMiddleware(
            _sse_app, store=MemoryIdempotencyStore(), allow_anonymous=True
        )
        scope = _scope(
            "/api/genai/generate/stream", "POST", [(b"idempotency-key", b"abc-123")]
        )
        sent = await _first_messages(middleware, scope, 2)
        assert response_media_type(sent[0]["headers"]) == "text/event-stream"

    @pytest.mark.asyncio
    async def test_still_replays_a_materialized_body(self) -> None:
        """The guard must not disable replay for ordinary responses."""
        calls: list[int] = []
        middleware = IdempotencyMiddleware(
            _json_app(calls), store=MemoryIdempotencyStore(), allow_anonymous=True
        )
        headers = [(b"idempotency-key", b"key-1")]
        first = await _run(middleware, _scope("/api/orders", "POST", headers))
        replayed = await _run(middleware, _scope("/api/orders", "POST", headers))
        assert first[0]["status"] == replayed[0]["status"] == 200
        assert first[1]["body"] == replayed[1]["body"] == b'{"ok":true}'
        assert calls == [1]


class TestCaptureResponse:
    """The ``send`` wrapper both middlewares buffer through."""

    @pytest.mark.asyncio
    async def test_pathsend_releases_the_held_start(self) -> None:
        """A non-body message while holding sends the start, then itself."""

        async def app(scope: Scope, receive: Receive, send: Send) -> None:
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-length", b"3")],
                }
            )
            await send({"type": "http.response.pathsend", "path": "/x"})

        sent: list[Message] = []

        async def send(message: Message) -> None:
            sent.append(message)

        captured = await capture_response(
            app, _scope("/", "GET"), _receive, send, should_buffer=lambda s, h: True
        )
        assert captured is None
        assert [m["type"] for m in sent] == [
            "http.response.start",
            "http.response.pathsend",
        ]

    @pytest.mark.asyncio
    async def test_trailers_are_never_held(self) -> None:
        """A response announcing trailers passes straight through."""

        async def app(scope: Scope, receive: Receive, send: Send) -> None:
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-length", b"1")],
                    "trailers": True,
                }
            )
            await send({"type": "http.response.body", "body": b"x"})

        sent: list[Message] = []

        async def send(message: Message) -> None:
            sent.append(message)

        captured = await capture_response(
            app, _scope("/", "GET"), _receive, send, should_buffer=lambda s, h: True
        )
        assert captured is None
        assert len(sent) == 2

    @pytest.mark.asyncio
    async def test_unfinished_body_is_released_unfinished(self) -> None:
        """An app returning mid-body gets what it sent forwarded, still open."""

        async def app(scope: Scope, receive: Receive, send: Send) -> None:
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-length", b"4")],
                }
            )
            await send({"type": "http.response.body", "body": b"ab", "more_body": True})

        sent: list[Message] = []

        async def send(message: Message) -> None:
            sent.append(message)

        captured = await capture_response(
            app, _scope("/", "GET"), _receive, send, should_buffer=lambda s, h: True
        )
        assert captured is None
        assert sent[1] == {
            "type": "http.response.body",
            "body": b"ab",
            "more_body": True,
        }

    @pytest.mark.asyncio
    async def test_exception_while_holding_sends_nothing(self) -> None:
        """An error after a held start propagates with nothing sent."""

        async def app(scope: Scope, receive: Receive, send: Send) -> None:
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-length", b"4")],
                }
            )
            raise RuntimeError("boom")

        sent: list[Message] = []

        async def send(message: Message) -> None:
            sent.append(message)

        with pytest.raises(RuntimeError, match="boom"):
            await capture_response(
                app, _scope("/", "GET"), _receive, send, should_buffer=lambda s, h: True
            )
        assert sent == []


class TestNonHttpScopesPassThrough:
    """Lifespan and websocket scopes reach the app untouched."""

    @pytest.mark.parametrize("scope_type", ["lifespan", "websocket"])
    @pytest.mark.asyncio
    async def test_scope_reaches_the_app(self, scope_type: str) -> None:
        """Both middlewares hand a non-HTTP scope straight to the app."""
        seen: list[str] = []

        async def app(scope: Scope, receive: Receive, send: Send) -> None:
            seen.append(scope["type"])

        scope: Scope = {"type": scope_type, "path": "/ws", "headers": []}

        async def send(message: Message) -> None:
            raise AssertionError("nothing should be sent")

        await ResponseCacheMiddleware(app, store=MemoryResponseCacheStore())(
            scope, _receive, send
        )
        await IdempotencyMiddleware(
            app, store=MemoryIdempotencyStore(), allow_anonymous=True
        )(scope, _receive, send)
        assert seen == [scope_type, scope_type]

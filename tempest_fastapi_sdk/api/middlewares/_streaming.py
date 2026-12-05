"""Buffer a downstream response only when its body is known to end.

Middleware that reads a response body — to hash it, to store it, to replay
it later — has to hold every ``http.response.body`` message until the last
one. For a body the handler already built, that terminates immediately. For
a long-lived stream it does not terminate at all: the generator behind a
``text/event-stream`` yields until the *client* disconnects, so the
middleware never forwards anything and no header ever reaches the proxy.
From outside, the request hangs until the proxy's read timeout and answers
``504``.

Two middlewares in this package buffer a body, and both shipped hanging on
the SDK's own routes: :class:`ResponseCacheMiddleware` on the ``GET`` SSE
stream :func:`make_chat_router` mounts, and :class:`IdempotencyMiddleware`
on the ``POST`` ``text/event-stream`` :func:`make_genai_router` mounts.
This module is the one place that decides what is safe to buffer, and the
one ``send`` wrapper both use to buffer it.

**Read the header, not an attribute.** The decision is made on the
``http.response.start`` message, which carries the status and the raw
headers and nothing else: there is no ``Response`` object, and so no
``media_type`` attribute, to be fooled by. That was the trap of the
``BaseHTTPMiddleware`` version of this check — the response it handed over
was rebuilt from ASGI messages and reported ``media_type=None`` for every
body, SSE included.

Both middlewares are pure ASGI. ``BaseHTTPMiddleware`` runs the downstream
app in a separate task and rebuilds the response through a memory stream,
which costs tens of microseconds per request whether or not the body is
ever read; wrapping ``send`` costs one function call per message.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from starlette.types import ASGIApp, Message, Receive, Scope, Send

RawHeaders = list[tuple[bytes, bytes]]
"""Header pairs as an ASGI ``http.response.start`` message carries them."""

UNBUFFERED_MEDIA_TYPES: frozenset[str] = frozenset(
    {
        "text/event-stream",
        "multipart/x-mixed-replace",
    }
)
"""Media types whose bodies are produced until the client goes away.

``text/event-stream`` is SSE. ``multipart/x-mixed-replace`` is the
long-poll image/motion-JPEG push that predates it; both are written as
"emit forever", not "emit a document".
"""


def header_value(headers: Sequence[tuple[bytes, bytes]], name: bytes) -> str | None:
    """Return the first value of header ``name``, decoded as latin-1.

    Args:
        headers (Sequence[tuple[bytes, bytes]]): Raw header pairs, as an
            ASGI message carries them.
        name (bytes): The lowercase header name to look up.

    Returns:
        str | None: The value, or ``None`` when the header is absent.
    """
    for key, value in headers:
        if key.lower() == name:
            return value.decode("latin-1")
    return None


def response_media_type(headers: Sequence[tuple[bytes, bytes]]) -> str:
    """Return the media type a response declares in its ``Content-Type``.

    Args:
        headers (Sequence[tuple[bytes, bytes]]): The raw headers of the
            ``http.response.start`` message.

    Returns:
        str: The lowercased media type with any ``; charset=...`` parameter
        stripped, or ``""`` when the response carries no ``Content-Type``.
    """
    content_type = header_value(headers, b"content-type") or ""
    return content_type.split(";", 1)[0].strip().lower()


def is_unbounded_stream(headers: Sequence[tuple[bytes, bytes]]) -> bool:
    """Return whether buffering a response could block until the client leaves.

    Two signals, either of which is disqualifying:

    * The media type is one that is written to stream indefinitely
      (:data:`UNBUFFERED_MEDIA_TYPES`).
    * There is no ``Content-Length``. A handler that knows its body's size
      declares it; one that does not is generating the body as it goes, and
      nothing bounds how long that takes or how large it gets.

    The second signal is deliberately broad, and it costs a finite streamed
    response its ``ETag`` and its cache entry. That trade is not close: a
    body nobody buffers is one nobody wanted buffered, and the failure it
    prevents — a route that answers nothing until the proxy times out — is
    far worse than the cache hit it forgoes.

    Args:
        headers (Sequence[tuple[bytes, bytes]]): The raw headers of the
            ``http.response.start`` message.

    Returns:
        bool: ``True`` when the body must be passed through untouched.
    """
    if response_media_type(headers) in UNBUFFERED_MEDIA_TYPES:
        return True
    return header_value(headers, b"content-length") is None


@dataclass(slots=True)
class BufferedResponse:
    """A complete downstream response held back from the client.

    Attributes:
        status (int): The status of the ``http.response.start`` message.
        headers (RawHeaders): Its raw headers, duplicates and order intact.
        body (bytes): Every ``http.response.body`` chunk, concatenated.
    """

    status: int
    headers: RawHeaders
    body: bytes


async def send_buffered(
    send: Send, status: int, headers: RawHeaders, body: bytes
) -> None:
    """Send a complete response as one start message and one body message.

    Args:
        send (Send): The ASGI ``send`` callable.
        status (int): The HTTP status.
        headers (RawHeaders): The raw headers, already carrying whatever
            ``Content-Length`` the body needs.
        body (bytes): The whole body.
    """
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body, "more_body": False})


async def capture_response(
    app: ASGIApp,
    scope: Scope,
    receive: Receive,
    send: Send,
    *,
    should_buffer: Callable[[int, RawHeaders], bool],
) -> BufferedResponse | None:
    """Run ``app`` and hold its response back when ``should_buffer`` says so.

    ``should_buffer`` sees the status and raw headers of the
    ``http.response.start`` message. When it returns ``False`` that message
    and everything after it go straight to ``send`` — a stream is never
    held, and the caller gets ``None``. When it returns ``True`` nothing is
    sent: the messages are collected and the complete response is returned
    for the caller to inspect and send itself.

    A response announcing trailers is never held. A message other than a
    body chunk arriving while a response is held (``http.response.pathsend``
    from a ``FileResponse``) releases what was held and passes the rest
    through, as does an app that returns before its last body chunk. An
    exception from ``app`` propagates unchanged; when it is raised while a
    response is held, nothing has reached the client yet, so the server's
    error handling can still answer ``500``.

    Args:
        app (ASGIApp): The downstream application.
        scope (Scope): The ASGI connection scope.
        receive (Receive): The ASGI ``receive`` callable for ``app``.
        send (Send): The client-facing ASGI ``send`` callable.
        should_buffer (Callable[[int, RawHeaders], bool]): Decides, from the
            status and headers, whether the body is to be held.

    Returns:
        BufferedResponse | None: The held response, or ``None`` when the
        response was passed through (or never started).
    """
    start: Message | None = None
    chunks: list[bytes] = []
    buffering = False
    passthrough = False
    complete = False

    async def release() -> None:
        """Send what is held and switch to passing every message through."""
        nonlocal buffering, passthrough
        buffering = False
        passthrough = True
        if start is not None:
            await send(start)
        if chunks:
            await send(
                {
                    "type": "http.response.body",
                    "body": b"".join(chunks),
                    "more_body": True,
                }
            )

    async def wrapped_send(message: Message) -> None:
        """Hold or forward one message from ``app``.

        Args:
            message (Message): The ASGI message ``app`` sent.
        """
        nonlocal start, buffering, passthrough, complete
        if passthrough:
            await send(message)
            return
        message_type = message["type"]
        if buffering:
            if message_type == "http.response.body":
                chunk = message.get("body", b"")
                if chunk:
                    chunks.append(chunk)
                if not message.get("more_body", False):
                    buffering = False
                    complete = True
                return
            await release()
            await send(message)
            return
        if message_type == "http.response.start" and not message.get("trailers", False):
            headers: RawHeaders = list(message.get("headers", []))
            if should_buffer(message["status"], headers):
                start = message
                buffering = True
                return
        passthrough = True
        await send(message)

    await app(scope, receive, wrapped_send)
    if complete and start is not None:
        return BufferedResponse(
            status=start["status"],
            headers=list(start.get("headers", [])),
            body=b"".join(chunks),
        )
    if buffering:
        await release()
    return None


__all__: list[str] = [
    "UNBUFFERED_MEDIA_TYPES",
    "BufferedResponse",
    "RawHeaders",
    "capture_response",
    "header_value",
    "is_unbounded_stream",
    "response_media_type",
    "send_buffered",
]

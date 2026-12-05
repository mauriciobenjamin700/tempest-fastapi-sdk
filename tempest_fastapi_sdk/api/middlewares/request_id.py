"""Correlation-ID middleware bridging HTTP headers and log context."""

from __future__ import annotations

import re
import uuid

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tempest_fastapi_sdk.core.context import clear_request_id, set_request_id

_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._\-:+/=]{1,128}$")
"""Whitelist for inbound request IDs.

Restricts the header value to printable ASCII without whitespace or
control characters so it cannot be used to forge log lines (CRLF
injection inside :class:`JSONFormatter`) or response headers when
echoed back. Generous enough to cover UUIDs, ULIDs, base64 trace
IDs, and most OpenTelemetry trace identifiers.
"""


class RequestIDMiddleware:
    """Bind an ``X-Request-ID`` header to the request-scoped context.

    Reads the inbound header (or generates a fresh UUID v4 when
    absent), stores it via :func:`set_request_id` so log records
    written during the request carry the ``request_id`` field, and
    echoes the same value back on the response so callers can trace
    end-to-end across services.

    Pure ASGI: the id stays bound in the same task for the whole
    downstream call, streamed body included, and is stamped onto the
    ``http.response.start`` message as it passes through ``send`` — so a
    500 that :class:`~tempest_fastapi_sdk.ErrorEnvelopeMiddleware` sends
    carries it too, and an outer middleware's ``send`` wrapper sees the
    context variable while the response goes out. Lifespan and websocket
    scopes pass through untouched. Until 0.385.0 this was a
    ``BaseHTTPMiddleware`` subclass, which ran the downstream app in a
    child task and cost about four times the per-request time of a bare
    FastAPI app.

    Args:
        app (ASGIApp): The wrapped ASGI application.
        header_name (str): The header to read/write. Defaults to
            ``"X-Request-ID"``.

    Attributes:
        app (ASGIApp): The wrapped ASGI application.
        header_name (str): The header read from the request and written
            on the response.
    """

    def __init__(
        self,
        app: ASGIApp,
        header_name: str = "X-Request-ID",
    ) -> None:
        """Initialize.

        Args:
            app (ASGIApp): The wrapped ASGI application.
            header_name (str): The header to read/write.
        """
        self.app: ASGIApp = app
        self.header_name: str = header_name
        self._header_key: bytes = header_name.lower().encode("latin-1")

    def _resolve(self, scope: Scope) -> str:
        """Pick the inbound id when it is safe, or mint a UUID v4.

        Args:
            scope (Scope): The HTTP scope of the request.

        Returns:
            str: The id bound to this request.
        """
        for key, raw in scope.get("headers") or ():
            if key == self._header_key:
                inbound: str = raw.decode("latin-1")
                if _VALID_REQUEST_ID.fullmatch(inbound):
                    return inbound
                break
        return str(uuid.uuid4())

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Run the wrapped app with a bound request ID.

        Args:
            scope (Scope): The ASGI scope.
            receive (Receive): The upstream receive callable.
            send (Send): The upstream send callable.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        rid = self._resolve(scope)
        header_name = self.header_name

        async def _send(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                MutableHeaders(scope=message)[header_name] = rid
            await send(message)

        token = set_request_id(rid)
        try:
            await self.app(scope, receive, _send)
        finally:
            clear_request_id(token)


__all__: list[str] = [
    "RequestIDMiddleware",
]

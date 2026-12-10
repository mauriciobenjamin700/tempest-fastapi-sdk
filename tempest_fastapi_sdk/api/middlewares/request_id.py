"""Correlation-ID middleware bridging HTTP headers and log context."""

from __future__ import annotations

import re
import uuid
from typing import Final

from starlette.applications import Starlette
from starlette.datastructures import MutableHeaders
from starlette.responses import PlainTextResponse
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

_REQUEST_ID_SCOPE_KEY: Final[str] = "tempest.request_id"
"""Scope key :class:`RequestIDMiddleware` stores the bound id under.

The context variable is cleared as the middleware unwinds, and a request
that fails before sending anything has no response header to read, so a
middleware registered outside it (``AccessLogMiddleware``) reads the id
from here instead (#964). Starlette and the SDK middlewares hand the same
scope dict downstream, so the key set inside is visible outside.
"""


def _answers_plain_500(scope: Scope) -> bool:
    """Tell whether Starlette would answer an escaped exception as plain text.

    ``ServerErrorMiddleware`` sits outside every user middleware and, when
    the application has neither ``debug`` nor a handler for ``500`` /
    :class:`Exception`, answers with ``PlainTextResponse("Internal Server
    Error", status_code=500)``. Only in that case can
    :class:`RequestIDMiddleware` send the same response itself, with the id
    header on it, without changing what the client gets: a debug traceback
    page or an application handler's response cannot be reproduced from
    here without running that handler twice.

    Args:
        scope (Scope): The HTTP scope of the failed request.

    Returns:
        bool: ``True`` when ``scope["app"]`` is a Starlette application in
        that default configuration.
    """
    app = scope.get("app")
    if not isinstance(app, Starlette) or app.debug:
        return False
    handlers = app.exception_handlers
    return 500 not in handlers and Exception not in handlers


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
    500 that :class:`~tempest_fastapi_sdk.api.ErrorEnvelopeMiddleware` sends
    carries it too, and an outer middleware's ``send`` wrapper sees the
    context variable while the response goes out. Lifespan and websocket
    scopes pass through untouched.

    The id is also stored in ``scope["tempest.request_id"]``,
    for a middleware registered outside this one. When an exception escapes
    before any response started — no
    :func:`~tempest_fastapi_sdk.register_exception_handlers` below to
    envelope it — and the application is in Starlette's default
    configuration (no ``debug``, no handler for ``500`` / ``Exception``),
    this middleware sends the same ``Internal Server Error`` plain-text 500
    that ``ServerErrorMiddleware`` would, with the id header on it, and
    re-raises; ``ServerErrorMiddleware`` then sees the response started and
    only re-raises too (#964). With ``debug`` or an application handler for
    ``500`` the response comes from ``ServerErrorMiddleware``, outside every
    user middleware, and carries no id header — use
    :func:`~tempest_fastapi_sdk.register_exception_handlers`, whose
    envelope is sent from inside the stack. Until 0.385.0 this was a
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

        started: bool = False

        async def _send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                message.setdefault("headers", [])
                MutableHeaders(scope=message)[header_name] = rid
            await send(message)

        scope[_REQUEST_ID_SCOPE_KEY] = rid
        token = set_request_id(rid)
        try:
            await self.app(scope, receive, _send)
        except Exception:
            if not started and _answers_plain_500(scope):
                response = PlainTextResponse("Internal Server Error", status_code=500)
                await response(scope, receive, _send)
            raise
        finally:
            clear_request_id(token)


__all__: list[str] = [
    "RequestIDMiddleware",
]

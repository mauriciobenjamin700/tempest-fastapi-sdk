"""``AccessLogMiddleware`` — one structured log line per HTTP request.

The SDK binds a correlation id (``RequestIDMiddleware``) and formats
records as JSON (:class:`~tempest_fastapi_sdk.core.logging.JSONFormatter`),
but nothing emitted the *one line per request* that makes
:func:`~tempest_fastapi_sdk.api.routers.logs.make_logs_router` worth
querying. Every service wrote that middleware itself, and each one got a
different subset of three non-obvious details right.

This module is those three details, solved once:

1. **It is pure ASGI, not a ``BaseHTTPMiddleware``.** That base class runs
   the downstream app in a separate task and surfaces its exceptions at the
   ``call_next`` boundary, so a middleware built on it either swallows the
   error or re-raises it from the wrong place. Reading the status off the
   ``http.response.start`` message with a ``send`` wrapper keeps the
   exception path untouched — it propagates exactly as it would without the
   middleware.
2. **An unhandled exception has no status.** The request that most needs a
   log line is the one whose handler blew up before sending anything. The
   line is written on the way out of the failure too, with the status that
   was actually sent or ``500`` when none was.
3. **The path may carry a secret.** A deprecated endpoint that takes a
   bearer-equivalent token as a path parameter still reaches this middleware
   with the token in the URL, and refusing the request downstream does not
   un-log it. The SDK's own capability URLs (``/auth/password-reset/{token}``
   and its siblings, the ``signature`` of a signed URL, the ``code`` and
   ``state`` of the OAuth callback) are hidden by default with
   :func:`~tempest_fastapi_sdk.core.url_redaction.redact_request_url`;
   ``redact`` is the seam that rewrites anything else in path and query
   before the record is built.
4. **The correlation id has two homes, and which one is populated depends on
   where this middleware sits.** ``RequestIDMiddleware`` binds a context
   variable and clears it as it unwinds, so a middleware registered *outside*
   it sees nothing there — but the same id is on the outgoing
   ``http.response.start`` headers, which the ``send`` wrapper above already
   reads. Taking whichever of the two is populated is what makes registration
   order stop mattering. v0.275.0 shipped only the context variable and
   documented the ordering constraint as a warning; a warning about a
   mechanical step with one right answer is code that was not written.
   An exception that escapes before any response started has neither when
   this middleware sits outside: Starlette's ``ServerErrorMiddleware``
   answers it from outside the whole stack. ``RequestIDMiddleware`` also
   keeps the id in ``scope["tempest.request_id"]``, read here as the third
   source (#964).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tempest_fastapi_sdk.api.middlewares._exempt import PathExemption
from tempest_fastapi_sdk.api.middlewares.request_id import _REQUEST_ID_SCOPE_KEY
from tempest_fastapi_sdk.core.context import get_request_id
from tempest_fastapi_sdk.core.timing import (
    clear_layer_timings,
    get_layer_timings,
    start_layer_timings,
)
from tempest_fastapi_sdk.core.url_redaction import redact_request_url
from tempest_fastapi_sdk.db.query_counter import current_query_stats, track_queries
from tempest_fastapi_sdk.utils.client_ip import get_client_ip_from_scope

_SERVER_ERROR: int = 500


class AccessLogMiddleware:
    """Emit one log record per HTTP request, with structured fields.

    The record's message is human-readable (``GET /api/users 200 12.4ms``)
    so a plain formatter stays useful, while method, path, query, status,
    duration and client IP also go through ``extra=`` — which is what makes
    them real keys under :class:`JSONFormatter` and therefore filterable in
    :func:`make_logs_router` rather than trapped inside an interpolated
    string.

    Level is ``level`` for anything the app answered below ``500``, and
    ``ERROR`` for a server error — whether the app rendered it itself or an
    exception propagated out. Finding failed requests by level is the point
    of writing them at all.

    The ``request_id`` field is resolved from two sources, because neither
    alone survives every registration order. Measured on 2026-08-30, and
    again on 2026-12-05 once ``RequestIDMiddleware`` became pure ASGI:

    ```text
    AccessLogMiddleware inside RequestIDMiddleware   context variable: set
                                                     response header:  not yet written
    AccessLogMiddleware outside RequestIDMiddleware  context variable: cleared
                                                     response header:  present
    ```

    ``RequestIDMiddleware`` stamps the header in its own ``send`` wrapper,
    which an inner middleware's ``send`` reaches only after reading the
    message, so the inner one never sees it. It also clears the context
    variable as it unwinds, so an outer one, which writes the line after the
    downstream call returned, finds nothing there. Reading both covers both,
    and the line carries the id either way.

    Attributes:
        app (ASGIApp): The wrapped ASGI application.
        logger (logging.Logger): Where the lines are written.
        level (int): Level used for non-error responses.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        logger_name: str = "tempest.access",
        level: int = logging.INFO,
        exempt_paths: tuple[str, ...] = (),
        exempt_prefixes: tuple[str, ...] = (),
        redact: Callable[[str], str] | None = None,
        trusted_ip_header: str | None = None,
        request_id_header: str = "X-Request-ID",
        redact_capability_urls: bool = True,
        include_layer_timings: bool = False,
        include_query_count: bool = False,
    ) -> None:
        """Initialize.

        Args:
            app (ASGIApp): The wrapped ASGI application.
            logger_name (str): Logger the records are written to. A
                dedicated name lets a service route access lines to their
                own handler, or silence them, without touching the rest of
                its logging.
            level (int): Level for responses below ``500``. Server errors
                are always logged at ``logging.ERROR``.
            exempt_paths (tuple[str, ...]): Exact paths that produce no
                line at all.
            exempt_prefixes (tuple[str, ...]): Path **prefixes** that bypass
                the middleware. ``("/api/sse",)`` covers ``/api/sse/stream``.
                Matching is textual, so it also covers
                ``/api/sse-legacy``. The case this exists for is a
                streaming endpoint: an SSE connection held open for an hour
                would otherwise be logged once, on close, as a request that
                took an hour, and those live under a prefix.

                Until 0.286.0 ``exempt_paths`` matched by prefix here and by
                equality in the other four middlewares. It is equality
                everywhere now; a prefix exemption moves to
                ``exempt_prefixes``.
            redact (Callable[[str], str] | None): Applied to the path and
                to the query string, separately, before either reaches the
                record, after the capability redaction below. ``None`` adds
                nothing to it. Use it whenever a secret of your own can
                appear in a URL — the middleware sees the request before any
                handler can refuse it.
            trusted_ip_header (str | None): Single edge-set header naming
                the client IP (e.g. ``"x-real-ip"``), passed through to
                :func:`get_client_ip_from_scope`. ``None`` uses the
                transport peer. Never point this at a bare
                ``X-Forwarded-For``: that header is appended to whatever
                the client sent, so its leftmost entry is
                attacker-controlled and the log would attribute requests to
                an address the caller chose.
            request_id_header (str): Response header the correlation id is
                read from when the context variable is empty. Must match
                :class:`RequestIDMiddleware`'s ``header_name``; the default
                is the same on both sides.
            redact_capability_urls (bool): Hide the credentials the SDK
                itself puts in URLs — the token segment of
                ``/activate/{token}``, ``/password-reset/{token}``,
                ``/email-change/{token}`` and ``/email-verify/{token}``,
                every ``signature=`` / ``*token=`` query value and the
                OAuth callback's ``code=`` / ``state=`` values — with
                :func:`~tempest_fastapi_sdk.core.url_redaction.redact_request_url`.
                Default ``True``: a reset token in the access log is a
                takeover for anyone who can read the log. Set ``False``
                only when nothing that reads the log may not also redeem
                those links.
            include_layer_timings (bool): When ``True``, bind a
                per-request layer timing accumulator around the downstream
                app and attach ``layers: {"<layer>_ms": <ms>, ...}`` to the
                access log record whenever at least one
                :func:`~tempest_fastapi_sdk.core.timing.timed` or
                :func:`~tempest_fastapi_sdk.core.timing.instrument_layer`
                call ran during the request. Omitted when no timings were
                recorded so uninstrumented endpoints keep the exact same
                access log payload. Default ``False``: opt in to get the
                summary; ``timed`` and ``instrument_layer`` still log their
                own lines either way.
            include_query_count (bool): When ``True``, bind a per-request
                query scope
                (:func:`~tempest_fastapi_sdk.db.query_counter.track_queries`)
                around the downstream app and attach ``query_count`` (int)
                and ``query_ms`` (float, rounded to 3 decimals) to every
                access log record, ``0`` and ``0.0`` included. The numbers
                come from a :class:`~tempest_fastapi_sdk.db.query_counter.QueryCounter`
                attached to the engine; without one they stay at zero.
                Default ``False``: the record keeps the exact fields it had
                before the option existed.
        """
        self.app: ASGIApp = app
        self.logger: logging.Logger = logging.getLogger(logger_name)
        self.level: int = level
        self._exempt: PathExemption = PathExemption(
            paths=exempt_paths, prefixes=exempt_prefixes
        )
        self._redact: Callable[[str], str] | None = redact
        self._redact_capability_urls: bool = redact_capability_urls
        self._trusted_ip_header: str | None = trusted_ip_header
        self._request_id_header: bytes = request_id_header.lower().encode("latin-1")
        self._include_layer_timings: bool = include_layer_timings
        self._include_query_count: bool = include_query_count

    def _clean(self, value: str) -> str:
        """Run ``value`` through the capability redaction and ``redact``.

        Args:
            value (str): The raw path or query string.

        Returns:
            str: The value with the SDK's capability credentials hidden
            (unless ``redact_capability_urls=False``) and then passed
            through ``redact`` when one was configured.
        """
        if self._redact_capability_urls:
            value = redact_request_url(value)
        return self._redact(value) if self._redact is not None else value

    def _emit(
        self,
        scope: Scope,
        *,
        status: int,
        elapsed_ms: float,
        error: str | None,
        request_id: str | None,
        layers: dict[str, float] | None = None,
        queries: tuple[int, float] | None = None,
    ) -> None:
        """Write the access line for one finished request.

        Args:
            scope (Scope): The ASGI scope of the request.
            status (int): The status actually sent, or ``500`` when the
                request failed before sending one.
            elapsed_ms (float): Wall-clock duration in milliseconds.
            error (str | None): Class name of the exception that
                propagated, or ``None`` when the request completed.
            request_id (str | None): Correlation id read off the outgoing
                response headers, used when the context variable is empty.
            layers (dict[str, float] | None): Per-layer accumulated timing
                summary (``{"<layer>_ms": <rounded_ms>, ...}``), or ``None``
                when no layer timings were recorded.
            queries (tuple[int, float] | None): ``(query_count, query_ms)``
                of the request, or ``None`` when ``include_query_count`` is
                off.
        """
        method: str = scope.get("method", "")
        path: str = self._clean(scope.get("path", ""))
        raw_query = scope.get("query_string", b"")
        query: str = self._clean(raw_query.decode("latin-1"))
        fields: dict[str, object] = {
            "http_method": method,
            "http_path": path,
            "http_query": query,
            "http_status": status,
            "duration_ms": round(elapsed_ms, 3),
            "client_ip": get_client_ip_from_scope(
                scope,
                trusted_header=self._trusted_ip_header,
            ),
        }
        if error is not None:
            fields["error"] = error
        if layers:
            fields["layers"] = layers
        if queries is not None:
            fields["query_count"] = queries[0]
            fields["query_ms"] = round(queries[1], 3)
        correlation = get_request_id() or request_id or scope.get(_REQUEST_ID_SCOPE_KEY)
        if correlation is not None:
            fields["request_id"] = correlation
        level = logging.ERROR if status >= _SERVER_ERROR else self.level
        self.logger.log(
            level,
            "%s %s %d %.1fms",
            method,
            path,
            status,
            elapsed_ms,
            extra=fields,
        )

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        """Time the request, capture its status, and log it once.

        The status is read off ``http.response.start`` rather than from a
        returned ``Response``, because at the ASGI layer there is no
        returned response — and because wrapping ``send`` leaves the
        downstream exception path exactly as it was.

        A propagating exception is logged and re-raised, never swallowed:
        the service's own handlers still decide what the client sees. When
        nothing was sent before it, the line records ``500``, which is what
        the server will answer.

        Args:
            scope (Scope): The ASGI scope.
            receive (Receive): The upstream receive callable.
            send (Send): The upstream send callable.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        if self._exempt.matches(path):
            await self.app(scope, receive, send)
            return

        status: int | None = None
        request_id: str | None = None
        started = time.perf_counter()

        async def _watched_send(message: Message) -> None:
            nonlocal status, request_id
            if message["type"] == "http.response.start":
                status = int(message["status"])
                for key, raw in message.get("headers") or []:
                    if key.lower() == self._request_id_header and raw:
                        request_id = raw.decode("latin-1")
                        break
            await send(message)

        timing_token = start_layer_timings() if self._include_layer_timings else None
        query_scope: AbstractContextManager[None] = (
            track_queries() if self._include_query_count else nullcontext()
        )
        error_name: str | None = None
        queries: tuple[int, float] | None = None
        try:
            with query_scope:
                try:
                    await self.app(scope, receive, _watched_send)
                finally:
                    if self._include_query_count:
                        stats = current_query_stats()
                        queries = (stats.count, stats.total_ms)
        except BaseException as exc:
            error_name = type(exc).__name__
            raise
        finally:
            layers: dict[str, float] | None = None
            if timing_token is not None:
                try:
                    recorded = get_layer_timings()
                    if recorded:
                        layers = {
                            f"{layer}_ms": round(duration_ms, 3)
                            for layer, duration_ms in recorded.items()
                        }
                finally:
                    clear_layer_timings(timing_token)
            self._emit(
                scope,
                status=status if status is not None else _SERVER_ERROR,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                error=error_name,
                request_id=request_id,
                layers=layers,
                queries=queries,
            )


__all__: list[str] = [
    "AccessLogMiddleware",
]

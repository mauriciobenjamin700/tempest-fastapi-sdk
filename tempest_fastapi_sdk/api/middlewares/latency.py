"""Per-route request latency written to any metric sink.

:class:`LatencyMiddleware` times every HTTP request and records it under one
key with ``method`` and ``route`` labels, the route being the matched
template (``/items/{item_id}``), never the raw URL. Pair it with
:class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore` for per-window
percentiles shared by every worker, or with
:class:`~tempest_fastapi_sdk.metrics.PrometheusSink`.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Final

from pydantic import JsonValue
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tempest_fastapi_sdk.api.middlewares._exempt import PathExemption
from tempest_fastapi_sdk.core.url_redaction import redact_request_url
from tempest_fastapi_sdk.metrics.sink import (
    SINK_LOGGER_NAME,
    MetricOutcomeEnum,
    MetricSink,
    outcome_for_exception,
    report_sink_failure,
)

DEFAULT_LATENCY_KEY: Final[str] = "http.request"
"""Key :class:`LatencyMiddleware` records under by default (family ``http``)."""

UNMATCHED_ROUTE_LABEL: Final[str] = "<unmatched>"
"""``route`` label of a request that matched no route.

The same value the Prometheus middleware uses: labelling a 404 with the raw
URL would let any client mint a series per path it invents.
"""

_KNOWN_HTTP_METHODS: Final[frozenset[str]] = frozenset(
    {"CONNECT", "DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT", "TRACE"},
)
_OTHER_METHOD_LABEL: Final[str] = "OTHER"
_SERVER_ERROR: Final[int] = 500
_REQUEST_ID_HEADER: Final[bytes] = b"x-request-id"


class LatencyMiddleware:
    """ASGI middleware recording each request's duration in a metric sink.

    Each HTTP request becomes one ``sink.record(key, duration_ms, ...)``
    with labels ``method`` (the request method, or ``"OTHER"`` for a
    non-standard token) and ``route`` (the matched route template, or
    ``"<unmatched>"``). The outcome is ``"error"`` for a ``5xx`` response or
    an exception that propagated (classified by
    :func:`~tempest_fastapi_sdk.metrics.outcome_for_exception`, so a
    timeout is ``"timeout"`` and a cancelled request ``"cancelled"``), and
    ``"ok"`` otherwise. The exemplar carries ``status``, ``at`` (ISO-8601 UTC
    end time), ``path`` (the request path, with the SDK's capability URL
    credentials hidden unless ``redact_capability_urls=False``),
    ``request_id`` when the response sets ``X-Request-ID``, and whatever
    ``attributes`` returns.

    The duration covers the whole downstream call, streamed body included.
    Lifespan and websocket scopes pass through unmeasured. A sink or an
    ``attributes`` callable that raises is logged on the ``tempest.metrics``
    logger and never reaches the response.

    Attributes:
        app (ASGIApp): The wrapped ASGI application.
        sink (MetricSink): Where durations go.
        key (str): The metric key.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        sink: MetricSink,
        key: str = DEFAULT_LATENCY_KEY,
        attributes: Callable[[Request], Mapping[str, JsonValue]] | None = None,
        exempt_paths: tuple[str, ...] = (),
        exempt_prefixes: tuple[str, ...] = (),
        redact_capability_urls: bool = True,
    ) -> None:
        """Configure the middleware.

        Args:
            app (ASGIApp): The wrapped ASGI application.
            sink (MetricSink): Destination of every duration, e.g. a
                :class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore`.
            key (str): The metric key. Its family (before the first dot)
                picks the store's band set.
            attributes (Callable[[Request], Mapping[str, JsonValue]] | None):
                Extra exemplar attributes, called after the response with
                the request (its ``state`` as the handlers left it), e.g.
                ``lambda request: {"principal_id": getattr(request.state,
                "user_id", None)}``.
            exempt_paths (tuple[str, ...]): Exact paths not measured.
            exempt_prefixes (tuple[str, ...]): Path prefixes not measured
                (a long-lived SSE stream, for one).
            redact_capability_urls (bool): Hide the credentials the SDK
                itself puts in URLs (the token segment of
                ``/password-reset/{token}`` and its siblings) in the
                exemplar ``path``, with
                :func:`~tempest_fastapi_sdk.core.url_redaction.redact_request_url`.
                Default ``True``: ``RedisLatencyStore`` keeps the slowest
                exemplar of each window and ``LatencyRollup`` copies it into
                a table, and a low-traffic reset route makes the victim's own
                click that exemplar. Set ``False`` only when nothing that
                reads the store may not also redeem those links.
        """
        self.app: ASGIApp = app
        self.sink: MetricSink = sink
        self.key: str = key
        self._attributes: Callable[[Request], Mapping[str, JsonValue]] | None = (
            attributes
        )
        self._exempt: PathExemption = PathExemption(
            paths=exempt_paths, prefixes=exempt_prefixes
        )
        self._redact_capability_urls: bool = redact_capability_urls

    @staticmethod
    def _route_template(scope: Scope) -> str:
        """Pick the route template the request matched.

        Args:
            scope (Scope): The HTTP scope, after routing.

        Returns:
            str: The template, or :data:`UNMATCHED_ROUTE_LABEL`.
        """
        route = scope.get("route")
        if route is not None and hasattr(route, "path"):
            return str(route.path)
        return UNMATCHED_ROUTE_LABEL

    def _exemplar(
        self,
        scope: Scope,
        *,
        status: int,
        request_id: str | None,
    ) -> dict[str, JsonValue]:
        """Build the exemplar of one request.

        Args:
            scope (Scope): The HTTP scope.
            status (int): Response status.
            request_id (str | None): ``X-Request-ID`` of the response.

        Returns:
            dict[str, JsonValue]: The attributes.
        """
        path = str(scope.get("path", ""))
        if self._redact_capability_urls:
            path = redact_request_url(path)
        exemplar: dict[str, JsonValue] = {
            "status": status,
            "at": datetime.now(UTC).isoformat(),
            "path": path,
        }
        if request_id:
            exemplar["request_id"] = request_id
        if self._attributes is not None:
            try:
                exemplar.update(self._attributes(Request(scope)))
            except Exception:
                logging.getLogger(SINK_LOGGER_NAME).warning(
                    "LatencyMiddleware attributes callable raised; exemplar kept "
                    "without it.",
                    exc_info=True,
                )
        return exemplar

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Time the request and record it once it finished.

        Args:
            scope (Scope): The ASGI scope.
            receive (Receive): The upstream receive callable.
            send (Send): The upstream send callable.
        """
        if scope["type"] != "http" or self._exempt.matches(scope.get("path", "")):
            await self.app(scope, receive, send)
            return

        status: int | None = None
        request_id: str | None = None

        async def _send(message: Message) -> None:
            nonlocal status, request_id
            if message["type"] == "http.response.start":
                status = int(message["status"])
                for name, raw in message.get("headers") or []:
                    if name.lower() == _REQUEST_ID_HEADER and raw:
                        request_id = raw.decode("latin-1")
                        break
            await send(message)

        error: BaseException | None = None
        started = time.perf_counter()
        try:
            await self.app(scope, receive, _send)
        except BaseException as exc:
            error = exc
            raise
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            final_status = status if status is not None else _SERVER_ERROR
            if error is not None:
                outcome = outcome_for_exception(error)
            elif final_status >= _SERVER_ERROR:
                outcome = MetricOutcomeEnum.ERROR
            else:
                outcome = MetricOutcomeEnum.OK
            raw_method = str(scope.get("method", ""))
            method = (
                raw_method if raw_method in _KNOWN_HTTP_METHODS else _OTHER_METHOD_LABEL
            )
            try:
                self.sink.record(
                    self.key,
                    elapsed_ms,
                    outcome=outcome.value,
                    labels={"method": method, "route": self._route_template(scope)},
                    exemplar=self._exemplar(
                        scope, status=final_status, request_id=request_id
                    ),
                )
            except Exception:
                report_sink_failure(self.sink)


__all__: list[str] = [
    "DEFAULT_LATENCY_KEY",
    "UNMATCHED_ROUTE_LABEL",
    "LatencyMiddleware",
]

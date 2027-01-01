"""``SlowRequestMiddleware`` — hand every request over a duration to a callback.

``AccessLogMiddleware`` writes one line per request and ``PrometheusMiddleware``
aggregates latency into histograms, but neither keeps the *individual*
request that crossed a limit in a shape a service can store and investigate
later. ``@timed(threshold_ms=...)`` only logs, and per function. Every service
that wanted "persist the slow requests" wrote an ``@app.middleware("http")``
around ``call_next``, timed it by hand and enqueued whatever it remembered to
collect.

This module is that middleware, with the details settled once:

1. **Pure ASGI.** Like the other middlewares here, the status is read off
   ``http.response.start`` through a ``send`` wrapper, so the downstream
   exception path is untouched, and the duration covers the whole downstream
   call — a streamed body included, up to its last chunk.
2. **The callback never adds latency to the response it describes.** On a
   completed request it runs after the last body message was handed to the
   server, the same point Starlette's ``BackgroundTasks`` run at. When an
   exception propagates, no response has been sent yet (the server answers
   it further out), so the callback is scheduled as a background task
   instead of delaying that ``500``.
3. **The callback cannot break the request.** An exception raised by it, or
   by the ``attributes`` extractor, is logged on ``tempest.slow_request`` and
   swallowed.
4. **The route is the template.** ``/orders/{order_id}``, never the raw URL,
   and ``"<unmatched>"`` for every request that matched no route — the same
   rule ``PrometheusMiddleware`` follows, so a scanner hitting random paths
   cannot grow whatever store the samples land in by one key per path.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import nullcontext
from contextvars import Token
from datetime import UTC, datetime
from typing import Final

from pydantic import Field, JsonValue, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tempest_fastapi_sdk.api.middlewares._exempt import PathExemption
from tempest_fastapi_sdk.api.middlewares.latency import UNMATCHED_ROUTE_LABEL
from tempest_fastapi_sdk.api.middlewares.request_id import _REQUEST_ID_SCOPE_KEY
from tempest_fastapi_sdk.api.routing import route_template
from tempest_fastapi_sdk.core.context import get_request_id
from tempest_fastapi_sdk.core.timing import (
    clear_layer_timings,
    get_layer_timings,
    start_layer_timings,
)
from tempest_fastapi_sdk.core.url_redaction import redact_request_url
from tempest_fastapi_sdk.db.pool_metrics import (
    _any_pool_metrics_attached,
    current_pool_wait_ms,
    track_pool_wait,
)
from tempest_fastapi_sdk.db.query_counter import (
    _any_counter_attached,
    current_query_stats,
    current_repeated_queries,
    track_queries,
)
from tempest_fastapi_sdk.db.query_recorder import RepeatedQuery
from tempest_fastapi_sdk.schemas.base import BaseSchema

logger: logging.Logger = logging.getLogger("tempest.slow_request")

_SERVER_ERROR: Final[int] = 500


_MAX_REPEATED: Final[int] = 10
"""Repeated queries a sample carries, the most repeated first."""


class SlowRequestQuery(BaseSchema):
    """A query that ran several times from the same lines in a slow request.

    Attributes:
        statement (str): The SQL, with every value replaced by ``?``.
        count (int): Times it ran.
        total_ms (float): Time in the driver, added up, in milliseconds.
        origin (list[str]): Lines of the project that ran it, innermost first,
            as in ``"src/services/order.py:41 in list_orders"``.
    """

    statement: str
    count: int
    total_ms: float
    origin: list[str] = Field(default_factory=list)


class SlowRequestSample(BaseSchema):
    """One request that took at least ``threshold_ms``.

    Built by :class:`SlowRequestMiddleware` and handed to its ``on_slow``
    callback. It carries no request or response body and no header values
    besides the correlation id, so storing it does not store user data the
    service did not choose to put in ``attributes``.

    Attributes:
        method (str): The HTTP method as the client sent it.
        route (str): The matched route template (``/orders/{order_id}``), or
            ``"<unmatched>"`` (``UNMATCHED_ROUTE_LABEL``, shared with
            ``LatencyMiddleware``) when no route matched.
        path (str): The request path, with the SDK's capability URL
            credentials (the token of ``/password-reset/{token}`` and its
            siblings) hidden unless the middleware was built with
            ``redact_capability_urls=False``. Kept for investigation; group
            and aggregate by ``route``, which has bounded cardinality.
        status (int): The status sent, or ``500`` when an exception
            propagated before any response started.
        duration_ms (float): Wall-clock time from the request entering the
            middleware until the downstream app returned — for a streamed
            response, until its last chunk was handed to the server.
        threshold_ms (float): The threshold the middleware was configured
            with, so a stored sample says how slow "slow" was.
        started_at (datetime): When the request entered the middleware, in
            UTC.
        layers (dict[str, float]): Accumulated milliseconds per layer
            recorded by :func:`~tempest_fastapi_sdk.core.timing.timed` /
            :func:`~tempest_fastapi_sdk.core.timing.instrument_layer`, keyed
            ``"<layer>_ms"`` like the access log's ``layers`` field. Empty
            when nothing instrumented ran.
        query_count (int | None): SQL statements the request issued, or
            ``None`` when no
            :class:`~tempest_fastapi_sdk.db.query_counter.QueryCounter` was
            attached to any engine.
        query_ms (float | None): Time those statements spent in the driver,
            in milliseconds, or ``None`` alongside ``query_count``.
        repeated_queries (list[SlowRequestQuery]): The queries that repeated,
            at most 10, the most repeated first. Needs a ``QueryCounter`` with
            ``warn_repeated``; empty otherwise.
        pool_wait_ms (float | None): Time the request spent waiting for a
            connection from the SQLAlchemy pool, in milliseconds, or
            ``None`` when no
            :class:`~tempest_fastapi_sdk.db.pool_metrics.PoolMetrics` was
            attached to any engine.
        request_id (str | None): The correlation id, when
            ``RequestIDMiddleware`` set one.
        error (str | None): Class name of the exception that propagated out
            of the app, or ``None`` when it completed.
        attributes (dict[str, JsonValue]): Whatever the ``attributes``
            extractor returned for the request, e.g. the authenticated
            principal. Empty when no extractor was configured or it failed.
    """

    method: str
    route: str
    path: str
    status: int
    duration_ms: float
    threshold_ms: float
    started_at: datetime
    layers: dict[str, float] = Field(default_factory=dict)
    query_count: int | None = None
    query_ms: float | None = None
    repeated_queries: list[SlowRequestQuery] = Field(default_factory=list)
    pool_wait_ms: float | None = None
    request_id: str | None = None
    error: str | None = None
    attributes: dict[str, JsonValue] = Field(default_factory=dict)


SlowRequestCallback = Callable[[SlowRequestSample], Awaitable[None] | None]
"""``on_slow`` callback: sync or async, receives the sample, returns nothing."""

SlowRequestAttributes = Callable[[Request], Mapping[str, JsonValue]]
"""``attributes`` extractor: reads the finished request, returns JSON values."""


def _route_template(scope: Scope) -> str:
    """Return the route template the request matched.

    Args:
        scope (Scope): The HTTP scope, after the router filled it in.

    Returns:
        str: The matched route's ``path`` template, or
        ``UNMATCHED_ROUTE_LABEL`` when no route matched.
    """
    return route_template(scope) or UNMATCHED_ROUTE_LABEL


def _is_async_callable(func: object) -> bool:
    """Return whether calling ``func`` produces a coroutine.

    Covers plain ``async def`` functions and instances whose ``__call__`` is
    ``async def``, which :func:`inspect.iscoroutinefunction` alone misses.

    Args:
        func (object): The callable to inspect.

    Returns:
        bool: ``True`` when ``func`` must be awaited.
    """
    return inspect.iscoroutinefunction(func) or inspect.iscoroutinefunction(
        type(func).__call__,
    )


class SlowRequestMiddleware:
    """Call ``on_slow`` with a :class:`SlowRequestSample` for every slow request.

    A request is slow when its duration reaches ``threshold_ms``. Faster
    requests cost two clock reads and the per-request scopes below; the
    sample is only built, and ``attributes`` only evaluated, for slow ones.

    The middleware opens a :func:`~tempest_fastapi_sdk.db.query_counter.track_queries`
    scope per request when a ``QueryCounter`` is attached, and a
    :func:`~tempest_fastapi_sdk.db.pool_metrics.track_pool_wait` scope when a
    ``PoolMetrics`` is (scopes nest and count upwards, so an outer
    ``AccessLogMiddleware(include_query_count=True)`` still sees the same
    statements) and binds a layer-timing accumulator when none is bound
    yet — reusing the one an outer ``AccessLogMiddleware(include_layer_timings=True)``
    bound, so both report the same layers.

    Lifespan and websocket scopes pass through untouched.

    Attributes:
        app (ASGIApp): The wrapped ASGI application.
        threshold_ms (float): Duration, in milliseconds, from which a request
            is reported.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        threshold_ms: float,
        on_slow: SlowRequestCallback,
        attributes: SlowRequestAttributes | None = None,
        exempt_paths: tuple[str, ...] = (),
        exempt_prefixes: tuple[str, ...] = (),
        request_id_header: str = "X-Request-ID",
        redact_capability_urls: bool = True,
    ) -> None:
        """Initialize.

        Args:
            app (ASGIApp): The wrapped ASGI application.
            threshold_ms (float): A request whose duration is greater than
                or equal to this many milliseconds is reported. ``0``
                reports every request.
            on_slow (SlowRequestCallback): Receives each sample. ``async
                def`` callbacks are awaited; plain functions run in the
                thread pool, so a blocking write does not stall the event
                loop. It runs after the response was sent; an exception it
                raises is logged on ``tempest.slow_request`` and dropped.
            attributes (SlowRequestAttributes | None): Called with the
                finished :class:`~starlette.requests.Request` of a slow
                request, after the app returned, so it can read what the
                auth dependency stored on ``request.state``. Its result
                becomes ``SlowRequestSample.attributes``. It must be
                synchronous and cheap; an exception it raises is logged and
                the sample is reported with empty attributes. ``None``
                reports no attributes.
            exempt_paths (tuple[str, ...]): Exact paths never reported
                (matched by equality, like every middleware in this package).
            exempt_prefixes (tuple[str, ...]): Path prefixes never reported.
                The case this exists for is a long-lived stream (SSE): it is
                slow by design, and its duration says nothing about a
                problem.
            request_id_header (str): Response header the correlation id is
                read from when the context variable is empty. Must match
                ``RequestIDMiddleware``'s ``header_name``.
            redact_capability_urls (bool): Hide the credentials the SDK
                itself puts in URLs in ``SlowRequestSample.path`` and in the
                failure log lines, with
                :func:`~tempest_fastapi_sdk.core.url_redaction.redact_request_url`.
                Default ``True``: a stored sample of a slow
                ``/password-reset/{token}`` visit would otherwise keep a
                redeemable token. Set ``False`` only when nothing that reads
                the samples may not also redeem those links.

        Raises:
            ValueError: If ``threshold_ms`` is negative.
        """
        if threshold_ms < 0:
            raise ValueError("threshold_ms must be >= 0")
        self.app: ASGIApp = app
        self.threshold_ms: float = threshold_ms
        self._on_slow: SlowRequestCallback = on_slow
        self._on_slow_is_async: bool = _is_async_callable(on_slow)
        self._attributes: SlowRequestAttributes | None = attributes
        self._exempt: PathExemption = PathExemption(
            paths=exempt_paths, prefixes=exempt_prefixes
        )
        self._request_id_header: bytes = request_id_header.lower().encode("latin-1")
        self._redact_capability_urls: bool = redact_capability_urls
        self._background: set[asyncio.Task[None]] = set()

    def _path(self, scope: Scope) -> str:
        """Return the request path as samples and log lines show it.

        Args:
            scope (Scope): The ASGI scope of the request.

        Returns:
            str: The path, redacted unless ``redact_capability_urls=False``.
        """
        path = str(scope.get("path", ""))
        return redact_request_url(path) if self._redact_capability_urls else path

    def _extract_attributes(self, scope: Scope) -> dict[str, JsonValue]:
        """Run the ``attributes`` extractor, never letting it raise.

        Args:
            scope (Scope): The ASGI scope of the finished request.

        Returns:
            dict[str, JsonValue]: The extractor's result, or ``{}`` when no
            extractor is configured or it raised.
        """
        if self._attributes is None:
            return {}
        try:
            return dict(self._attributes(Request(scope)))
        except Exception:
            logger.exception(
                "SlowRequestMiddleware attributes extractor failed for %s %s",
                scope.get("method", ""),
                self._path(scope),
            )
            return {}

    def _build_sample(
        self,
        scope: Scope,
        *,
        status: int,
        elapsed_ms: float,
        started_at: datetime,
        layers: dict[str, float],
        queries: tuple[int, float] | None,
        repeated: list[RepeatedQuery],
        pool_wait_ms: float | None,
        request_id: str | None,
        error: str | None,
    ) -> SlowRequestSample | None:
        """Assemble the sample of a slow request, never letting it raise.

        Runs inside the request's ``finally`` block, where an exception
        would replace the response (or the exception already propagating).
        When ``attributes`` returns something that is not a JSON value, the
        sample is rebuilt without attributes; any other failure is logged
        and the request goes unreported.

        Args:
            scope (Scope): The ASGI scope of the finished request.
            status (int): The status sent, or ``500``.
            elapsed_ms (float): The measured duration in milliseconds.
            started_at (datetime): When the request entered, in UTC.
            layers (dict[str, float]): Per-layer timings, keyed
                ``"<layer>_ms"``.
            queries (tuple[int, float] | None): ``(count, total_ms)``, or
                ``None`` when no query counter is attached.
            repeated (list[RepeatedQuery]): The queries that repeated.
            pool_wait_ms (float | None): Pool acquisition wait, or ``None``
                when no ``PoolMetrics`` is attached.
            request_id (str | None): Correlation id read off the response
                headers, used when the context variable is empty.
            error (str | None): Class name of the propagating exception.

        Returns:
            SlowRequestSample | None: The sample, or ``None`` when it could
            not be built.
        """
        fields: dict[str, object] = {
            "method": scope.get("method", ""),
            "route": _route_template(scope),
            "path": self._path(scope),
            "status": status,
            "duration_ms": round(elapsed_ms, 3),
            "threshold_ms": self.threshold_ms,
            "started_at": started_at,
            "layers": layers,
            "query_count": queries[0] if queries is not None else None,
            "query_ms": round(queries[1], 3) if queries is not None else None,
            "repeated_queries": [
                {
                    "statement": query.statement,
                    "count": query.count,
                    "total_ms": round(query.total_ms, 3),
                    "origin": list(query.origin),
                }
                for query in repeated[:_MAX_REPEATED]
            ],
            "pool_wait_ms": (
                round(pool_wait_ms, 3) if pool_wait_ms is not None else None
            ),
            "request_id": (
                get_request_id() or request_id or scope.get(_REQUEST_ID_SCOPE_KEY)
            ),
            "error": error,
        }
        try:
            return SlowRequestSample.model_validate(
                {**fields, "attributes": self._extract_attributes(scope)},
            )
        except ValidationError:
            logger.exception(
                "SlowRequestMiddleware attributes for %s %s are not JSON values;"
                " reporting the sample without them",
                fields["method"],
                fields["path"],
            )
        try:
            return SlowRequestSample.model_validate(fields)
        except Exception:
            logger.exception(
                "SlowRequestMiddleware could not build the sample for %s %s",
                fields["method"],
                fields["path"],
            )
            return None

    async def _deliver(self, sample: SlowRequestSample) -> None:
        """Hand ``sample`` to ``on_slow``, logging and swallowing any failure.

        Args:
            sample (SlowRequestSample): The sample to report.
        """
        try:
            if self._on_slow_is_async:
                result = self._on_slow(sample)
                if inspect.isawaitable(result):
                    await result
            else:
                await run_in_threadpool(self._on_slow, sample)
        except Exception:
            logger.exception(
                "SlowRequestMiddleware on_slow callback failed for %s %s",
                sample.method,
                sample.route,
            )

    def _schedule(self, sample: SlowRequestSample) -> None:
        """Deliver ``sample`` from a background task.

        Used when an exception is propagating: no response was sent yet, and
        awaiting the callback here would delay the ``500`` the server is
        about to answer. The task is held in a set until it finishes, so it
        is not garbage-collected mid-flight.

        Args:
            sample (SlowRequestSample): The sample to report.
        """
        task = asyncio.get_running_loop().create_task(self._deliver(sample))
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Time the request and report it when it reaches the threshold.

        Args:
            scope (Scope): The ASGI scope.
            receive (Receive): The upstream receive callable.
            send (Send): The upstream send callable.
        """
        if scope["type"] != "http" or self._exempt.matches(scope.get("path", "")):
            await self.app(scope, receive, send)
            return

        status: int | None = None
        header_request_id: str | None = None

        async def _watched_send(message: Message) -> None:
            nonlocal status, header_request_id
            if message["type"] == "http.response.start":
                status = int(message["status"])
                for key, raw in message.get("headers") or []:
                    if key.lower() == self._request_id_header and raw:
                        header_request_id = raw.decode("latin-1")
                        break
            await send(message)

        timing_token: Token[dict[str, float] | None] | None = (
            start_layer_timings() if get_layer_timings() is None else None
        )
        count_queries = _any_counter_attached()
        query_scope = track_queries() if count_queries else nullcontext()
        measure_pool_wait = _any_pool_metrics_attached()
        pool_scope = track_pool_wait() if measure_pool_wait else nullcontext()
        started_at = datetime.now(UTC)
        started = time.perf_counter()
        error: BaseException | None = None
        layers: dict[str, float] = {}
        queries: tuple[int, float] | None = None
        repeated: list[RepeatedQuery] = []
        pool_wait_ms: float | None = None
        try:
            with query_scope, pool_scope:
                try:
                    await self.app(scope, receive, _watched_send)
                finally:
                    if count_queries:
                        stats = current_query_stats()
                        queries = (stats.count, stats.total_ms)
                        repeated = current_repeated_queries()
                    if measure_pool_wait:
                        pool_wait_ms = current_pool_wait_ms()
        except BaseException as exc:
            error = exc
            raise
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            recorded = get_layer_timings()
            if recorded:
                layers = {
                    f"{layer}_ms": round(duration_ms, 3)
                    for layer, duration_ms in recorded.items()
                }
            if timing_token is not None:
                clear_layer_timings(timing_token)
            if elapsed_ms >= self.threshold_ms:
                sample = self._build_sample(
                    scope,
                    status=status if status is not None else _SERVER_ERROR,
                    elapsed_ms=elapsed_ms,
                    started_at=started_at,
                    layers=layers,
                    queries=queries,
                    repeated=repeated,
                    pool_wait_ms=pool_wait_ms,
                    request_id=header_request_id,
                    error=type(error).__name__ if error is not None else None,
                )
                if sample is not None and error is None:
                    await self._deliver(sample)
                elif sample is not None:
                    self._schedule(sample)


__all__: list[str] = [
    "SlowRequestAttributes",
    "SlowRequestCallback",
    "SlowRequestMiddleware",
    "SlowRequestSample",
]

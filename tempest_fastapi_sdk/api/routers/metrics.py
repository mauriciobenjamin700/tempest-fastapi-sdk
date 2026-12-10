"""Prometheus ``/metrics`` endpoint built on ``prometheus-client``.

Exposes the metrics in the standard Prometheus exposition format so
any Prometheus scraper / Grafana Agent / VictoriaMetrics agent can
poll the service directly. Built-in collectors track per-request
counts, latency histogram, and in-flight gauge; callers can also
register their own counters/histograms against the shared registry.

The endpoint **MUST** stay behind a private network or an
``X-Token`` dependency in production — metric labels often leak
internal path structure.

Requires the ``[prometheus]`` extra.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, cast

from fastapi import APIRouter, Depends, Response, params
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tempest_fastapi_sdk.api.dependencies.auth import require_x_token

if TYPE_CHECKING:
    from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

try:
    from prometheus_client import (
        CONTENT_TYPE_LATEST,
        CollectorRegistry,
        Counter,
        Gauge,
        Histogram,
        generate_latest,
    )

    _PROMETHEUS_AVAILABLE = True
except ImportError:  # pragma: no cover - guarded by [prometheus] extra
    _PROMETHEUS_AVAILABLE = False


# Default histogram buckets in seconds — covers fast-IO services up
# to ~10s p99 without absurd cardinality.
DEFAULT_LATENCY_BUCKETS: tuple[float, ...] = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
)


_UNMATCHED_ROUTE_LABEL: str = "<unmatched>"
"""``path`` label for a request that matched no route.

A 404 has no route template, and labelling it with the raw URL would let
any client mint a new series per path it invents. Every unmatched request
shares this one value instead.
"""

_KNOWN_HTTP_METHODS: frozenset[str] = frozenset(
    {"CONNECT", "DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT", "TRACE"},
)
"""Methods that keep their own ``method`` label (RFC 9110 plus ``PATCH``)."""

_OTHER_METHOD_LABEL: str = "OTHER"
"""``method`` label for any method token outside ``_KNOWN_HTTP_METHODS``."""


def _require_prometheus() -> None:
    """Raise a clear error when the optional dependency is missing."""
    if not _PROMETHEUS_AVAILABLE:
        raise ImportError(
            "Prometheus metrics require the [prometheus] extra. "
            "Install with `pip install tempest-fastapi-sdk[prometheus]`."
        )


def make_prometheus_registry() -> CollectorRegistry:
    """Build a fresh :class:`CollectorRegistry`.

    Use this once at app boot, share the registry across the
    middleware and any custom metric you register, then pass it to
    :func:`make_prometheus_router`.

    Returns:
        CollectorRegistry: An empty registry, decoupled from the
        ``prometheus_client`` default singleton so tests don't bleed
        metrics between runs.

    Raises:
        ImportError: When the ``[prometheus]`` extra is missing.
    """
    _require_prometheus()
    return CollectorRegistry()


class PrometheusMiddleware:
    """ASGI middleware tracking HTTP requests on three core metrics.

    Registered series:

    - ``http_requests_total{method, path, status}`` (Counter) —
      every request counts here once the response status is known.
    - ``http_request_duration_seconds{method, path}`` (Histogram) —
      end-to-end latency in seconds.
    - ``http_requests_in_progress{method}`` (Gauge) — live inflight
      count, decremented in a ``finally`` so dropped connections
      never leave stale gauges.

    The ``path`` label uses the **route template** (e.g.
    ``/orders/{order_id}``) when the request hit a FastAPI route,
    not the raw URL, and ``"<unmatched>"`` when it hit none (every 404
    shares that one value). The ``method`` label is the request method
    when it is a standard one (``GET``, ``HEAD``, ``POST``, ``PUT``,
    ``PATCH``, ``DELETE``, ``OPTIONS``, ``CONNECT``, ``TRACE``) and
    ``"OTHER"`` for any other token.
    Neither label takes a value the client chooses freely, so the
    number of series is bounded by routes x methods x statuses.

    Pure ASGI: the status is read off ``http.response.start`` through a
    ``send`` wrapper, and the duration covers the whole downstream call,
    streamed body included. Lifespan and websocket scopes pass through
    unmeasured. Until 0.385.0 this was a ``BaseHTTPMiddleware``
    subclass, whose timer stopped once the response headers were ready.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        registry: CollectorRegistry,
        latency_buckets: tuple[float, ...] = DEFAULT_LATENCY_BUCKETS,
    ) -> None:
        """Initialize the middleware.

        Args:
            app (ASGIApp): The wrapped ASGI app.
            registry (CollectorRegistry): Shared registry. Reuse the
                same instance for ``make_prometheus_router`` so the
                ``/metrics`` endpoint scrapes these series.
            latency_buckets (tuple[float, ...]): Histogram bucket
                upper bounds in seconds.

        Raises:
            ImportError: When the ``[prometheus]`` extra is missing.
        """
        _require_prometheus()
        self.app: ASGIApp = app
        self.requests_total: Counter = Counter(
            "http_requests_total",
            "HTTP requests by method, route template, and response status.",
            labelnames=("method", "path", "status"),
            registry=registry,
        )
        self.request_duration: Histogram = Histogram(
            "http_request_duration_seconds",
            "HTTP request latency by method and route template (seconds).",
            labelnames=("method", "path"),
            buckets=latency_buckets,
            registry=registry,
        )
        self.in_progress: Gauge = Gauge(
            "http_requests_in_progress",
            "HTTP requests currently being handled.",
            labelnames=("method",),
            registry=registry,
        )

    @staticmethod
    def _route_template(scope: Scope) -> str:
        """Pick the route template the request matched.

        Args:
            scope (Scope): The HTTP scope, after the router filled it in.

        Returns:
            str: The matched route's template, or ``"<unmatched>"`` when
            no route matched.
        """
        route = scope.get("route")
        if route is not None and hasattr(route, "path"):
            return str(route.path)
        return _UNMATCHED_ROUTE_LABEL

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Wrap the request with counters, gauge, and latency timer.

        The status defaults to ``500`` when the downstream app raised
        before sending ``http.response.start``; the exception still
        propagates.

        Args:
            scope (Scope): The ASGI scope.
            receive (Receive): The upstream receive callable.
            send (Send): The upstream send callable.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw_method: str = scope.get("method", "")
        method = (
            raw_method if raw_method in _KNOWN_HTTP_METHODS else _OTHER_METHOD_LABEL
        )
        status_code = 500

        async def _send(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        in_progress = self.in_progress.labels(method=method)
        in_progress.inc()
        start = time.perf_counter()
        try:
            await self.app(scope, receive, _send)
        finally:
            elapsed = time.perf_counter() - start
            path = self._route_template(scope)
            self.requests_total.labels(
                method=method,
                path=path,
                status=str(status_code),
            ).inc()
            self.request_duration.labels(method=method, path=path).observe(elapsed)
            in_progress.dec()


def _as_route_dependency(dependency: Callable[..., Any] | params.Depends) -> Any:
    """Normalize one ``dependencies=`` item into a FastAPI ``Depends``.

    Accepts both a bare callable (wrapped here) and an item that is
    already a ``Depends(...)`` / ``Security(...)`` (passed through
    untouched, so it is never wrapped twice). Rejects
    :func:`require_x_token`: it is an imperative helper whose ``secret``
    and ``token`` parameters FastAPI would resolve as **query
    parameters**, so every scrape answers ``422`` unless the shared
    secret travels in the URL, where it leaks into access logs.

    Args:
        dependency (Callable[..., Any] | params.Depends): A dependency
            callable or an existing ``Depends(...)`` marker.

    Returns:
        Any: The ``Depends`` marker to attach to the route.

    Raises:
        TypeError: When ``dependency`` is (or wraps) :func:`require_x_token`.
    """
    if isinstance(dependency, params.Depends):
        marker: Any = dependency
        target: Callable[..., Any] | None = dependency.dependency
    else:
        marker = Depends(dependency)
        target = dependency
    if target is require_x_token:
        raise TypeError(
            "require_x_token is not a FastAPI dependency: its 'secret' and "
            "'token' parameters would be read from the query string. Pass "
            "make_token_dependency(secret) instead, which reads the "
            "X-Token header."
        )
    return marker


def make_prometheus_router(
    *,
    registry: CollectorRegistry,
    path: str = "/metrics",
    dependencies: list[Callable[..., Any] | params.Depends] | None = None,
) -> APIRouter:
    """Build the ``GET /metrics`` router scraping ``registry``.

    The endpoint is **unauthenticated by default**: without
    ``dependencies`` anyone who reaches the port can scrape it, and
    metric labels leak the service's route structure. Gate it with a
    header-based dependency such as :func:`make_token_dependency`.

    Each item of ``dependencies`` may be a bare dependency callable
    (wrapped in ``Depends`` here) or an already-built ``Depends(...)``
    / ``Security(...)`` marker (attached as-is, never wrapped twice).

    Args:
        registry (CollectorRegistry): The same registry passed to
            :class:`PrometheusMiddleware` and any custom metric.
        path (str): Endpoint path. Defaults to ``/metrics``.
        dependencies (list[Callable[..., Any] | params.Depends] | None):
            FastAPI dependencies attached to the route. ``None``
            (default) leaves the endpoint open.

    Returns:
        APIRouter: Mount with ``app.include_router(router)``.

    Raises:
        ImportError: When the ``[prometheus]`` extra is missing.
        TypeError: When ``dependencies`` contains :func:`require_x_token`,
            whose parameters FastAPI would read from the query string.

    Examples:
        >>> from tempest_fastapi_sdk.api import (
        ...     make_prometheus_registry,
        ...     make_prometheus_router,
        ...     make_token_dependency,
        ... )
        >>> router = make_prometheus_router(
        ...     registry=make_prometheus_registry(),
        ...     dependencies=[make_token_dependency("scrape-secret")],
        ... )
        >>> [route.path for route in router.routes]
        ['/metrics']
    """
    _require_prometheus()
    router = APIRouter()

    @router.get(
        path,
        dependencies=[_as_route_dependency(d) for d in (dependencies or [])],
        include_in_schema=False,
    )
    async def metrics(response: Response) -> Response:
        """Render the registry in Prometheus exposition format.

        The route returns a ``Response`` of its own, and FastAPI copies the
        headers a dependency wrote onto its sub-response only when the route
        returns data. Without the copy below, ``make_token_dependency``'s
        ``Cache-Control: no-store`` never reached the scraper (#1028).

        Args:
            response (Response): The sub-response the route's dependencies
                wrote their headers to.

        Returns:
            Response: The exposition text, carrying those headers.
        """
        rendered = Response(
            content=generate_latest(registry),
            media_type=CONTENT_TYPE_LATEST,
        )
        rendered.headers.raw.extend(response.headers.raw)
        return rendered

    return router


class BusinessMetrics:
    """A typed factory for application metrics on the shared registry.

    Wraps ``prometheus_client``'s ``Counter`` / ``Gauge`` / ``Histogram``
    so a service declares its own business metrics — orders placed,
    queue depth, job duration — without repeating the ``registry=`` wiring
    or reaching for the global default registry. Metrics land on the same
    ``/metrics`` endpoint as the built-in request collectors.

    Creation is de-duplicated by name, so calling a factory twice with
    the same name (module re-import, tests, hot reload) returns the same
    metric instead of raising ``Duplicated timeseries``. Asking for a name
    already taken by another metric type (``gauge("x")`` after
    ``counter("x")``) raises :class:`ValueError` instead of handing back the
    cached metric of the wrong type.

    No magic: the returned objects are the real ``prometheus_client``
    metrics — ``.inc()`` / ``.set()`` / ``.observe()`` / ``.labels(...)``
    behave exactly as upstream documents.

    Example:
        ```python
        registry = make_prometheus_registry()
        metrics = BusinessMetrics(registry, namespace="shop")
        orders = metrics.counter("orders_total", "Orders placed", labelnames=["status"])
        orders.labels(status="paid").inc()
        ```

    Attributes:
        namespace (str): Optional prefix applied to every metric name
            (``"shop"`` → ``shop_orders_total``).
    """

    def __init__(
        self,
        registry: CollectorRegistry,
        *,
        namespace: str = "",
    ) -> None:
        """Bind the factory to a registry.

        Args:
            registry (CollectorRegistry): The shared registry (from
                :func:`make_prometheus_registry`) so the metrics show up
                on the same ``/metrics`` endpoint.
            namespace (str): Optional name prefix for every metric.

        Raises:
            ImportError: When the ``[prometheus]`` extra is missing.
        """
        _require_prometheus()
        self._registry: CollectorRegistry = registry
        self.namespace: str = namespace
        self._metrics: dict[str, Any] = {}

    def _full_name(self, name: str) -> str:
        """Return ``name`` prefixed with the namespace, if any.

        Args:
            name (str): The bare metric name.

        Returns:
            str: ``"{namespace}_{name}"`` or ``name`` when no namespace.
        """
        return f"{self.namespace}_{name}" if self.namespace else name

    def _get_or_create(
        self,
        factory: Any,
        name: str,
        documentation: str,
        labelnames: Sequence[str],
        **kwargs: Any,
    ) -> Any:
        """Create a metric (or return the cached one with the same name).

        Args:
            factory (Any): The ``prometheus_client`` metric class.
            name (str): The bare metric name.
            documentation (str): The HELP text.
            labelnames (Sequence[str]): Label names for the metric.
            **kwargs (Any): Extra metric kwargs (e.g. ``buckets``).

        Returns:
            Any: The registered metric instance.

        Raises:
            ValueError: When ``name`` is already registered here as a
                metric of another type.
        """
        full = self._full_name(name)
        cached = self._metrics.get(full)
        if cached is not None:
            if type(cached) is not factory:
                raise ValueError(
                    f"Metric {full!r} is already registered as a "
                    f"{type(cached).__name__}; it cannot also be a "
                    f"{factory.__name__}. Pick another name."
                )
            return cached
        metric = factory(
            full,
            documentation,
            labelnames=list(labelnames),
            registry=self._registry,
            **kwargs,
        )
        self._metrics[full] = metric
        return metric

    def counter(
        self,
        name: str,
        documentation: str,
        *,
        labelnames: Sequence[str] = (),
    ) -> Counter:
        """Register (or fetch) a monotonically increasing counter.

        Args:
            name (str): The metric name.
            documentation (str): The HELP text.
            labelnames (Sequence[str]): Optional label names.

        Returns:
            Counter: The ``prometheus_client`` counter.

        Raises:
            ValueError: When ``name`` is already registered on this
                factory as another metric type.
        """
        return cast(
            "Counter", self._get_or_create(Counter, name, documentation, labelnames)
        )

    def gauge(
        self,
        name: str,
        documentation: str,
        *,
        labelnames: Sequence[str] = (),
    ) -> Gauge:
        """Register (or fetch) a gauge (up/down value).

        Args:
            name (str): The metric name.
            documentation (str): The HELP text.
            labelnames (Sequence[str]): Optional label names.

        Returns:
            Gauge: The ``prometheus_client`` gauge.

        Raises:
            ValueError: When ``name`` is already registered on this
                factory as another metric type.
        """
        return cast(
            "Gauge", self._get_or_create(Gauge, name, documentation, labelnames)
        )

    def histogram(
        self,
        name: str,
        documentation: str,
        *,
        labelnames: Sequence[str] = (),
        buckets: Sequence[float] | None = None,
    ) -> Histogram:
        """Register (or fetch) a histogram (value distribution).

        Args:
            name (str): The metric name.
            documentation (str): The HELP text.
            labelnames (Sequence[str]): Optional label names.
            buckets (Sequence[float] | None): Bucket upper bounds;
                defaults to ``prometheus_client``'s default buckets.

        Returns:
            Histogram: The ``prometheus_client`` histogram.

        Raises:
            ValueError: When ``name`` is already registered on this
                factory as another metric type.
        """
        extra: dict[str, Any] = {}
        if buckets is not None:
            extra["buckets"] = tuple(buckets)
        return cast(
            "Histogram",
            self._get_or_create(Histogram, name, documentation, labelnames, **extra),
        )


__all__: list[str] = [
    "DEFAULT_LATENCY_BUCKETS",
    "BusinessMetrics",
    "PrometheusMiddleware",
    "make_prometheus_registry",
    "make_prometheus_router",
]

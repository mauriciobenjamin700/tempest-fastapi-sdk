"""A ready JSON report of the latency a :class:`RedisLatencyStore` holds.

:func:`make_latency_router` mounts ``GET <path>?minutes=N``: the routes
recorded by :class:`~tempest_fastapi_sdk.api.LatencyMiddleware`, slowest p95
first, the dependencies measured by
:class:`~tempest_fastapi_sdk.metrics.DependencyMetrics`, the pool wait and
hold of :class:`~tempest_fastapi_sdk.db.PoolMetrics`, and the event loop lag
of :class:`~tempest_fastapi_sdk.core.LoopLagMonitor`, for a script or an
external dashboard that has no Prometheus server to ask.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from fastapi import APIRouter, Query, params
from pydantic import Field

from tempest_fastapi_sdk.api.middlewares.latency import DEFAULT_LATENCY_KEY
from tempest_fastapi_sdk.api.routers.metrics import _as_route_dependency
from tempest_fastapi_sdk.db.pool_metrics import POOL_HOLD_KEY, POOL_WAIT_KEY
from tempest_fastapi_sdk.metrics.dependency import DEPENDENCY_KEY_FAMILY
from tempest_fastapi_sdk.metrics.latency import (
    LatencySummary,
    LatencyWindow,
    summarize_windows,
)
from tempest_fastapi_sdk.metrics.redis_latency import RedisLatencyStore
from tempest_fastapi_sdk.schemas.base import BaseSchema

DEFAULT_LATENCY_REPORT_MINUTES: Final[int] = 60
"""Window the report covers when the caller omits ``minutes``."""

LOOP_LAG_REPORT_KEY: Final[str] = "loop.lag"
"""Key ``LoopLagMonitor`` records the event loop lag under by default."""

_REQUEST_ID_FIELD: Final[str] = "request_id"


class LatencySeriesSchema(BaseSchema):
    """The latency of one series over the report window.

    Every duration is ``None`` when the series has no measurement.

    Attributes:
        count (int): Measurements.
        errors (int): Measurements whose outcome was not ``"ok"``.
        mean_ms (float | None): Mean duration.
        p50_ms (float | None): Estimated median.
        p95_ms (float | None): Estimated 95th percentile.
        p99_ms (float | None): Estimated 99th percentile.
        max_ms (float | None): Largest duration.
        worst_request_id (str | None): ``request_id`` of the measurement
            that set ``max_ms``, to find its lines in the log; ``None`` when
            the exemplar carried none.
    """

    count: int
    errors: int
    mean_ms: float | None = None
    p50_ms: float | None = None
    p95_ms: float | None = None
    p99_ms: float | None = None
    max_ms: float | None = None
    worst_request_id: str | None = None


class RouteLatencySchema(LatencySeriesSchema):
    """The latency of one route.

    Attributes:
        method (str): The HTTP method.
        route (str): The route template.
    """

    method: str
    route: str


class DependencyLatencySchema(LatencySeriesSchema):
    """The latency of one external dependency.

    Attributes:
        name (str): The dependency's logical name.
    """

    name: str


class LatencyReportSchema(BaseSchema):
    """What ``GET <path>`` answers.

    Attributes:
        minutes (int): Length of the window covered.
        start (datetime): Window start, UTC.
        end (datetime): Window end, UTC.
        routes (list[RouteLatencySchema]): One entry per route with
            measurements, highest p95 first.
        dependencies (list[DependencyLatencySchema]): One entry per
            dependency name the router was built with, in that order; without
            names, one per ``dep.<name>`` key the store holds, by name.
        pool_wait (LatencySeriesSchema | None): Time waiting for a pooled
            connection, or ``None`` without measurements.
        pool_hold (LatencySeriesSchema | None): Time a connection was held,
            or ``None`` without measurements.
        loop_lag (LatencySeriesSchema | None): Event loop lag, or ``None``
            without measurements.
    """

    minutes: int
    start: datetime
    end: datetime
    routes: list[RouteLatencySchema] = Field(default_factory=list)
    dependencies: list[DependencyLatencySchema] = Field(default_factory=list)
    pool_wait: LatencySeriesSchema | None = None
    pool_hold: LatencySeriesSchema | None = None
    loop_lag: LatencySeriesSchema | None = None


def _series_fields(summary: LatencySummary) -> dict[str, int | float | str | None]:
    """Flatten a summary into the fields of :class:`LatencySeriesSchema`.

    Args:
        summary (LatencySummary): The merged windows.

    Returns:
        dict[str, int | float | str | None]: The schema's fields.
    """
    request_id = (summary.max_exemplar or {}).get(_REQUEST_ID_FIELD)
    return {
        "count": summary.count,
        "errors": summary.errors,
        "mean_ms": summary.mean_ms,
        "p50_ms": summary.p50_ms,
        "p95_ms": summary.p95_ms,
        "p99_ms": summary.p99_ms,
        "max_ms": summary.max_ms,
        "worst_request_id": request_id if isinstance(request_id, str) else None,
    }


def _optional_series(summary: LatencySummary) -> LatencySeriesSchema | None:
    """Build a series, or ``None`` when it has no measurement.

    Args:
        summary (LatencySummary): The merged windows.

    Returns:
        LatencySeriesSchema | None: The series.
    """
    if summary.count == 0:
        return None
    return LatencySeriesSchema.model_validate(_series_fields(summary))


def _routes(windows: Sequence[LatencyWindow]) -> list[RouteLatencySchema]:
    """Group request windows by ``(method, route)`` and rank them by p95.

    Args:
        windows (Sequence[LatencyWindow]): Windows of the request key.

    Returns:
        list[RouteLatencySchema]: Highest p95 first; routes without a p95
        last.
    """
    grouped: dict[tuple[str, str], list[LatencyWindow]] = {}
    for window in windows:
        series = (window.labels.get("method", ""), window.labels.get("route", ""))
        grouped.setdefault(series, []).append(window)
    routes = [
        RouteLatencySchema.model_validate(
            {
                "method": method,
                "route": route,
                **_series_fields(summarize_windows(group)),
            }
        )
        for (method, route), group in grouped.items()
    ]
    routes.sort(key=lambda entry: (entry.p95_ms is None, -(entry.p95_ms or 0.0)))
    return routes


def make_latency_router(
    store: RedisLatencyStore,
    *,
    dependencies: Sequence[Callable[..., Any] | params.Depends] | None = None,
    allow_unauthenticated: bool = False,
    path: str = "/latency",
    tag: str = "metrics",
    dependency_names: Sequence[str] | None = None,
    request_key: str = DEFAULT_LATENCY_KEY,
    loop_lag_key: str = LOOP_LAG_REPORT_KEY,
    max_minutes: int | None = None,
    default_minutes: int = DEFAULT_LATENCY_REPORT_MINUTES,
) -> APIRouter:
    """Build ``GET <path>``, the store's latency report as JSON.

    The report covers the last ``minutes`` (query parameter) and reads only
    flushed windows: what a worker buffered since its last flush (every
    ``flush_interval_s``) shows up on the next one.

    The answer exposes every route of the service, so building the router
    without ``dependencies`` is refused unless ``allow_unauthenticated`` is
    set — the same fail-closed rule as
    :func:`~tempest_fastapi_sdk.api.make_logs_router`. An empty
    ``dependencies`` list does not count as a gate.

    Args:
        store (RedisLatencyStore): The store the middlewares record into.
        dependencies (Sequence[Callable[..., Any] | params.Depends] | None):
            The service's auth dependencies (an admin check). Callables are
            wrapped in ``Depends``; ``Depends(...)`` objects are used as
            given.
        allow_unauthenticated (bool): Build the router without any gate.
            Meant for a local run nothing else can reach.
        path (str): Path of the route.
        tag (str): OpenAPI tag of the route.
        dependency_names (Sequence[str] | None): Logical names given to
            :class:`~tempest_fastapi_sdk.metrics.DependencyMetrics`
            (``"payments"``); each becomes one entry of ``dependencies``,
            read from ``"dep.<name>"``, in this order and even without
            measurements. ``None`` (default) lists the names on every
            request with ``store.keys("dep.")``: each dependency with a
            flushed window still in the store, sorted by name, so a new one
            appears without touching the list. A dependency whose windows
            are all older than ``minutes`` still shows, with ``count=0``.
        request_key (str): Key the request latency is recorded under.
        loop_lag_key (str): Key the event loop lag is recorded under.
        max_minutes (int | None): Largest ``minutes`` accepted. ``None``
            uses the store's TTL (``store.ttl_seconds // 60``): windows
            older than that are gone.
        default_minutes (int): ``minutes`` when the caller omits it; capped
            at ``max_minutes``.

    Returns:
        APIRouter: Mount with ``app.include_router(router, prefix=...)``.

    Raises:
        ValueError: When there is no gate and ``allow_unauthenticated`` is
            ``False``, when ``max_minutes`` or ``default_minutes`` is not
            positive, or when ``max_minutes`` exceeds the store's TTL.
        TypeError: When ``dependencies`` contains
            :func:`~tempest_fastapi_sdk.api.require_x_token`.
    """
    gate = [_as_route_dependency(item) for item in (dependencies or ())]
    if not gate and not allow_unauthenticated:
        raise ValueError(
            "make_latency_router exposes every route of the service: pass "
            "dependencies=[...] with the service's auth, or "
            "allow_unauthenticated=True for a local run"
        )
    ttl_minutes = store.ttl_seconds // 60
    ceiling = ttl_minutes if max_minutes is None else max_minutes
    if ceiling <= 0 or default_minutes <= 0:
        raise ValueError(
            "max_minutes and default_minutes must be > 0 (a store TTL under "
            "a minute leaves nothing to report)"
        )
    if ceiling > ttl_minutes:
        raise ValueError(
            f"max_minutes={ceiling} exceeds the store TTL ({ttl_minutes} "
            "minutes); older windows are already gone"
        )
    names = None if dependency_names is None else tuple(dependency_names)
    family_prefix = f"{DEPENDENCY_KEY_FAMILY}."
    router = APIRouter(tags=[tag])

    @router.get(path, dependencies=gate, response_model=LatencyReportSchema)
    async def latency_report(
        minutes: int = Query(
            default=min(default_minutes, ceiling),
            ge=1,
            le=ceiling,
            description="How many minutes back the report covers.",
        ),
    ) -> LatencyReportSchema:
        """Report the latency of the last ``minutes``.

        Args:
            minutes (int): Length of the window covered.

        Returns:
            LatencyReportSchema: Routes, dependencies, pool and loop lag.
        """
        end = datetime.now(UTC)
        start = end - timedelta(minutes=minutes)
        request_windows = await store.windows(request_key, start=start, end=end)
        reported = (
            names
            if names is not None
            else [
                key.removeprefix(family_prefix)
                for key in await store.keys(family_prefix)
            ]
        )
        dependency_entries = [
            DependencyLatencySchema.model_validate(
                {
                    "name": name,
                    **_series_fields(
                        await store.summarize(
                            f"{DEPENDENCY_KEY_FAMILY}.{name}", start=start, end=end
                        )
                    ),
                }
            )
            for name in reported
        ]
        return LatencyReportSchema(
            minutes=minutes,
            start=start,
            end=end,
            routes=_routes(request_windows),
            dependencies=dependency_entries,
            pool_wait=_optional_series(
                await store.summarize(POOL_WAIT_KEY, start=start, end=end)
            ),
            pool_hold=_optional_series(
                await store.summarize(POOL_HOLD_KEY, start=start, end=end)
            ),
            loop_lag=_optional_series(
                await store.summarize(loop_lag_key, start=start, end=end)
            ),
        )

    return router


__all__: list[str] = [
    "DEFAULT_LATENCY_REPORT_MINUTES",
    "LOOP_LAG_REPORT_KEY",
    "DependencyLatencySchema",
    "LatencyReportSchema",
    "LatencySeriesSchema",
    "RouteLatencySchema",
    "make_latency_router",
]

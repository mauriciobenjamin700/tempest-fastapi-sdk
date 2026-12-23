"""Ready-made observability pages over the SDK's latency windows.

Four :class:`~tempest_fastapi_sdk.admin.metrics.MetricsArea` factories:
:func:`api_performance_area` and :func:`runtime_area` cover the last
``hours``, :func:`api_history_area` and :func:`resource_history_area` cover a
period chosen on the page. Each reads a
:class:`~tempest_fastapi_sdk.admin.observability.LatencyWindowSource`:

* ``http.request`` as recorded by
  :class:`~tempest_fastapi_sdk.api.LatencyMiddleware`;
* ``pool.wait`` / ``pool.hold`` / ``pool.timeouts`` from
  :class:`~tempest_fastapi_sdk.db.PoolMetrics`;
* ``loop.lag`` from :class:`~tempest_fastapi_sdk.core.LoopLagMonitor`;
* ``dep.<name>`` from
  :class:`~tempest_fastapi_sdk.metrics.DependencyMetrics`.

A card with no measurement says "No data" instead of ``0``. Titles follow the
:class:`~tempest_fastapi_sdk.admin.site.AdminSite` ``locale`` (``"en"`` or
``"pt-BR"``) and days and hours its ``display_timezone``.

A :class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore` keeps windows for
``ttl_seconds`` (1 h by default), and a
:class:`~tempest_fastapi_sdk.metrics.LatencyRollup` deletes from Redis what it
consolidates by default: a service that runs a rollup passes the rollup to
every page, one without it (or one whose rollup runs with
``keep_windows=True``) passes a store whose ``ttl_seconds`` covers the period.

```python
from tempest_fastapi_sdk.admin import (
    AdminSite,
    api_performance_area,
    runtime_area,
)
from tempest_fastapi_sdk.metrics import RedisLatencyStore


def build_site(store: RedisLatencyStore) -> AdminSite:
    return AdminSite(
        locale="pt-BR",
        display_timezone="America/Sao_Paulo",
        metrics_areas=[
            api_performance_area(store),
            runtime_area(store, dependencies=["gateway_a"]),
        ],
    )
```
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any, Final

from pydantic import BaseModel, Field, create_model

from tempest_fastapi_sdk.admin.dashboard import MetricPartition, MetricValue
from tempest_fastapi_sdk.admin.i18n import DEFAULT_ADMIN_LOCALE, AdminLocale
from tempest_fastapi_sdk.admin.metrics import (
    DateRangeFilter,
    MetricsArea,
    Threshold,
)
from tempest_fastapi_sdk.admin.observability import (
    LatencyWindowSource,
    day_steps,
    hour_steps,
    ranking_from_windows,
    series_from_windows,
)
from tempest_fastapi_sdk.admin.series import MetricSeries
from tempest_fastapi_sdk.api.middlewares.latency import DEFAULT_LATENCY_KEY
from tempest_fastapi_sdk.core.loop_lag import DEFAULT_LOOP_LAG_KEY
from tempest_fastapi_sdk.db.pool_metrics import (
    POOL_HOLD_KEY,
    POOL_TIMEOUTS_KEY,
    POOL_WAIT_KEY,
)
from tempest_fastapi_sdk.metrics.dependency import (
    DEPENDENCY_KEY_FAMILY,
    _validate_identifier,
)
from tempest_fastapi_sdk.metrics.latency import (
    LatencySummary,
    LatencyWindow,
    summarize_windows,
)

_Card = MetricValue | MetricSeries | MetricPartition
_Compute = Callable[["_Context", date | None, date | None], Awaitable[dict[str, _Card]]]

_TEXTS: Final[Mapping[AdminLocale, Mapping[str, str]]] = {
    "en": {
        "no_data": "No data",
        "last_hours": "Last {hours} h",
        "period": "In the period",
        "api_performance": "API performance",
        "runtime": "Database and event loop",
        "api_history": "API over time",
        "resource_history": "Resources over time",
        "requests": "Requests",
        "error_rate": "Error rate",
        "p50_ms": "Latency, p50",
        "p95_ms": "Latency, p95",
        "p99_ms": "Latency, p99",
        "requests_per_hour": "Requests per hour",
        "p95_per_hour": "Latency per hour, p95",
        "requests_per_day": "Requests per day",
        "error_rate_per_day": "Error rate per day",
        "p95_per_day": "Latency per day, p95",
        "slowest_routes": "Slowest routes (p95, ms)",
        "busiest_routes": "Busiest routes (requests)",
        "pool_wait_p95_ms": "Pool wait, p95",
        "pool_hold_p95_ms": "Connection held, p95",
        "pool_timeouts": "Pool timeouts",
        "loop_lag_p95_ms": "Event loop lag, p95",
        "loop_lag_max_ms": "Event loop lag, worst",
        "pool_wait_per_hour": "Pool wait per hour, p95",
        "loop_lag_per_hour": "Event loop lag per hour, p95",
        "pool_wait_p95_per_day": "Pool wait per day, p95",
        "pool_hold_p95_per_day": "Connection held per day, p95",
        "pool_timeouts_per_day": "Pool timeouts per day",
        "loop_lag_p95_per_day": "Event loop lag per day, p95",
        "dep_p95_ms": "{name}: latency, p95",
        "dep_error_rate": "{name}: error rate",
        "dep_p95_per_day": "{name}: latency per day, p95",
    },
    "pt-BR": {
        "no_data": "Sem dados",
        "last_hours": "Últimas {hours} h",
        "period": "No período",
        "api_performance": "Desempenho da API",
        "runtime": "Banco e event loop",
        "api_history": "API ao longo do tempo",
        "resource_history": "Recursos ao longo do tempo",
        "requests": "Requisições",
        "error_rate": "Taxa de erro",
        "p50_ms": "Latência, p50",
        "p95_ms": "Latência, p95",
        "p99_ms": "Latência, p99",
        "requests_per_hour": "Requisições por hora",
        "p95_per_hour": "Latência por hora, p95",
        "requests_per_day": "Requisições por dia",
        "error_rate_per_day": "Taxa de erro por dia",
        "p95_per_day": "Latência por dia, p95",
        "slowest_routes": "Rotas mais lentas (p95, ms)",
        "busiest_routes": "Rotas mais usadas (requisições)",
        "pool_wait_p95_ms": "Espera no pool, p95",
        "pool_hold_p95_ms": "Conexão retida, p95",
        "pool_timeouts": "Timeouts do pool",
        "loop_lag_p95_ms": "Atraso do event loop, p95",
        "loop_lag_max_ms": "Atraso do event loop, pior",
        "pool_wait_per_hour": "Espera no pool por hora, p95",
        "loop_lag_per_hour": "Atraso do event loop por hora, p95",
        "pool_wait_p95_per_day": "Espera no pool por dia, p95",
        "pool_hold_p95_per_day": "Conexão retida por dia, p95",
        "pool_timeouts_per_day": "Timeouts do pool por dia",
        "loop_lag_p95_per_day": "Atraso do event loop por dia, p95",
        "dep_p95_ms": "{name}: latência, p95",
        "dep_error_rate": "{name}: taxa de erro",
        "dep_p95_per_day": "{name}: latência por dia, p95",
    },
}

_ERROR_RATE: Final[Threshold] = Threshold(1.0, 5.0, lower_is_better=True)
_API_P95: Final[Threshold] = Threshold(500.0, 1000.0, lower_is_better=True)
_API_P99: Final[Threshold] = Threshold(1000.0, 2500.0, lower_is_better=True)
_POOL_WAIT: Final[Threshold] = Threshold(10.0, 100.0, lower_is_better=True)
_TIMEOUTS: Final[Threshold] = Threshold(0.0, 0.0, lower_is_better=True)
_LOOP_LAG: Final[Threshold] = Threshold(50.0, 100.0, lower_is_better=True)
_DEP_P95: Final[Threshold] = Threshold(500.0, 2000.0, lower_is_better=True)


@dataclass(frozen=True, slots=True)
class _Field:
    """One card of a page.

    Attributes:
        name (str): Schema field name, the key of ``thresholds``.
        title (str): Card label.
        help (str | None): Line under the value.
    """

    name: str
    title: str
    help: str | None = None


@dataclass(frozen=True, slots=True)
class _Context:
    """What a page needs once the site is known.

    Attributes:
        locale (AdminLocale): Language of the texts.
        zone (tzinfo): Panel timezone.
        now (datetime): The current instant, aware.
    """

    locale: AdminLocale
    zone: tzinfo
    now: datetime

    def text(self, key: str, **params: object) -> str:
        """Return a catalog text.

        Args:
            key (str): Catalog key.
            **params (object): Placeholder values.

        Returns:
            str: The formatted text.
        """
        return _TEXTS[self.locale][key].format(**params)

    def missing(self) -> MetricValue:
        """Return the "no data" card value.

        Returns:
            MetricValue: The localized text.
        """
        return MetricValue(self.text("no_data"))

    def number(self, value: float | None, unit: str | None = None) -> MetricValue:
        """Return a number card, or "no data" for ``None``.

        Args:
            value (float | None): The number.
            unit (str | None): Its unit.

        Returns:
            MetricValue: The card value, rounded to one decimal.
        """
        if value is None:
            return self.missing()
        return MetricValue(round(value, 1), unit)


def _error_rate(summary: LatencySummary) -> float | None:
    """Return the percentage of failed observations.

    Args:
        summary (LatencySummary): The summary.

    Returns:
        float | None: ``errors / count * 100``; ``None`` without observations.
    """
    return summary.errors / summary.count * 100.0 if summary.count else None


def _p95(summary: LatencySummary) -> float | None:
    """Return the 95th percentile.

    Args:
        summary (LatencySummary): The summary.

    Returns:
        float | None: The p95; ``None`` without observations.
    """
    return summary.p95_ms


def _count(summary: LatencySummary) -> float:
    """Return the number of observations.

    Args:
        summary (LatencySummary): The summary.

    Returns:
        float: The count.
    """
    return float(summary.count)


def _route(window: LatencyWindow) -> str:
    """Name the route series of an ``http.request`` window.

    Args:
        window (LatencyWindow): The window.

    Returns:
        str: ``"<method> <route>"``, or the key when it has no such labels.
    """
    name = " ".join(
        part
        for part in (window.labels.get("method"), window.labels.get("route"))
        if part
    )
    return name or window.key


def _area(
    *,
    title_key: str,
    slug: str,
    title: str | None,
    locale: AdminLocale | None,
    thresholds: Mapping[str, Threshold],
    overrides: Mapping[str, Threshold] | None,
    date_range: DateRangeFilter | None,
    clock: Callable[[], datetime] | None,
    fields: Callable[[_Context], list[_Field]],
    compute: Callable[
        [_Context, date | None, date | None], Awaitable[dict[str, _Card]]
    ],
) -> MetricsArea:
    """Build an area that the site can rebuild in its own language and zone.

    Args:
        title_key (str): Catalog key of the title.
        slug (str): URL segment, the same in every language.
        title (str | None): Title override.
        locale (AdminLocale | None): Language override.
        thresholds (Mapping[str, Threshold]): The page's default bands.
        overrides (Mapping[str, Threshold] | None): Bands that replace them.
        date_range (DateRangeFilter | None): Period filter of history pages.
        clock (Callable[[], datetime] | None): The current instant.
        fields (Callable[[_Context], list[_Field]]): The page's cards.
        compute (_Compute): Their values.

    Returns:
        MetricsArea: The page, in ``locale`` (``"en"`` when unset) and UTC.
    """

    def build(site_locale: AdminLocale, zone: tzinfo | None) -> MetricsArea:
        """Build the page for one locale and zone.

        Args:
            site_locale (AdminLocale): The site language.
            zone (tzinfo | None): The site timezone; ``None`` is UTC.

        Returns:
            MetricsArea: The page.
        """

        def context() -> _Context:
            """Return the context of one request.

            Returns:
                _Context: Language, zone and current instant.
            """
            now = datetime.now(UTC) if clock is None else clock()
            return _Context(locale or site_locale, zone or UTC, now)

        static = context()
        cards = fields(static)
        definitions: dict[str, Any] = {
            card.name: (_Card, Field(title=card.title, description=card.help))
            for card in cards
        }
        schema: type[BaseModel] = create_model(
            f"Observability{slug.title().replace('-', '')}Schema", **definitions
        )

        class Service:
            """Collects the page's cards."""

            async def collect(
                self, start: date | None = None, end: date | None = None
            ) -> BaseModel:
                """Read the source and compute every card.

                Args:
                    start (date | None): First day, on history pages.
                    end (date | None): Last day, on history pages.

                Returns:
                    BaseModel: An instance of the page schema.
                """
                return schema(**await compute(context(), start, end))

        return MetricsArea(
            title or static.text(title_key),
            schema,
            provider=lambda _session: Service(),
            method="collect",
            thresholds={**thresholds, **(overrides or {})},
            date_range=date_range,
            slug=slug,
        )

    return replace(build(locale or DEFAULT_ADMIN_LOCALE, None), bind=build)


async def _last_hours(
    source: LatencyWindowSource, key: str, steps: Sequence[datetime], now: datetime
) -> list[LatencyWindow]:
    """Read a key from the first hour step up to now.

    Args:
        source (LatencyWindowSource): Where the windows are.
        key (str): Metric key.
        steps (Sequence[datetime]): The hour steps.
        now (datetime): The end of the range.

    Returns:
        list[LatencyWindow]: Windows starting inside the steps.
    """
    found = await source.windows(key, start=steps[0], end=now + timedelta(seconds=1))
    return [window for window in found if window.start >= steps[0]]


async def _in_period(
    source: LatencyWindowSource,
    key: str,
    start: date,
    end: date,
    zone: tzinfo,
) -> list[LatencyWindow]:
    """Read a key for whole days of the panel timezone.

    Args:
        source (LatencyWindowSource): Where the windows are.
        key (str): Metric key.
        start (date): First day.
        end (date): Last day, included.
        zone (tzinfo): The panel timezone.

    Returns:
        list[LatencyWindow]: Windows starting on those local days.
    """
    low = datetime.combine(start, time(), zone).astimezone(UTC)
    high = datetime.combine(end + timedelta(days=1), time(), zone).astimezone(UTC)
    found = await source.windows(key, start=low, end=high)
    return [window for window in found if low <= window.start < high]


def _dependency_names(dependencies: Sequence[str]) -> tuple[str, ...]:
    """Validate the dependency names.

    Args:
        dependencies (Sequence[str]): Names given to ``DependencyMetrics``.

    Returns:
        tuple[str, ...]: The names.

    Raises:
        ValueError: When a name is not a logical name.
    """
    return tuple(_validate_identifier(name, "dependency") for name in dependencies)


def _require_positive(**values: int) -> None:
    """Refuse a count below 1 when the page is built, not on each request.

    Args:
        **values (int): Parameter name to value.

    Raises:
        ValueError: When a value is below 1.
    """
    for name, value in values.items():
        if value < 1:
            raise ValueError(f"{name} must be >= 1, got {value}")


def api_performance_area(
    source: LatencyWindowSource,
    *,
    key: str = DEFAULT_LATENCY_KEY,
    hours: int = 24,
    top: int = 10,
    thresholds: Mapping[str, Threshold] | None = None,
    title: str | None = None,
    slug: str = "api-performance",
    locale: AdminLocale | None = None,
    clock: Callable[[], datetime] | None = None,
) -> MetricsArea:
    """Return the API performance page of the last ``hours``.

    Fields, which ``thresholds`` name: ``requests``, ``error_rate``,
    ``p50_ms``, ``p95_ms``, ``p99_ms``, ``requests_per_hour``,
    ``p95_per_hour``, ``slowest_routes``, ``busiest_routes``.

    Args:
        source (LatencyWindowSource): A store or a rollup.
        key (str): Key of the request windows.
        hours (int): Hours shown, the current one included.
        top (int): Routes in each ranking.
        thresholds (Mapping[str, Threshold] | None): Bands that replace the
            defaults (error rate 1/5 %, p95 500/1000 ms, p99 1000/2500 ms).
        title (str | None): Page title; the catalog one when unset.
        slug (str): URL segment; change it to mount the page twice.
        locale (AdminLocale | None): Language; the site's when unset.
        clock (Callable[[], datetime] | None): Current instant, aware.

    Returns:
        MetricsArea: The page, at ``/metrics/<slug>``.

    Raises:
        ValueError: When ``hours`` or ``top`` is below 1, ``slug`` is invalid
            or ``thresholds`` names a field the page does not have.
    """
    _require_positive(hours=hours, top=top)

    def fields(ctx: _Context) -> list[_Field]:
        """Declare the cards.

        Args:
            ctx (_Context): Language and zone.

        Returns:
            list[_Field]: The cards.
        """
        window = ctx.text("last_hours", hours=hours)
        names = [
            "requests",
            "error_rate",
            "p50_ms",
            "p95_ms",
            "p99_ms",
            "requests_per_hour",
            "p95_per_hour",
            "slowest_routes",
            "busiest_routes",
        ]
        return [_Field(name, ctx.text(name), window) for name in names]

    async def compute(
        ctx: _Context, start: date | None, end: date | None
    ) -> dict[str, _Card]:
        """Compute the cards.

        Args:
            ctx (_Context): Language, zone and instant.
            start (date | None): Unused.
            end (date | None): Unused.

        Returns:
            dict[str, _Card]: Field name to value.
        """
        steps = hour_steps(ctx.now, hours, ctx.zone)
        windows = await _last_hours(source, key, steps, ctx.now)
        summary = summarize_windows(windows)
        if not summary.count:
            return {field.name: ctx.missing() for field in fields(ctx)}
        return {
            "requests": ctx.number(summary.count),
            "error_rate": ctx.number(_error_rate(summary), "%"),
            "p50_ms": ctx.number(summary.p50_ms, "ms"),
            "p95_ms": ctx.number(summary.p95_ms, "ms"),
            "p99_ms": ctx.number(summary.p99_ms, "ms"),
            "requests_per_hour": series_from_windows(
                windows, steps, _count, ctx.zone, show_total=True
            ),
            "p95_per_hour": series_from_windows(
                windows, steps, _p95, ctx.zone, kind="line", unit="ms"
            ),
            "slowest_routes": ranking_from_windows(windows, _p95, _route, limit=top),
            "busiest_routes": ranking_from_windows(windows, _count, _route, limit=top),
        }

    return _area(
        title_key="api_performance",
        slug=slug,
        title=title,
        locale=locale,
        thresholds={"error_rate": _ERROR_RATE, "p95_ms": _API_P95, "p99_ms": _API_P99},
        overrides=thresholds,
        date_range=None,
        clock=clock,
        fields=fields,
        compute=compute,
    )


def runtime_area(
    source: LatencyWindowSource,
    *,
    dependencies: Sequence[str] = (),
    hours: int = 24,
    thresholds: Mapping[str, Threshold] | None = None,
    title: str | None = None,
    slug: str = "runtime",
    locale: AdminLocale | None = None,
    clock: Callable[[], datetime] | None = None,
) -> MetricsArea:
    """Return the database, event loop and dependency page of the last ``hours``.

    Fields, which ``thresholds`` name: ``pool_wait_p95_ms``,
    ``pool_hold_p95_ms``, ``pool_timeouts``, ``loop_lag_p95_ms``,
    ``loop_lag_max_ms``, ``pool_wait_per_hour``, ``loop_lag_per_hour`` and,
    per dependency, ``dep_<name>_p95_ms`` and ``dep_<name>_error_rate``.
    ``pool_timeouts`` is ``0`` only when ``pool.wait`` was measured.

    Args:
        source (LatencyWindowSource): A store or a rollup.
        dependencies (Sequence[str]): Names given to ``DependencyMetrics``.
        hours (int): Hours shown, the current one included.
        thresholds (Mapping[str, Threshold] | None): Bands that replace the
            defaults (pool wait 10/100 ms, no pool timeout, loop lag
            50/100 ms, dependency p95 500/2000 ms and error rate 1/5 %).
        title (str | None): Page title; the catalog one when unset.
        slug (str): URL segment; change it to mount the page twice.
        locale (AdminLocale | None): Language; the site's when unset.
        clock (Callable[[], datetime] | None): Current instant, aware.

    Returns:
        MetricsArea: The page, at ``/metrics/<slug>``.

    Raises:
        ValueError: When ``hours`` is below 1, a dependency name is not a
            logical name, ``slug`` is invalid or ``thresholds`` names a field
            the page does not have.
    """
    _require_positive(hours=hours)
    names = _dependency_names(dependencies)

    def fields(ctx: _Context) -> list[_Field]:
        """Declare the cards.

        Args:
            ctx (_Context): Language and zone.

        Returns:
            list[_Field]: The cards.
        """
        window = ctx.text("last_hours", hours=hours)
        cards = [
            _Field(name, ctx.text(name), window)
            for name in (
                "pool_wait_p95_ms",
                "pool_hold_p95_ms",
                "pool_timeouts",
                "loop_lag_p95_ms",
                "loop_lag_max_ms",
                "pool_wait_per_hour",
                "loop_lag_per_hour",
            )
        ]
        for name in names:
            for suffix in ("p95_ms", "error_rate"):
                cards.append(
                    _Field(
                        f"dep_{name}_{suffix}",
                        ctx.text(f"dep_{suffix}", name=name),
                        window,
                    )
                )
        return cards

    async def compute(
        ctx: _Context, start: date | None, end: date | None
    ) -> dict[str, _Card]:
        """Compute the cards.

        Args:
            ctx (_Context): Language, zone and instant.
            start (date | None): Unused.
            end (date | None): Unused.

        Returns:
            dict[str, _Card]: Field name to value.
        """
        steps = hour_steps(ctx.now, hours, ctx.zone)
        wait = await _last_hours(source, POOL_WAIT_KEY, steps, ctx.now)
        hold = await _last_hours(source, POOL_HOLD_KEY, steps, ctx.now)
        lag = await _last_hours(source, DEFAULT_LOOP_LAG_KEY, steps, ctx.now)
        wait_summary = summarize_windows(wait)
        lag_summary = summarize_windows(lag)
        values: dict[str, _Card] = {
            "pool_wait_p95_ms": ctx.number(wait_summary.p95_ms, "ms"),
            "pool_hold_p95_ms": ctx.number(summarize_windows(hold).p95_ms, "ms"),
            "pool_timeouts": ctx.missing(),
            "loop_lag_p95_ms": ctx.number(lag_summary.p95_ms, "ms"),
            "loop_lag_max_ms": ctx.number(lag_summary.max_ms, "ms"),
            "pool_wait_per_hour": ctx.missing(),
            "loop_lag_per_hour": ctx.missing(),
        }
        if wait:
            timeouts = await _last_hours(source, POOL_TIMEOUTS_KEY, steps, ctx.now)
            values["pool_timeouts"] = ctx.number(summarize_windows(timeouts).count)
            values["pool_wait_per_hour"] = series_from_windows(
                wait, steps, _p95, ctx.zone, unit="ms"
            )
        if lag:
            values["loop_lag_per_hour"] = series_from_windows(
                lag, steps, _p95, ctx.zone, unit="ms"
            )
        for name in names:
            summary = summarize_windows(
                await _last_hours(
                    source, f"{DEPENDENCY_KEY_FAMILY}.{name}", steps, ctx.now
                )
            )
            values[f"dep_{name}_p95_ms"] = ctx.number(summary.p95_ms, "ms")
            values[f"dep_{name}_error_rate"] = ctx.number(_error_rate(summary), "%")
        return values

    defaults: dict[str, Threshold] = {
        "pool_wait_p95_ms": _POOL_WAIT,
        "pool_timeouts": _TIMEOUTS,
        "loop_lag_p95_ms": _LOOP_LAG,
    }
    for name in names:
        defaults[f"dep_{name}_p95_ms"] = _DEP_P95
        defaults[f"dep_{name}_error_rate"] = _ERROR_RATE
    return _area(
        title_key="runtime",
        slug=slug,
        title=title,
        locale=locale,
        thresholds=defaults,
        overrides=thresholds,
        date_range=None,
        clock=clock,
        fields=fields,
        compute=compute,
    )


def _history_period(
    ctx: _Context, start: date | None, end: date | None, default_days: int
) -> tuple[date, date]:
    """Return the period of a history page.

    Args:
        ctx (_Context): Zone and instant.
        start (date | None): Chosen first day.
        end (date | None): Chosen last day.
        default_days (int): Length used when the caller passes no period.

    Returns:
        tuple[date, date]: First and last day.
    """
    last = end or ctx.now.astimezone(ctx.zone).date()
    return start or last - timedelta(days=default_days - 1), last


def api_history_area(
    source: LatencyWindowSource,
    *,
    key: str = DEFAULT_LATENCY_KEY,
    default_days: int = 7,
    max_days: int = 90,
    top: int = 10,
    thresholds: Mapping[str, Threshold] | None = None,
    title: str | None = None,
    slug: str = "api-history",
    locale: AdminLocale | None = None,
    clock: Callable[[], datetime] | None = None,
) -> MetricsArea:
    """Return the API page over a period, one bar per day.

    Fields, which ``thresholds`` name: ``requests``, ``error_rate``,
    ``p95_ms``, ``p99_ms``, ``requests_per_day``, ``error_rate_per_day``,
    ``p95_per_day``, ``slowest_routes``.

    Args:
        source (LatencyWindowSource): Usually a ``LatencyRollup``; a store
            only reaches as far as its TTL.
        key (str): Key of the request windows.
        default_days (int): Days shown on first open.
        max_days (int): Longest period accepted.
        top (int): Routes in the ranking.
        thresholds (Mapping[str, Threshold] | None): Bands that replace the
            defaults (error rate 1/5 %, p95 500/1000 ms, p99 1000/2500 ms).
        title (str | None): Page title; the catalog one when unset.
        slug (str): URL segment; change it to mount the page twice.
        locale (AdminLocale | None): Language; the site's when unset.
        clock (Callable[[], datetime] | None): Current instant, aware.

    Returns:
        MetricsArea: The page, at ``/metrics/<slug>``.

    Raises:
        ValueError: When ``top`` is below 1, the days are out of range,
            ``slug`` is invalid or ``thresholds`` names an unknown field.
    """
    _require_positive(top=top)

    def fields(ctx: _Context) -> list[_Field]:
        """Declare the cards.

        Args:
            ctx (_Context): Language and zone.

        Returns:
            list[_Field]: The cards.
        """
        period = ctx.text("period")
        names = [
            "requests",
            "error_rate",
            "p95_ms",
            "p99_ms",
            "requests_per_day",
            "error_rate_per_day",
            "p95_per_day",
            "slowest_routes",
        ]
        return [_Field(name, ctx.text(name), period) for name in names]

    async def compute(
        ctx: _Context, start: date | None, end: date | None
    ) -> dict[str, _Card]:
        """Compute the cards.

        Args:
            ctx (_Context): Language, zone and instant.
            start (date | None): First day.
            end (date | None): Last day.

        Returns:
            dict[str, _Card]: Field name to value.
        """
        first, last = _history_period(ctx, start, end, default_days)
        windows = await _in_period(source, key, first, last, ctx.zone)
        summary = summarize_windows(windows)
        if not summary.count:
            return {field.name: ctx.missing() for field in fields(ctx)}
        days = day_steps(first, last)
        return {
            "requests": ctx.number(summary.count),
            "error_rate": ctx.number(_error_rate(summary), "%"),
            "p95_ms": ctx.number(summary.p95_ms, "ms"),
            "p99_ms": ctx.number(summary.p99_ms, "ms"),
            "requests_per_day": series_from_windows(
                windows, days, _count, ctx.zone, show_total=True
            ),
            "error_rate_per_day": series_from_windows(
                windows, days, _error_rate, ctx.zone, unit="%"
            ),
            "p95_per_day": series_from_windows(
                windows, days, _p95, ctx.zone, kind="line", unit="ms"
            ),
            "slowest_routes": ranking_from_windows(windows, _p95, _route, limit=top),
        }

    return _area(
        title_key="api_history",
        slug=slug,
        title=title,
        locale=locale,
        thresholds={"error_rate": _ERROR_RATE, "p95_ms": _API_P95, "p99_ms": _API_P99},
        overrides=thresholds,
        date_range=DateRangeFilter(default_days=default_days, max_days=max_days),
        clock=clock,
        fields=fields,
        compute=compute,
    )


def resource_history_area(
    source: LatencyWindowSource,
    *,
    dependencies: Sequence[str] = (),
    default_days: int = 7,
    max_days: int = 90,
    title: str | None = None,
    slug: str = "resource-history",
    locale: AdminLocale | None = None,
    clock: Callable[[], datetime] | None = None,
) -> MetricsArea:
    """Return the database, event loop and dependency page over a period.

    One bar per day: ``pool_wait_p95_per_day``, ``pool_hold_p95_per_day``,
    ``pool_timeouts_per_day`` (only when ``pool.wait`` was measured),
    ``loop_lag_p95_per_day`` and, per dependency, ``dep_<name>_p95_per_day``.
    The charts have no thresholds.

    Args:
        source (LatencyWindowSource): Usually a ``LatencyRollup``.
        dependencies (Sequence[str]): Names given to ``DependencyMetrics``.
        default_days (int): Days shown on first open.
        max_days (int): Longest period accepted.
        title (str | None): Page title; the catalog one when unset.
        slug (str): URL segment; change it to mount the page twice.
        locale (AdminLocale | None): Language; the site's when unset.
        clock (Callable[[], datetime] | None): Current instant, aware.

    Returns:
        MetricsArea: The page, at ``/metrics/<slug>``.

    Raises:
        ValueError: When a dependency name is not a logical name, the days are
            out of range or ``slug`` is invalid.
    """
    names = _dependency_names(dependencies)
    series: list[tuple[str, str]] = [
        ("pool_wait_p95_per_day", POOL_WAIT_KEY),
        ("pool_hold_p95_per_day", POOL_HOLD_KEY),
        ("loop_lag_p95_per_day", DEFAULT_LOOP_LAG_KEY),
        *(
            (f"dep_{name}_p95_per_day", f"{DEPENDENCY_KEY_FAMILY}.{name}")
            for name in names
        ),
    ]

    def fields(ctx: _Context) -> list[_Field]:
        """Declare the cards.

        Args:
            ctx (_Context): Language and zone.

        Returns:
            list[_Field]: The cards.
        """
        period = ctx.text("period")
        cards = [
            _Field(name, ctx.text(name), period)
            for name in (
                "pool_wait_p95_per_day",
                "pool_hold_p95_per_day",
                "pool_timeouts_per_day",
                "loop_lag_p95_per_day",
            )
        ]
        cards.extend(
            _Field(
                f"dep_{name}_p95_per_day",
                ctx.text("dep_p95_per_day", name=name),
                period,
            )
            for name in names
        )
        return cards

    async def compute(
        ctx: _Context, start: date | None, end: date | None
    ) -> dict[str, _Card]:
        """Compute the cards.

        Args:
            ctx (_Context): Language, zone and instant.
            start (date | None): First day.
            end (date | None): Last day.

        Returns:
            dict[str, _Card]: Field name to value.
        """
        first, last = _history_period(ctx, start, end, default_days)
        days = day_steps(first, last)
        values: dict[str, _Card] = {"pool_timeouts_per_day": ctx.missing()}
        for name, key in series:
            windows = await _in_period(source, key, first, last, ctx.zone)
            values[name] = (
                series_from_windows(windows, days, _p95, ctx.zone, unit="ms")
                if windows
                else ctx.missing()
            )
            if key == POOL_WAIT_KEY and windows:
                timeouts = await _in_period(
                    source, POOL_TIMEOUTS_KEY, first, last, ctx.zone
                )
                values["pool_timeouts_per_day"] = series_from_windows(
                    timeouts, days, _count, ctx.zone, show_total=True
                )
        return values

    return _area(
        title_key="resource_history",
        slug=slug,
        title=title,
        locale=locale,
        thresholds={},
        overrides=None,
        date_range=DateRangeFilter(default_days=default_days, max_days=max_days),
        clock=clock,
        fields=fields,
        compute=compute,
    )


__all__: list[str] = [
    "api_history_area",
    "api_performance_area",
    "resource_history_area",
    "runtime_area",
]

"""A ready-made page that ranks the background tasks of the last hours.

:func:`task_performance_area` reads the keys
:class:`~tempest_fastapi_sdk.tasks.TaskMetrics` records into a sink, one per
task (``"tasks.<task>"``) plus the queue wait (``"tasks.wait_ms"``, label
``task``), and finds the task names with ``source.keys("tasks.")``: a task
that starts running shows up without touching the page. The source is a
:class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore` or a
:class:`~tempest_fastapi_sdk.metrics.LatencyRollup` (anything that is a
:class:`~tempest_fastapi_sdk.admin.observability.KeyedLatencyWindowSource`).

```python
from tempest_fastapi_sdk.admin import AdminSite, task_performance_area
from tempest_fastapi_sdk.metrics import RedisLatencyStore


def build_site(store: RedisLatencyStore) -> AdminSite:
    return AdminSite(metrics_areas=[task_performance_area(store)])
```
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date, datetime
from typing import Final

from tempest_fastapi_sdk.admin.dashboard import MetricValue
from tempest_fastapi_sdk.admin.i18n import AdminLocale
from tempest_fastapi_sdk.admin.metrics import MetricsArea, Threshold
from tempest_fastapi_sdk.admin.observability import (
    KeyedLatencyWindowSource,
    hour_steps,
    ranking_from_windows,
    series_from_windows,
)
from tempest_fastapi_sdk.admin.observability_areas import (
    _ERROR_RATE,
    _area,
    _Card,
    _Context,
    _count,
    _error_rate,
    _Field,
    _last_hours,
    _p95,
    _require_positive,
)
from tempest_fastapi_sdk.metrics.latency import (
    LatencySummary,
    LatencyWindow,
    summarize_windows,
)

TASK_WAIT_KEY_NAME: Final[str] = "wait_ms"
"""Name after the namespace of the queue wait ``TaskMetrics`` records."""

TASK_SCHEDULE_DELAY_KEY_NAME: Final[str] = "schedule_delay_ms"
"""Name after the namespace of the scheduler delay ``TaskMetrics`` records."""

_LAG_NAMES: Final[frozenset[str]] = frozenset(
    {TASK_WAIT_KEY_NAME, TASK_SCHEDULE_DELAY_KEY_NAME}
)

_FIELDS: Final[tuple[str, ...]] = (
    "runs",
    "error_rate",
    "runs_per_hour",
    "slowest_tasks",
    "busiest_tasks",
    "failing_tasks",
    "longest_waits",
)


def _failures(summary: LatencySummary) -> float | None:
    """Return the failed runs, leaving a task without failure out of a ranking.

    Args:
        summary (LatencySummary): The summary of one task.

    Returns:
        float | None: The failed runs; ``None`` when there is none.
    """
    return float(summary.errors) if summary.errors else None


def _task_label(window: LatencyWindow) -> str:
    """Name the task series of a wait window.

    Args:
        window (LatencyWindow): A window of ``<namespace>.wait_ms``.

    Returns:
        str: Its ``task`` label, or the key when it has none.
    """
    return window.labels.get("task") or window.key


def task_performance_area(
    source: KeyedLatencyWindowSource,
    *,
    namespace: str = "tasks",
    hours: int = 24,
    top: int = 10,
    thresholds: Mapping[str, Threshold] | None = None,
    title: str | None = None,
    slug: str = "task-performance",
    locale: AdminLocale | None = None,
    clock: Callable[[], datetime] | None = None,
) -> MetricsArea:
    """Return the background task page of the last ``hours``.

    Every key ``"<namespace>.<task>"`` that ``source.keys`` lists is one
    task, except ``"<namespace>.wait_ms"`` and
    ``"<namespace>.schedule_delay_ms"``, which ``TaskMetrics`` uses for the
    queue wait and the scheduler delay (a task named like them is not
    ranked). Each request reads every task key, so the cost grows with the
    number of task names.

    Fields, which ``thresholds`` name: ``runs``, ``error_rate``,
    ``runs_per_hour``, ``slowest_tasks`` (p95), ``busiest_tasks`` (runs),
    ``failing_tasks`` (failed runs, "No failures" when there is none) and
    ``longest_waits`` (p95 of the queue wait, which needs
    ``TaskMetrics(measure_wait=True)``).

    Args:
        source (KeyedLatencyWindowSource): A store or a rollup.
        namespace (str): ``TaskMetrics(namespace=)``, the family of the keys.
        hours (int): Hours shown, the current one included.
        top (int): Tasks in each ranking.
        thresholds (Mapping[str, Threshold] | None): Bands that replace the
            default (error rate 1/5 %).
        title (str | None): Page title; the catalog one when unset.
        slug (str): URL segment; change it to mount the page twice.
        locale (AdminLocale | None): Language; the site's when unset.
        clock (Callable[[], datetime] | None): Current instant, aware.

    Returns:
        MetricsArea: The page, at ``/metrics/<slug>``.

    Raises:
        ValueError: When ``hours`` or ``top`` is below 1, ``namespace`` is
            empty, ``slug`` is invalid or ``thresholds`` names a field the
            page does not have.
    """
    _require_positive(hours=hours, top=top)
    if not namespace:
        raise ValueError("namespace must not be empty")
    prefix = f"{namespace}."

    def fields(ctx: _Context) -> list[_Field]:
        """Declare the cards.

        Args:
            ctx (_Context): Language and zone.

        Returns:
            list[_Field]: The cards.
        """
        window = ctx.text("last_hours", hours=hours)
        return [_Field(name, ctx.text(name), window) for name in _FIELDS]

    def task_name(window: LatencyWindow) -> str:
        """Name the task of a run window.

        Args:
            window (LatencyWindow): A window of ``<namespace>.<task>``.

        Returns:
            str: The task name, the key without the namespace.
        """
        return window.key.removeprefix(prefix)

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
        runs: list[LatencyWindow] = []
        for key in await source.keys(prefix):
            if key.removeprefix(prefix) not in _LAG_NAMES:
                runs.extend(await _last_hours(source, key, steps, ctx.now))
        waits = await _last_hours(
            source, f"{prefix}{TASK_WAIT_KEY_NAME}", steps, ctx.now
        )
        values: dict[str, _Card] = {name: ctx.missing() for name in _FIELDS}
        if waits:
            values["longest_waits"] = ranking_from_windows(
                waits, _p95, _task_label, limit=top
            )
        summary = summarize_windows(runs)
        if not summary.count:
            return values
        failing = ranking_from_windows(runs, _failures, task_name, limit=top)
        values.update(
            {
                "runs": ctx.number(summary.count),
                "error_rate": ctx.number(_error_rate(summary), "%"),
                "runs_per_hour": series_from_windows(
                    runs, steps, _count, ctx.zone, show_total=True
                ),
                "slowest_tasks": ranking_from_windows(runs, _p95, task_name, limit=top),
                "busiest_tasks": ranking_from_windows(
                    runs, _count, task_name, limit=top
                ),
                "failing_tasks": (
                    failing
                    if failing.segments
                    else MetricValue(ctx.text("no_failures"))
                ),
            }
        )
        return values

    return _area(
        title_key="task_performance",
        slug=slug,
        title=title,
        locale=locale,
        thresholds={"error_rate": _ERROR_RATE},
        overrides=thresholds,
        date_range=None,
        clock=clock,
        fields=fields,
        compute=compute,
    )


__all__: list[str] = [
    "TASK_SCHEDULE_DELAY_KEY_NAME",
    "TASK_WAIT_KEY_NAME",
    "task_performance_area",
]

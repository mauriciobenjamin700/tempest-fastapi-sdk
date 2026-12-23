"""Turn latency windows into the cards of an indicator area.

The pieces behind the ready-made pages of
:mod:`~tempest_fastapi_sdk.admin.observability_areas`, for who builds a page
of their own: a :class:`LatencyWindowSource` is anything that lists
:class:`~tempest_fastapi_sdk.metrics.LatencyWindow` objects (the SDK's
:class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore` and
:class:`~tempest_fastapi_sdk.metrics.LatencyRollup` do),
:func:`series_from_windows` draws them per hour or per day in the panel's
timezone, and :func:`ranking_from_windows` lists the largest series. A
:class:`KeyedLatencyWindowSource` also lists its keys by prefix, for a page
over series whose names it does not know.

```python
from datetime import UTC, datetime, timedelta, tzinfo

from tempest_fastapi_sdk.admin import (
    LatencyWindowSource,
    MetricSeries,
    hour_steps,
    series_from_windows,
)


async def requests_per_hour(
    source: LatencyWindowSource, tz: tzinfo
) -> MetricSeries:
    now: datetime = datetime.now(UTC)
    windows = await source.windows(
        "http.request", start=now - timedelta(hours=24), end=now
    )
    return series_from_windows(
        windows, hour_steps(now, 24, tz), lambda s: float(s.count), tz
    )
```
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Protocol, runtime_checkable

from tempest_fastapi_sdk.admin.dashboard import MetricPartition
from tempest_fastapi_sdk.admin.series import MetricSeries, MetricSeriesKind
from tempest_fastapi_sdk.metrics.latency import (
    LatencySummary,
    LatencyWindow,
    summarize_windows,
)


@runtime_checkable
class LatencyWindowSource(Protocol):
    """Anything that lists the latency windows of a metric key."""

    async def windows(
        self,
        key: str,
        /,
        *,
        start: datetime,
        end: datetime,
        labels: Mapping[str, str] | None = None,
    ) -> list[LatencyWindow]:
        """List the windows of ``key`` that start in ``[start, end)``.

        Args:
            key (str): The metric key.
            start (datetime): Range start, timezone-aware.
            end (datetime): Range end (exclusive), timezone-aware.
            labels (Mapping[str, str] | None): Pairs every series must carry.

        Returns:
            list[LatencyWindow]: The windows; empty when nothing matches.
        """
        ...


@runtime_checkable
class KeyedLatencyWindowSource(LatencyWindowSource, Protocol):
    """A :class:`LatencyWindowSource` that also lists its keys by prefix.

    What a page needs to show series it does not know the names of, such as
    every ``tasks.<name>`` job. :class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore`
    and :class:`~tempest_fastapi_sdk.metrics.LatencyRollup` both implement it.
    """

    async def keys(self, prefix: str = "") -> list[str]:
        """List the keys that hold windows and start with ``prefix``.

        Args:
            prefix (str): Plain-text prefix (``"tasks."``); ``""`` lists all.

        Returns:
            list[str]: The keys, sorted; empty when none matches.
        """
        ...


def hour_steps(now: datetime, hours: int, tz: tzinfo | None = None) -> list[datetime]:
    """Return the start of the last ``hours`` hours, the current one included.

    Args:
        now (datetime): The reference instant, timezone-aware.
        hours (int): How many hours; at least 1.
        tz (tzinfo | None): The panel timezone; ``None`` is UTC.

    Returns:
        list[datetime]: Oldest first, each the start of a full hour of the
        zone. The hour repeated when daylight saving ends appears twice.

    Raises:
        ValueError: When ``hours`` is below 1 or ``now`` is naive.
    """
    if hours < 1:
        raise ValueError(f"hours must be >= 1, got {hours}")
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    zone = tz or UTC
    current = _hour_of(now, zone)
    return [
        (current - timedelta(hours=offset)).astimezone(zone)
        for offset in range(hours - 1, -1, -1)
    ]


def day_steps(start: date, end: date) -> list[date]:
    """Return every day from ``start`` to ``end``, both included.

    Args:
        start (date): The first day.
        end (date): The last day.

    Returns:
        list[date]: Oldest first; empty when ``end`` is before ``start``.
    """
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def _hour_of(moment: datetime, zone: tzinfo) -> datetime:
    """Return the UTC instant at which the local hour of ``moment`` began.

    Args:
        moment (datetime): An aware instant.
        zone (tzinfo): The zone whose hours are meant.

    Returns:
        datetime: The start of that hour, in UTC.
    """
    local = moment.astimezone(zone)
    elapsed = timedelta(
        minutes=local.minute, seconds=local.second, microseconds=local.microsecond
    )
    return moment.astimezone(UTC) - elapsed


def series_from_windows(
    windows: Iterable[LatencyWindow],
    steps: Sequence[date],
    read: Callable[[LatencySummary], float | None],
    tz: tzinfo | None = None,
    *,
    kind: MetricSeriesKind = "bar",
    unit: str | None = None,
    show_total: bool = False,
    show_average: bool = False,
) -> MetricSeries:
    """Build one point per step, in the panel timezone, zero where nothing ran.

    A step that is a :class:`datetime.datetime` is one hour (see
    :func:`hour_steps`), labelled ``"14h"``; a plain :class:`datetime.date`
    is one day of the zone (see :func:`day_steps`). Unlike
    :meth:`~tempest_fastapi_sdk.metrics.LatencyRollup.series`, which aligns
    steps to the epoch in UTC and leaves the empty ones out, the days here are
    the panel's days and every step is drawn.

    A window belongs to the step its start falls in, so windows longer than a
    step (a daily rollup read in a zone other than UTC) are not split.
    Windows outside the steps are ignored.

    Args:
        windows (Iterable[LatencyWindow]): The windows.
        steps (Sequence[date]): The steps, oldest first, all days or all
            hours.
        read (Callable[[LatencySummary], float | None]): The number of one
            step's summary, rounded to one decimal; ``None`` (an empty
            summary has no percentile) becomes ``0``.
        tz (tzinfo | None): The panel timezone; ``None`` is UTC.
        kind (MetricSeriesKind): ``"bar"`` (default) or ``"line"``.
        unit (str | None): Unit of the values.
        show_total (bool): Whether the card heads with the sum.
        show_average (bool): Whether the card heads with the mean.

    Returns:
        MetricSeries: One point per step.
    """
    zone = tz or UTC
    hourly = bool(steps) and isinstance(steps[0], datetime)
    grouped: dict[date, list[LatencyWindow]] = {}
    for window in windows:
        slot: date = (
            _hour_of(window.start, zone)
            if hourly
            else window.start.astimezone(zone).date()
        )
        grouped.setdefault(slot, []).append(window)
    points: list[tuple[str | date, float]] = []
    for step in steps:
        key: date = step
        label: str | date = step
        if isinstance(step, datetime):
            key = _hour_of(step, zone)
            label = f"{step.astimezone(zone):%H}h"
        value = read(summarize_windows(grouped.get(key, [])))
        points.append((label, 0.0 if value is None else round(float(value), 1)))
    return MetricSeries(
        points,
        kind=kind,
        unit=unit,
        show_total=show_total,
        show_average=show_average,
    )


def ranking_from_windows(
    windows: Iterable[LatencyWindow],
    read: Callable[[LatencySummary], float | None],
    name: Callable[[LatencyWindow], str],
    *,
    limit: int = 10,
) -> MetricPartition:
    """Return the ``limit`` series with the largest numbers.

    Args:
        windows (Iterable[LatencyWindow]): The windows.
        read (Callable[[LatencySummary], float | None]): The number of one
            series; a series that reads ``None`` is left out.
        name (Callable[[LatencyWindow], str]): The series a window belongs
            to, such as ``lambda w: w.labels["route"]``.
        limit (int): Most series returned.

    Returns:
        MetricPartition: ``(name, value)`` segments, largest first; ties by
        name. The card draws each bar as its share of the listed values.

    Raises:
        ValueError: When ``limit`` is below 1.
    """
    if limit < 1:
        raise ValueError(f"limit must be >= 1, got {limit}")
    grouped: dict[str, list[LatencyWindow]] = {}
    for window in windows:
        grouped.setdefault(name(window), []).append(window)
    values: list[tuple[str, float]] = []
    for label, members in grouped.items():
        value = read(summarize_windows(members))
        if value is not None:
            values.append((label, round(float(value), 1)))
    values.sort(key=lambda item: (-item[1], item[0]))
    return MetricPartition(values[:limit])


__all__: list[str] = [
    "KeyedLatencyWindowSource",
    "LatencyWindowSource",
    "day_steps",
    "hour_steps",
    "ranking_from_windows",
    "series_from_windows",
]

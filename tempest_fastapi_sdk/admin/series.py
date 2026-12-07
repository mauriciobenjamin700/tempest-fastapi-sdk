"""Series cards for the admin: one value per day (or per label) over time.

A :class:`~tempest_fastapi_sdk.admin.dashboard.MetricPartition` splits a
total into a few bars, which reads well for "users by plan" but not for
thirty days of accesses. A :class:`MetricSeries` is the time shape: a list
of ``(label, value)`` points drawn as a line or as bars, in an inline SVG
the admin template renders itself — no JavaScript and no external chart
library, and the colours come from the admin theme tokens
(``--tempest-accent``, ``--tempest-border``), so light and dark stay
consistent.

The geometry is computed here, in Python, on a ``0..100`` box the SVG
stretches to the card width. The axis labels are HTML, not SVG text, so
they keep their size on a 390px phone and on a wide monitor alike, and at
most :data:`MAX_TICKS` of them are drawn, evenly spaced, whatever the
number of points.

```python
from datetime import date, timedelta

from pydantic import BaseModel, Field

from tempest_fastapi_sdk.admin import MetricSeries


class AccessMetricsSchema(BaseModel):
    accesses: MetricSeries = Field(title="Accesses per day")


def accesses(start: date, days: int) -> AccessMetricsSchema:
    points: list[tuple[str | date, float]] = [
        (start + timedelta(days=offset), float(offset * 3))
        for offset in range(days)
    ]
    return AccessMetricsSchema(
        accesses=MetricSeries(points, kind="bar", unit="accesses", show_total=True)
    )
```
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Final, Literal

from tempest_fastapi_sdk.admin.i18n import DEFAULT_ADMIN_LOCALE, AdminLocale

MetricSeriesKind = Literal["line", "bar"]
"""How a :class:`MetricSeries` is drawn: a line or one bar per point."""

MAX_TICKS: Final[int] = 6
"""Most axis labels a series card draws, so 90 points stay legible."""

MARKER_LIMIT: Final[int] = 31
"""Most points a line series marks with a dot; above it only the line."""

_PAD_X: Final[float] = 2.0
_PAD_TOP: Final[float] = 6.0
_PAD_BOTTOM: Final[float] = 2.0
_BAR_FILL: Final[float] = 0.7
_BAR_MAX_WIDTH: Final[float] = 8.0

_SHORT_DATE: Final[dict[str, str]] = {"en": "%b %d", "pt-BR": "%d/%m"}
_FULL_DATE: Final[dict[str, str]] = {"en": "%Y-%m-%d", "pt-BR": "%d/%m/%Y"}


@dataclass(frozen=True, slots=True)
class MetricSeries:
    """Values over time, drawn as a line or as bars in an inline SVG.

    Attributes:
        points (list[tuple[str | date, float]]): ``(label, value)`` pairs in
            display order. A :class:`datetime.date` label is formatted for
            the site locale (``Nov 07`` / ``07/11`` on the axis, the full
            date in the data table); a string is shown as given.
        kind (MetricSeriesKind): ``"line"`` (default) or ``"bar"``.
        unit (str | None): Unit shown after the total, the average and each
            value in the data table.
        show_total (bool): Whether the card heads with the sum of the
            values.
        show_average (bool): Whether the card heads with the mean of the
            values.

    Raises:
        ValueError: When ``kind`` is neither ``"line"`` nor ``"bar"``, or a
            value is not a finite number — a ``NaN`` would draw no bar and
            say nothing about why.
    """

    points: list[tuple[str | date, float]] = field(default_factory=list)
    kind: MetricSeriesKind = "line"
    unit: str | None = None
    show_total: bool = False
    show_average: bool = False

    def __post_init__(self) -> None:
        """Validate the kind and the values.

        Raises:
            ValueError: On an unknown kind or a non-finite value.
        """
        if self.kind not in ("line", "bar"):
            raise ValueError(
                f"MetricSeries kind must be 'line' or 'bar', got {self.kind!r}"
            )
        for label, value in self.points:
            if not math.isfinite(value):
                raise ValueError(
                    f"MetricSeries point {label!r} has a non-finite value {value!r}"
                )

    @property
    def total(self) -> float:
        """Return the sum of every value.

        Returns:
            float: The total; ``0.0`` for an empty series.
        """
        return float(sum(value for _label, value in self.points))

    @property
    def average(self) -> float | None:
        """Return the mean of the values.

        Returns:
            float | None: The mean; ``None`` for an empty series, which has
            no average to show.
        """
        if not self.points:
            return None
        return self.total / len(self.points)


def _labels(label: str | date, locale: AdminLocale) -> tuple[str, str]:
    """Return the axis label and the full label of one point.

    Args:
        label (str | date): The point's label as the service gave it.
        locale (AdminLocale): The site locale.

    Returns:
        tuple[str, str]: ``(short, full)``; equal for a string label.
    """
    if isinstance(label, date):
        return (
            label.strftime(_SHORT_DATE.get(locale, _SHORT_DATE["en"])),
            label.strftime(_FULL_DATE.get(locale, _FULL_DATE["en"])),
        )
    return label, label


def tick_indices(count: int, max_ticks: int = MAX_TICKS) -> list[int]:
    """Return the indices of the points that get an axis label.

    Every point when there are at most ``max_ticks``; otherwise evenly
    spaced indices that always include the first and the last point, and
    never two labels closer than half a step.

    Args:
        count (int): Number of points.
        max_ticks (int): Most labels to return.

    Returns:
        list[int]: Ascending indices, at most ``max_ticks`` of them.
    """
    if count <= max_ticks:
        return list(range(count))
    step = math.ceil((count - 1) / (max_ticks - 1))
    indices = list(range(0, count, step))
    last = count - 1
    if indices[-1] != last:
        if last - indices[-1] < step / 2:
            indices[-1] = last
        else:
            indices.append(last)
    return indices[:max_ticks]


def series_view(
    data: MetricSeries, *, locale: AdminLocale = DEFAULT_ADMIN_LOCALE
) -> dict[str, Any]:
    """Return the template descriptor of a series card.

    Coordinates live on a ``0..100`` box in both axes; the template draws
    the SVG with ``preserveAspectRatio="none"`` and places the HTML labels
    with the same numbers as percentages. A bar fills 70% of its slot,
    capped at 8 units, so one or two points do not paint a wall.

    Args:
        data (MetricSeries): The series.
        locale (AdminLocale): The site locale, for date labels.

    Returns:
        dict[str, Any]: ``kind``/``unit``/``count``/``total``/``average``/
        ``min``/``max`` plus ``points`` (``label``, ``full``, ``value``,
        ``x``, ``y`` and, for bars, ``bar_x``/``bar_y``/``bar_w``/
        ``bar_h``), ``ticks`` (``label``, ``x``, ``align``), ``baseline``
        (the ``y`` of zero), ``max_y`` (the ``y`` of the largest value),
        ``line`` and ``area`` (SVG path data) and ``markers``.
    """
    values = [float(value) for _label, value in data.points]
    count = len(values)
    low = min([0.0, *values])
    high = max([0.0, *values])
    if high == low:
        high = low + 1.0
    span_y = 100.0 - _PAD_TOP - _PAD_BOTTOM

    def y_of(value: float) -> float:
        """Return the box ``y`` of ``value``.

        Args:
            value (float): A series value.

        Returns:
            float: ``_PAD_TOP`` for the largest value, growing downwards.
        """
        return round(_PAD_TOP + (high - value) / (high - low) * span_y, 3)

    slot = 100.0 / count if count else 100.0
    span_x = 100.0 - 2 * _PAD_X
    points: list[dict[str, Any]] = []
    baseline = y_of(0.0)
    bar_width = min(slot * _BAR_FILL, _BAR_MAX_WIDTH)
    for index, (label, value) in enumerate(data.points):
        short, full = _labels(label, locale)
        if data.kind == "bar":
            x = round((index + 0.5) * slot, 3)
        elif count == 1:
            x = 50.0
        else:
            x = round(_PAD_X + index * span_x / (count - 1), 3)
        y = y_of(float(value))
        point: dict[str, Any] = {
            "label": short,
            "full": full,
            "value": value,
            "x": x,
            "y": y,
        }
        if data.kind == "bar":
            point.update(
                bar_x=round(x - bar_width / 2, 3),
                bar_w=round(bar_width, 3),
                bar_y=min(y, baseline),
                bar_h=round(abs(baseline - y), 3),
            )
        points.append(point)
    ticks: list[dict[str, Any]] = []
    for index in tick_indices(count):
        x = points[index]["x"]
        align = "start" if x < 10 else "end" if x > 90 else "middle"
        ticks.append({"label": points[index]["label"], "x": x, "align": align})
    line = " ".join(
        f"{'M' if position == 0 else 'L'}{point['x']} {point['y']}"
        for position, point in enumerate(points)
    )
    area = (
        f"{line} L{points[-1]['x']} {baseline} L{points[0]['x']} {baseline} Z"
        if count > 1
        else ""
    )
    return {
        "kind": "series",
        "chart": data.kind,
        "unit": data.unit,
        "count": count,
        "total": data.total if data.show_total else None,
        "average": data.average if data.show_average else None,
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "points": points,
        "ticks": ticks,
        "baseline": baseline,
        "max_y": y_of(max(values)) if values else baseline,
        "line": line,
        "area": area,
        "markers": data.kind == "line" and count <= MARKER_LIMIT,
    }


__all__: list[str] = [
    "MARKER_LIMIT",
    "MAX_TICKS",
    "MetricSeries",
    "MetricSeriesKind",
    "series_view",
    "tick_indices",
]

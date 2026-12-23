"""Latency windows, their merge, and percentile estimation from a histogram.

Backend-free building blocks of
:class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore`: a
:class:`LatencyWindow` is what one time window of one series holds (count,
errors, sum, min, max with the exemplar of the max, and the per-band counts),
:func:`summarize_windows` merges any number of them into a
:class:`LatencySummary`, and :func:`estimate_percentile` is the pure
interpolation behind its ``p50_ms``/``p95_ms``/``p99_ms``. A store that keeps
windows elsewhere (a database table that consolidates them) reuses the same
two functions, so both answers have the same shape.

Bands are keyed by their upper bound in milliseconds rendered as text
(:func:`bucket_label`: ``"25.0"``, ``"+Inf"``), so a window serializes to JSON
as it is and keeps its bounds even when the configuration changes later.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from pydantic import JsonValue

DEFAULT_LATENCY_BUCKETS_MS: Final[tuple[float, ...]] = (
    5.0,
    10.0,
    25.0,
    50.0,
    100.0,
    250.0,
    500.0,
    1000.0,
    2500.0,
    5000.0,
    10000.0,
)
"""Default band upper bounds in milliseconds, 5 ms to 10 s.

The same bounds as ``DEFAULT_LATENCY_BUCKETS`` of the Prometheus middleware,
in milliseconds. Every set of bands gets an implicit ``+Inf`` band on top.
"""

INF_BUCKET_LABEL: Final[str] = "+Inf"
"""Label of the open band above the highest configured bound."""


def bucket_label(bound_ms: float) -> str:
    """Render a band upper bound as the key used in :attr:`LatencyWindow.buckets`.

    Args:
        bound_ms (float): The upper bound in milliseconds, or ``math.inf``.

    Returns:
        str: ``repr(float(bound_ms))`` (``"25.0"``), which reads back
        exactly with ``float()``, or :data:`INF_BUCKET_LABEL` for infinity.
    """
    if math.isinf(bound_ms):
        return INF_BUCKET_LABEL
    return repr(float(bound_ms))


def parse_bucket_label(label: str) -> float:
    """Read back a key of :attr:`LatencyWindow.buckets`.

    Args:
        label (str): A label produced by :func:`bucket_label`.

    Returns:
        float: The upper bound in milliseconds (``math.inf`` for ``"+Inf"``).

    Raises:
        ValueError: When ``label`` is not a number.
    """
    return float(label)


def estimate_percentile(
    buckets: Sequence[tuple[float, int]],
    quantile: float,
    *,
    min_ms: float,
    max_ms: float,
) -> float | None:
    """Estimate a percentile from a histogram by linear interpolation.

    The rank ``quantile * total`` is located in the band whose cumulative
    count first reaches it, and the value is interpolated linearly between
    that band's lower and upper bound, as if the observations inside a band
    were spread evenly. The band edges are clamped to the observed
    ``min_ms``/``max_ms``, so the open ``+Inf`` band ends at the real maximum
    and a band holding only one value collapses onto it.

    Precision: the estimate always lies inside the band that holds the true
    percentile, so the error is at most that band's width (clamped by
    ``min_ms``/``max_ms``). Narrow bands around the latencies you care about
    give exact-enough answers; a percentile that falls in the ``+Inf`` band is
    bounded only by the maximum.

    Args:
        buckets (Sequence[tuple[float, int]]): ``(upper_bound_ms, count)``
            pairs; each count is the number of observations at or below its
            bound and above the previous one (not cumulative). Unsorted input
            is sorted by bound.
        quantile (float): Between ``0`` and ``1`` (``0.95`` for p95).
        min_ms (float): Smallest observed value.
        max_ms (float): Largest observed value.

    Returns:
        float | None: The estimate in milliseconds, or ``None`` when the
        histogram is empty.

    Raises:
        ValueError: When ``quantile`` is outside ``[0, 1]``.

    Example:

        >>> estimate_percentile([(10.0, 5), (20.0, 5)], 0.5, min_ms=1.0, max_ms=20.0)
        10.0
    """
    if not 0.0 <= quantile <= 1.0:
        raise ValueError(f"quantile must be between 0 and 1, got {quantile}")
    ordered = sorted((bound, count) for bound, count in buckets if count > 0)
    total = sum(count for _, count in ordered)
    if total == 0:
        return None
    rank = quantile * total
    cumulative = 0
    lower = min_ms
    for bound, count in ordered:
        if cumulative + count >= rank:
            upper = min(bound, max_ms)
            band_lower = min(max(lower, min_ms), upper)
            fraction = (rank - cumulative) / count
            estimate = band_lower + (upper - band_lower) * fraction
            return min(max(estimate, min_ms), max_ms)
        cumulative += count
        lower = bound
    return max_ms


@dataclass(frozen=True)
class LatencyWindow:
    """One time window of one series, as a latency store holds it.

    Attributes:
        key (str): What was measured (``"http.request"``).
        labels (dict[str, str]): The series' labels (``{"method": "GET",
            "route": "/items/{item_id}"}``); empty when none.
        start (datetime): Window start, timezone-aware UTC.
        window_seconds (int): Window length in seconds.
        count (int): Observations in the window.
        errors (int): Observations whose outcome was not ``"ok"``.
        sum_ms (float): Sum of the durations in milliseconds.
        min_ms (float): Smallest duration.
        max_ms (float): Largest duration.
        max_exemplar (dict[str, JsonValue] | None): Attributes of the
            observation that set ``max_ms``, or ``None`` when it had none.
        buckets (dict[str, int]): Observations per band, keyed by the band's
            upper bound (:func:`bucket_label`); not cumulative.
    """

    key: str
    labels: dict[str, str]
    start: datetime
    window_seconds: int
    count: int
    errors: int
    sum_ms: float
    min_ms: float
    max_ms: float
    max_exemplar: dict[str, JsonValue] | None = None
    buckets: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class LatencySummary:
    """Merged latency of any number of windows.

    Every latency field is ``None`` when ``count`` is zero. Percentiles are
    estimated from the merged histogram (:func:`estimate_percentile`), so
    their error is bounded by the width of the band they fall in; ``min_ms``,
    ``max_ms`` and ``mean_ms`` are exact.

    Attributes:
        count (int): Observations.
        errors (int): Observations whose outcome was not ``"ok"``.
        sum_ms (float): Sum of the durations.
        mean_ms (float | None): ``sum_ms / count``.
        min_ms (float | None): Smallest duration.
        p50_ms (float | None): Estimated median.
        p95_ms (float | None): Estimated 95th percentile.
        p99_ms (float | None): Estimated 99th percentile.
        max_ms (float | None): Largest duration.
        max_exemplar (dict[str, JsonValue] | None): Attributes of the
            observation that set ``max_ms``.
        buckets (dict[str, int]): Merged per-band counts, keyed like
            :attr:`LatencyWindow.buckets`.
    """

    count: int = 0
    errors: int = 0
    sum_ms: float = 0.0
    mean_ms: float | None = None
    min_ms: float | None = None
    p50_ms: float | None = None
    p95_ms: float | None = None
    p99_ms: float | None = None
    max_ms: float | None = None
    max_exemplar: dict[str, JsonValue] | None = None
    buckets: dict[str, int] = field(default_factory=dict)

    def count_above(
        self,
        threshold_ms: float,
        *,
        bounds: Sequence[float] = DEFAULT_LATENCY_BUCKETS_MS,
    ) -> int:
        """Count the observations slower than a band bound.

        The histogram only knows which band each observation fell in, so the
        count is exact only when ``threshold_ms`` is a band bound; any other
        value is refused instead of estimated. An observation equal to the
        bound belongs to the band below it and is not counted.

        Args:
            threshold_ms (float): A bound present in ``bounds``.
            bounds (Sequence[float]): The bounds the windows were recorded
                with (``store.bounds_for(key)``). The default is
                :data:`DEFAULT_LATENCY_BUCKETS_MS`. A summary merging windows
                recorded with different bounds is only exact when
                ``threshold_ms`` is a bound of all of them, which the summary
                cannot check for a set of bounds that is a subset of another.

        Returns:
            int: Observations above ``threshold_ms``; ``0`` for an empty
            summary.

        Raises:
            ValueError: When ``threshold_ms`` is not in ``bounds``, or the
                summary has a band that is not in ``bounds``.
        """
        known = {float(bound) for bound in bounds}
        if float(threshold_ms) not in known:
            raise ValueError(
                f"threshold {threshold_ms} ms is not a band bound of "
                f"{sorted(known)}; the count would be approximate"
            )
        total = 0
        for label, count in self.buckets.items():
            upper = parse_bucket_label(label)
            if not math.isinf(upper) and upper not in known:
                raise ValueError(
                    f"the summary has a band ending at {label} ms, not in "
                    f"{sorted(known)}; pass the bounds the windows were recorded with"
                )
            if upper > threshold_ms:
                total += count
        return total


@dataclass(frozen=True)
class LatencyPoint:
    """One step of a latency series.

    Attributes:
        start (datetime): Start of the step, timezone-aware UTC.
        summary (LatencySummary): The windows inside the step, merged.
    """

    start: datetime
    summary: LatencySummary


@dataclass(frozen=True)
class UnrolledWindow:
    """The part of a Redis window a rollup has not consolidated yet.

    Returned by
    :meth:`~tempest_fastapi_sdk.metrics.RedisLatencyStore.unrolled_windows`
    and handed back to
    :meth:`~tempest_fastapi_sdk.metrics.RedisLatencyStore.mark_rolled` once
    the consolidation committed.

    Attributes:
        window (LatencyWindow): Count, errors, sum and bands not yet rolled
            up; ``min_ms``, ``max_ms`` and the exemplar are the whole
            window's.
        rolled_count (int): Observations of the window already marked as
            rolled up when it was read. ``mark_rolled`` applies only
            while the mark still holds this value, so replaying it is
            harmless.
    """

    window: LatencyWindow
    rolled_count: int


@dataclass(frozen=True)
class GaugeReading:
    """The last flushed value of one gauge series.

    Attributes:
        key (str): The gauge name.
        labels (dict[str, str]): The series' labels; empty when none.
        value (float): The value.
        updated_at (datetime | None): When the worker set it (its clock at
            ``set_gauge``), timezone-aware UTC; ``None`` for a value
            flushed by an SDK version that did not record it yet.
    """

    key: str
    labels: dict[str, str]
    value: float
    updated_at: datetime | None


@dataclass(frozen=True)
class GaugeSample:
    """One flushed value of a gauge series, kept in its short history.

    Returned by
    :meth:`~tempest_fastapi_sdk.metrics.RedisLatencyStore.gauge_history`
    when the writing store has ``gauge_history_s`` set.

    Attributes:
        at (datetime): When the worker set the value (its clock at
            ``set_gauge``), timezone-aware UTC.
        value (float): The value.
    """

    at: datetime
    value: float


def summarize_windows(windows: Iterable[LatencyWindow]) -> LatencySummary:
    """Merge windows into one summary.

    Counts, errors, sums and per-band counts add up; the minimum is the
    smallest minimum and the maximum the largest maximum, carrying that
    window's exemplar. Windows of different keys or labels are merged too:
    filter first when that is not what you want.

    Args:
        windows (Iterable[LatencyWindow]): The windows to merge.

    Returns:
        LatencySummary: The merged numbers; an empty summary (``count`` 0,
        latencies ``None``) when there is no observation.
    """
    count = 0
    errors = 0
    sum_ms = 0.0
    min_ms = math.inf
    max_ms = -math.inf
    max_exemplar: dict[str, JsonValue] | None = None
    merged: dict[str, int] = {}
    for window in windows:
        if window.count <= 0:
            continue
        count += window.count
        errors += window.errors
        sum_ms += window.sum_ms
        min_ms = min(min_ms, window.min_ms)
        if window.max_ms > max_ms:
            max_ms = window.max_ms
            max_exemplar = window.max_exemplar
        for label, bucket_count in window.buckets.items():
            merged[label] = merged.get(label, 0) + bucket_count
    if count == 0:
        return LatencySummary()
    pairs = [(parse_bucket_label(label), n) for label, n in merged.items()]
    ordered = dict(sorted(merged.items(), key=lambda item: parse_bucket_label(item[0])))
    return LatencySummary(
        count=count,
        errors=errors,
        sum_ms=sum_ms,
        mean_ms=sum_ms / count,
        min_ms=min_ms,
        p50_ms=estimate_percentile(pairs, 0.5, min_ms=min_ms, max_ms=max_ms),
        p95_ms=estimate_percentile(pairs, 0.95, min_ms=min_ms, max_ms=max_ms),
        p99_ms=estimate_percentile(pairs, 0.99, min_ms=min_ms, max_ms=max_ms),
        max_ms=max_ms,
        max_exemplar=max_exemplar,
        buckets=ordered,
    )


def labels_match(labels: Mapping[str, str], wanted: Mapping[str, str] | None) -> bool:
    """Report whether a series' labels contain every wanted pair.

    Args:
        labels (Mapping[str, str]): The series' labels.
        wanted (Mapping[str, str] | None): The pairs to require; ``None`` or
            empty matches every series.

    Returns:
        bool: ``True`` when every pair of ``wanted`` is in ``labels``.
    """
    if not wanted:
        return True
    return all(labels.get(name) == value for name, value in wanted.items())


__all__: list[str] = [
    "DEFAULT_LATENCY_BUCKETS_MS",
    "INF_BUCKET_LABEL",
    "GaugeReading",
    "GaugeSample",
    "LatencyPoint",
    "LatencySummary",
    "LatencyWindow",
    "UnrolledWindow",
    "bucket_label",
    "estimate_percentile",
    "labels_match",
    "parse_bucket_label",
    "summarize_windows",
]

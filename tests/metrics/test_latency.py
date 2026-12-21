"""Tests for :mod:`tempest_fastapi_sdk.metrics.latency` (pure helpers)."""

from __future__ import annotations

import math
from datetime import UTC, datetime

import pytest

from tempest_fastapi_sdk.metrics import (
    INF_BUCKET_LABEL,
    LatencySummary,
    LatencyWindow,
    bucket_label,
    estimate_percentile,
    labels_match,
    parse_bucket_label,
    summarize_windows,
)

_START: datetime = datetime(2026, 1, 1, tzinfo=UTC)


def _window(**overrides: object) -> LatencyWindow:
    """Build a window with sensible defaults.

    Args:
        **overrides (object): Fields to replace.

    Returns:
        LatencyWindow: The window.
    """
    fields: dict[str, object] = {
        "key": "http.request",
        "labels": {},
        "start": _START,
        "window_seconds": 60,
        "count": 10,
        "errors": 0,
        "sum_ms": 100.0,
        "min_ms": 1.0,
        "max_ms": 20.0,
        "max_exemplar": None,
        "buckets": {"10.0": 5, "20.0": 5},
    }
    fields.update(overrides)
    return LatencyWindow(**fields)  # type: ignore[arg-type]


class TestBucketLabel:
    """Band labels round-trip exactly."""

    @pytest.mark.parametrize("bound", [5.0, 25.0, 0.1, 1234567.0, 2500000.0])
    def test_round_trip(self, bound: float) -> None:
        """A finite bound reads back unchanged."""
        assert parse_bucket_label(bucket_label(bound)) == bound

    def test_infinity(self) -> None:
        """Infinity renders as ``+Inf`` and reads back."""
        assert bucket_label(math.inf) == INF_BUCKET_LABEL == "+Inf"
        assert parse_bucket_label("+Inf") == math.inf


class TestEstimatePercentile:
    """Interpolation inside the band holding the rank."""

    def test_empty_histogram(self) -> None:
        """No observation gives ``None``."""
        assert estimate_percentile([], 0.5, min_ms=0.0, max_ms=0.0) is None
        assert estimate_percentile([(10.0, 0)], 0.5, min_ms=0.0, max_ms=0.0) is None

    def test_uniform_values(self) -> None:
        """1..100 ms in 10 ms bands interpolates to the exact percentiles."""
        buckets = [(float(bound), 10) for bound in range(10, 101, 10)]
        assert estimate_percentile(buckets, 0.5, min_ms=1.0, max_ms=100.0) == 50.0
        assert estimate_percentile(buckets, 0.95, min_ms=1.0, max_ms=100.0) == 95.0
        assert estimate_percentile(buckets, 0.99, min_ms=1.0, max_ms=100.0) == 99.0

    def test_first_band_starts_at_min(self) -> None:
        """The lowest band's lower edge is the observed minimum, not zero."""
        value = estimate_percentile([(100.0, 2)], 0.5, min_ms=80.0, max_ms=100.0)
        assert value == 90.0

    def test_open_band_ends_at_max(self) -> None:
        """The ``+Inf`` band is bounded by the observed maximum."""
        buckets = [(10.0, 0), (math.inf, 4)]
        value = estimate_percentile(buckets, 1.0, min_ms=50.0, max_ms=70.0)
        assert value == 70.0

    def test_stays_inside_min_max(self) -> None:
        """The estimate never leaves the observed range."""
        buckets = [(1000.0, 3)]
        for quantile in (0.0, 0.5, 1.0):
            value = estimate_percentile(buckets, quantile, min_ms=400.0, max_ms=410.0)
            assert value is not None
            assert 400.0 <= value <= 410.0

    def test_unsorted_input(self) -> None:
        """Bands are sorted before the walk."""
        buckets = [(20.0, 5), (10.0, 5)]
        assert estimate_percentile(buckets, 0.5, min_ms=1.0, max_ms=20.0) == 10.0

    @pytest.mark.parametrize("quantile", [-0.1, 1.1])
    def test_rejects_out_of_range(self, quantile: float) -> None:
        """A quantile outside ``[0, 1]`` raises."""
        with pytest.raises(ValueError, match="quantile"):
            estimate_percentile([(10.0, 1)], quantile, min_ms=1.0, max_ms=1.0)


class TestSummarizeWindows:
    """Merging windows."""

    def test_empty(self) -> None:
        """No window gives an empty summary."""
        assert summarize_windows([]) == LatencySummary()

    def test_merge(self) -> None:
        """Counts add, min of mins, max of maxes with its exemplar."""
        first = _window(
            count=10, errors=1, sum_ms=100.0, min_ms=2.0, max_ms=15.0,
            max_exemplar={"id": "a"}, buckets={"10.0": 6, "20.0": 4},
        )  # fmt: skip
        second = _window(
            count=5, errors=2, sum_ms=150.0, min_ms=1.0, max_ms=40.0,
            max_exemplar={"id": "b"}, buckets={"20.0": 1, "+Inf": 4},
        )  # fmt: skip
        summary = summarize_windows([first, second])
        assert summary.count == 15
        assert summary.errors == 3
        assert summary.sum_ms == 250.0
        assert summary.mean_ms == pytest.approx(250.0 / 15)
        assert summary.min_ms == 1.0
        assert summary.max_ms == 40.0
        assert summary.max_exemplar == {"id": "b"}
        assert summary.buckets == {"10.0": 6, "20.0": 5, "+Inf": 4}
        assert summary.p50_ms is not None and summary.p99_ms is not None
        assert summary.min_ms <= summary.p50_ms <= summary.p99_ms <= summary.max_ms

    def test_skips_empty_windows(self) -> None:
        """A window with no observation changes nothing."""
        empty = _window(count=0, min_ms=0.0, max_ms=0.0, buckets={})
        assert summarize_windows([empty, _window()]) == summarize_windows([_window()])


class TestLabelsMatch:
    """Subset matching of labels."""

    def test_none_matches_all(self) -> None:
        """``None`` and ``{}`` match everything."""
        assert labels_match({"a": "1"}, None)
        assert labels_match({}, {})

    def test_subset(self) -> None:
        """Every wanted pair must be present with the same value."""
        assert labels_match({"method": "GET", "route": "/a"}, {"route": "/a"})
        assert not labels_match({"method": "GET", "route": "/a"}, {"route": "/b"})
        assert not labels_match({"method": "GET"}, {"route": "/a"})

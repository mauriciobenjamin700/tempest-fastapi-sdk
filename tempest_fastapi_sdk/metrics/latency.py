"""Latency windows, their merge and the percentile estimate.

Re-exported from :mod:`tempest_common.metrics.latency` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.metrics.latency``, the
module whose code reads it.
"""

from tempest_common.metrics.latency import (
    DEFAULT_LATENCY_BUCKETS_MS as DEFAULT_LATENCY_BUCKETS_MS,
)
from tempest_common.metrics.latency import INF_BUCKET_LABEL as INF_BUCKET_LABEL
from tempest_common.metrics.latency import GaugeReading as GaugeReading
from tempest_common.metrics.latency import GaugeSample as GaugeSample
from tempest_common.metrics.latency import LatencyPoint as LatencyPoint
from tempest_common.metrics.latency import LatencySummary as LatencySummary
from tempest_common.metrics.latency import LatencyWindow as LatencyWindow
from tempest_common.metrics.latency import UnrolledWindow as UnrolledWindow
from tempest_common.metrics.latency import bucket_label as bucket_label
from tempest_common.metrics.latency import estimate_percentile as estimate_percentile
from tempest_common.metrics.latency import labels_match as labels_match
from tempest_common.metrics.latency import parse_bucket_label as parse_bucket_label
from tempest_common.metrics.latency import summarize_steps as summarize_steps
from tempest_common.metrics.latency import summarize_windows as summarize_windows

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
    "summarize_steps",
    "summarize_windows",
]

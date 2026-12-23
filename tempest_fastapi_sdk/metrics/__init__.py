"""Pluggable metric sinks shared by every SDK measurer.

:class:`MetricSink` is the protocol; :class:`PrometheusSink` writes to a
``prometheus-client`` registry (``[prometheus]`` extra, imported when the
sink is built), :class:`FanOutSink` forwards to several sinks, and
:class:`RecordingSink` keeps calls in memory for tests.
:class:`DependencyMetrics` measures calls to external dependencies (an
``httpx`` transport, or a block) into any sink.
:class:`RedisLatencyStore` aggregates latency per window in Redis across
worker processes, and :func:`summarize_windows` /
:func:`estimate_percentile` turn its :class:`LatencyWindow` objects into a
:class:`LatencySummary`. :class:`LatencyRollup` consolidates closed windows
into a table built on :class:`LatencySummaryMixin` and applies the
retention. The package imports without any extra.

The rollup names load on first access (PEP 562) through :func:`__getattr__`,
because :mod:`tempest_fastapi_sdk.metrics.rollup` imports SQLAlchemy and
``tempest_fastapi_sdk.core`` imports this package for ``timed``: the AI core,
which must import without SQLAlchemy, reaches it that way. Type checkers read
those names from the ``TYPE_CHECKING`` block.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute
from tempest_fastapi_sdk.metrics.dependency import (
    DEPENDENCY_KEY_FAMILY as DEPENDENCY_KEY_FAMILY,
)
from tempest_fastapi_sdk.metrics.dependency import (
    NO_STATUS_CLASS as NO_STATUS_CLASS,
)
from tempest_fastapi_sdk.metrics.dependency import (
    DependencyMetrics as DependencyMetrics,
)
from tempest_fastapi_sdk.metrics.latency import (
    DEFAULT_LATENCY_BUCKETS_MS as DEFAULT_LATENCY_BUCKETS_MS,
)
from tempest_fastapi_sdk.metrics.latency import (
    INF_BUCKET_LABEL as INF_BUCKET_LABEL,
)
from tempest_fastapi_sdk.metrics.latency import (
    GaugeReading as GaugeReading,
)
from tempest_fastapi_sdk.metrics.latency import (
    LatencyPoint as LatencyPoint,
)
from tempest_fastapi_sdk.metrics.latency import (
    LatencySummary as LatencySummary,
)
from tempest_fastapi_sdk.metrics.latency import (
    LatencyWindow as LatencyWindow,
)
from tempest_fastapi_sdk.metrics.latency import (
    UnrolledWindow as UnrolledWindow,
)
from tempest_fastapi_sdk.metrics.latency import (
    bucket_label as bucket_label,
)
from tempest_fastapi_sdk.metrics.latency import (
    estimate_percentile as estimate_percentile,
)
from tempest_fastapi_sdk.metrics.latency import (
    labels_match as labels_match,
)
from tempest_fastapi_sdk.metrics.latency import (
    parse_bucket_label as parse_bucket_label,
)
from tempest_fastapi_sdk.metrics.latency import (
    summarize_windows as summarize_windows,
)
from tempest_fastapi_sdk.metrics.performance import (
    AttachableCollector as AttachableCollector,
)
from tempest_fastapi_sdk.metrics.performance import (
    BackgroundCollector as BackgroundCollector,
)
from tempest_fastapi_sdk.metrics.performance import (
    PerformanceMetrics as PerformanceMetrics,
)
from tempest_fastapi_sdk.metrics.prometheus import (
    EXEMPLAR_MAX_CHARS as EXEMPLAR_MAX_CHARS,
)
from tempest_fastapi_sdk.metrics.prometheus import (
    OUTCOME_LABEL as OUTCOME_LABEL,
)
from tempest_fastapi_sdk.metrics.prometheus import (
    PrometheusSink as PrometheusSink,
)
from tempest_fastapi_sdk.metrics.prometheus import (
    metric_name_for as metric_name_for,
)
from tempest_fastapi_sdk.metrics.redis_latency import (
    LatencyRedisClient as LatencyRedisClient,
)
from tempest_fastapi_sdk.metrics.redis_latency import (
    RedisLatencyStore as RedisLatencyStore,
)
from tempest_fastapi_sdk.metrics.sink import (
    SINK_LOGGER_NAME as SINK_LOGGER_NAME,
)
from tempest_fastapi_sdk.metrics.sink import (
    FanOutSink as FanOutSink,
)
from tempest_fastapi_sdk.metrics.sink import (
    GaugeRecord as GaugeRecord,
)
from tempest_fastapi_sdk.metrics.sink import (
    MetricOutcomeEnum as MetricOutcomeEnum,
)
from tempest_fastapi_sdk.metrics.sink import (
    MetricRecord as MetricRecord,
)
from tempest_fastapi_sdk.metrics.sink import (
    MetricSink as MetricSink,
)
from tempest_fastapi_sdk.metrics.sink import (
    RecordingSink as RecordingSink,
)
from tempest_fastapi_sdk.metrics.sink import (
    outcome_for_exception as outcome_for_exception,
)
from tempest_fastapi_sdk.metrics.sink import (
    report_sink_failure as report_sink_failure,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.metrics.rollup import (
        LATENCY_KEY_MAX_LENGTH as LATENCY_KEY_MAX_LENGTH,
    )
    from tempest_fastapi_sdk.metrics.rollup import (
        READ_PARTITION_ROWS as READ_PARTITION_ROWS,
    )
    from tempest_fastapi_sdk.metrics.rollup import (
        THREAD_MERGE_MIN_WINDOWS as THREAD_MERGE_MIN_WINDOWS,
    )
    from tempest_fastapi_sdk.metrics.rollup import (
        LatencyRollup as LatencyRollup,
    )
    from tempest_fastapi_sdk.metrics.rollup import (
        LatencySummaryMixin as LatencySummaryMixin,
    )
    from tempest_fastapi_sdk.metrics.rollup import (
        canonical_labels_hash as canonical_labels_hash,
    )

_LAZY_ATTRIBUTES: dict[str, str] = {
    "LATENCY_KEY_MAX_LENGTH": "tempest_fastapi_sdk.metrics.rollup",
    "READ_PARTITION_ROWS": "tempest_fastapi_sdk.metrics.rollup",
    "THREAD_MERGE_MIN_WINDOWS": "tempest_fastapi_sdk.metrics.rollup",
    "LatencyRollup": "tempest_fastapi_sdk.metrics.rollup",
    "LatencySummaryMixin": "tempest_fastapi_sdk.metrics.rollup",
    "canonical_labels_hash": "tempest_fastapi_sdk.metrics.rollup",
}
"""Exported name -> submodule that defines it, for :func:`__getattr__`."""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Import a rollup name on first access and cache it.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The object the defining submodule exports under ``name``,
            or the submodule itself.
        """
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


__all__: list[str] = [
    "DEFAULT_LATENCY_BUCKETS_MS",
    "DEPENDENCY_KEY_FAMILY",
    "EXEMPLAR_MAX_CHARS",
    "INF_BUCKET_LABEL",
    "LATENCY_KEY_MAX_LENGTH",
    "NO_STATUS_CLASS",
    "OUTCOME_LABEL",
    "READ_PARTITION_ROWS",
    "SINK_LOGGER_NAME",
    "THREAD_MERGE_MIN_WINDOWS",
    "AttachableCollector",
    "BackgroundCollector",
    "DependencyMetrics",
    "FanOutSink",
    "GaugeReading",
    "GaugeRecord",
    "LatencyPoint",
    "LatencyRedisClient",
    "LatencyRollup",
    "LatencySummary",
    "LatencySummaryMixin",
    "LatencyWindow",
    "MetricOutcomeEnum",
    "MetricRecord",
    "MetricSink",
    "PerformanceMetrics",
    "PrometheusSink",
    "RecordingSink",
    "RedisLatencyStore",
    "UnrolledWindow",
    "bucket_label",
    "canonical_labels_hash",
    "estimate_percentile",
    "labels_match",
    "metric_name_for",
    "outcome_for_exception",
    "parse_bucket_label",
    "report_sink_failure",
    "summarize_windows",
]


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})

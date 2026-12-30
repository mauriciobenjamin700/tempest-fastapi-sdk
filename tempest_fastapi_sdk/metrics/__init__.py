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
retention. :class:`HostResourceProbe`, :class:`ProcessResourceProbe` and
:class:`RedisInfoProbe` sample the machine, one process and a Redis server on
a timer. :class:`ProductMetrics` keeps daily counts, unique visitors and funnels
in Redis, and reads an interval as a :class:`DailySeries`. The package imports
without any extra.

The rollup and probe names load on first access (PEP 562) through :func:`__getattr__`,
because :mod:`tempest_fastapi_sdk.metrics.rollup` imports SQLAlchemy and
``tempest_fastapi_sdk.core`` imports this package for ``timed``: the AI core,
which must import without SQLAlchemy, reaches it that way. The probes import
``psutil`` when it is installed, so they wait too. Type checkers read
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
    GaugeSample as GaugeSample,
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
    summarize_steps as summarize_steps,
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
from tempest_fastapi_sdk.metrics.product import (
    DEFAULT_PRODUCT_RETENTION_DAYS as DEFAULT_PRODUCT_RETENTION_DAYS,
)
from tempest_fastapi_sdk.metrics.product import (
    MAX_PRODUCT_RETENTION_DAYS as MAX_PRODUCT_RETENTION_DAYS,
)
from tempest_fastapi_sdk.metrics.product import (
    DailyCount as DailyCount,
)
from tempest_fastapi_sdk.metrics.product import (
    DailySeries as DailySeries,
)
from tempest_fastapi_sdk.metrics.product import (
    FunnelStep as FunnelStep,
)
from tempest_fastapi_sdk.metrics.product import (
    ProductMetrics as ProductMetrics,
)
from tempest_fastapi_sdk.metrics.product import (
    ProductMetricsBatch as ProductMetricsBatch,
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
    DEFAULT_GAUGE_HISTORY_MAX_SAMPLES as DEFAULT_GAUGE_HISTORY_MAX_SAMPLES,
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
    from tempest_fastapi_sdk.metrics.probes import (
        DEFAULT_HOST_INTERVAL_SECONDS as DEFAULT_HOST_INTERVAL_SECONDS,
    )
    from tempest_fastapi_sdk.metrics.probes import (
        DEFAULT_PROCESS_INTERVAL_SECONDS as DEFAULT_PROCESS_INTERVAL_SECONDS,
    )
    from tempest_fastapi_sdk.metrics.probes import (
        DEFAULT_REDIS_INFO_FIELDS as DEFAULT_REDIS_INFO_FIELDS,
    )
    from tempest_fastapi_sdk.metrics.probes import (
        DEFAULT_REDIS_INFO_INTERVAL_SECONDS as DEFAULT_REDIS_INFO_INTERVAL_SECONDS,
    )
    from tempest_fastapi_sdk.metrics.probes import (
        HOST_CPU_KEY as HOST_CPU_KEY,
    )
    from tempest_fastapi_sdk.metrics.probes import (
        HOST_DISK_KEY as HOST_DISK_KEY,
    )
    from tempest_fastapi_sdk.metrics.probes import (
        HOST_MEMORY_KEY as HOST_MEMORY_KEY,
    )
    from tempest_fastapi_sdk.metrics.probes import (
        PROCESS_CPU_KEY as PROCESS_CPU_KEY,
    )
    from tempest_fastapi_sdk.metrics.probes import (
        PROCESS_RSS_KEY as PROCESS_RSS_KEY,
    )
    from tempest_fastapi_sdk.metrics.probes import (
        HostResourceProbe as HostResourceProbe,
    )
    from tempest_fastapi_sdk.metrics.probes import (
        ProcessResourceProbe as ProcessResourceProbe,
    )
    from tempest_fastapi_sdk.metrics.probes import (
        RedisInfoClient as RedisInfoClient,
    )
    from tempest_fastapi_sdk.metrics.probes import (
        RedisInfoFieldEnum as RedisInfoFieldEnum,
    )
    from tempest_fastapi_sdk.metrics.probes import (
        RedisInfoProbe as RedisInfoProbe,
    )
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
    "DEFAULT_HOST_INTERVAL_SECONDS": "tempest_fastapi_sdk.metrics.probes",
    "DEFAULT_PROCESS_INTERVAL_SECONDS": "tempest_fastapi_sdk.metrics.probes",
    "DEFAULT_REDIS_INFO_FIELDS": "tempest_fastapi_sdk.metrics.probes",
    "DEFAULT_REDIS_INFO_INTERVAL_SECONDS": "tempest_fastapi_sdk.metrics.probes",
    "HOST_CPU_KEY": "tempest_fastapi_sdk.metrics.probes",
    "HOST_DISK_KEY": "tempest_fastapi_sdk.metrics.probes",
    "HOST_MEMORY_KEY": "tempest_fastapi_sdk.metrics.probes",
    "PROCESS_CPU_KEY": "tempest_fastapi_sdk.metrics.probes",
    "PROCESS_RSS_KEY": "tempest_fastapi_sdk.metrics.probes",
    "HostResourceProbe": "tempest_fastapi_sdk.metrics.probes",
    "ProcessResourceProbe": "tempest_fastapi_sdk.metrics.probes",
    "RedisInfoClient": "tempest_fastapi_sdk.metrics.probes",
    "RedisInfoFieldEnum": "tempest_fastapi_sdk.metrics.probes",
    "RedisInfoProbe": "tempest_fastapi_sdk.metrics.probes",
}
"""Exported name -> submodule that defines it, for :func:`__getattr__`."""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Import a rollup or probe name on first access and cache it.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The object the defining submodule exports under ``name``,
            or the submodule itself.
        """
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


__all__: list[str] = [
    "DEFAULT_GAUGE_HISTORY_MAX_SAMPLES",
    "DEFAULT_HOST_INTERVAL_SECONDS",
    "DEFAULT_LATENCY_BUCKETS_MS",
    "DEFAULT_PROCESS_INTERVAL_SECONDS",
    "DEFAULT_PRODUCT_RETENTION_DAYS",
    "DEFAULT_REDIS_INFO_FIELDS",
    "DEFAULT_REDIS_INFO_INTERVAL_SECONDS",
    "DEPENDENCY_KEY_FAMILY",
    "EXEMPLAR_MAX_CHARS",
    "HOST_CPU_KEY",
    "HOST_DISK_KEY",
    "HOST_MEMORY_KEY",
    "INF_BUCKET_LABEL",
    "LATENCY_KEY_MAX_LENGTH",
    "MAX_PRODUCT_RETENTION_DAYS",
    "NO_STATUS_CLASS",
    "OUTCOME_LABEL",
    "PROCESS_CPU_KEY",
    "PROCESS_RSS_KEY",
    "READ_PARTITION_ROWS",
    "SINK_LOGGER_NAME",
    "THREAD_MERGE_MIN_WINDOWS",
    "AttachableCollector",
    "BackgroundCollector",
    "DailyCount",
    "DailySeries",
    "DependencyMetrics",
    "FanOutSink",
    "FunnelStep",
    "GaugeReading",
    "GaugeRecord",
    "GaugeSample",
    "HostResourceProbe",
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
    "ProcessResourceProbe",
    "ProductMetrics",
    "ProductMetricsBatch",
    "PrometheusSink",
    "RecordingSink",
    "RedisInfoClient",
    "RedisInfoFieldEnum",
    "RedisInfoProbe",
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
    "summarize_steps",
    "summarize_windows",
]


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})

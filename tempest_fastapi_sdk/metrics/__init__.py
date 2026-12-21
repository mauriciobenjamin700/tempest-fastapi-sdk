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
:class:`LatencySummary`. The package imports without any extra.
"""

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
    LatencyPoint as LatencyPoint,
)
from tempest_fastapi_sdk.metrics.latency import (
    LatencySummary as LatencySummary,
)
from tempest_fastapi_sdk.metrics.latency import (
    LatencyWindow as LatencyWindow,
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

__all__: list[str] = [
    "DEFAULT_LATENCY_BUCKETS_MS",
    "DEPENDENCY_KEY_FAMILY",
    "EXEMPLAR_MAX_CHARS",
    "INF_BUCKET_LABEL",
    "NO_STATUS_CLASS",
    "OUTCOME_LABEL",
    "SINK_LOGGER_NAME",
    "DependencyMetrics",
    "FanOutSink",
    "GaugeRecord",
    "LatencyPoint",
    "LatencyRedisClient",
    "LatencySummary",
    "LatencyWindow",
    "MetricOutcomeEnum",
    "MetricRecord",
    "MetricSink",
    "PrometheusSink",
    "RecordingSink",
    "RedisLatencyStore",
    "bucket_label",
    "estimate_percentile",
    "labels_match",
    "metric_name_for",
    "outcome_for_exception",
    "parse_bucket_label",
    "report_sink_failure",
    "summarize_windows",
]

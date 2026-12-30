---
description: "Os destinos de métrica plugáveis (MetricSink, PrometheusSink, FanOutSink, RecordingSink), DependencyMetrics, RedisLatencyStore com seus resumos e ProductMetrics."
---

# `tempest_fastapi_sdk.metrics`

Os destinos de métrica plugáveis: o protocolo `MetricSink`, `PrometheusSink`, `FanOutSink`, `RecordingSink`, `DependencyMetrics`, o `RedisLatencyStore` com seus resumos de latência, o `LatencyRollup`, que os consolida numa tabela, e o `ProductMetrics`, com contagem por dia, visitantes únicos e funil.

[« Admin, dados e API](../admin-data-api.md)

---

::: tempest_fastapi_sdk.metrics.sink.MetricSink
::: tempest_fastapi_sdk.metrics.sink.MetricOutcomeEnum
::: tempest_fastapi_sdk.metrics.sink.outcome_for_exception
::: tempest_fastapi_sdk.metrics.sink.FanOutSink
::: tempest_fastapi_sdk.metrics.sink.RecordingSink
::: tempest_fastapi_sdk.metrics.sink.MetricRecord
::: tempest_fastapi_sdk.metrics.sink.GaugeRecord
::: tempest_fastapi_sdk.metrics.sink.report_sink_failure
::: tempest_fastapi_sdk.metrics.sink.SINK_LOGGER_NAME
::: tempest_fastapi_sdk.metrics.prometheus.PrometheusSink
::: tempest_fastapi_sdk.metrics.prometheus.metric_name_for
::: tempest_fastapi_sdk.metrics.prometheus.OUTCOME_LABEL
::: tempest_fastapi_sdk.metrics.prometheus.EXEMPLAR_MAX_CHARS
::: tempest_fastapi_sdk.metrics.dependency.DependencyMetrics
::: tempest_fastapi_sdk.metrics.dependency.DEPENDENCY_KEY_FAMILY
::: tempest_fastapi_sdk.metrics.dependency.NO_STATUS_CLASS
::: tempest_fastapi_sdk.metrics.performance.PerformanceMetrics
::: tempest_fastapi_sdk.metrics.performance.AttachableCollector
::: tempest_fastapi_sdk.metrics.performance.BackgroundCollector
::: tempest_fastapi_sdk.metrics.redis_latency.RedisLatencyStore
::: tempest_fastapi_sdk.metrics.redis_latency.LatencyRedisClient
::: tempest_fastapi_sdk.metrics.redis_latency.DEFAULT_GAUGE_HISTORY_MAX_SAMPLES
::: tempest_fastapi_sdk.metrics.latency.LatencySummary
::: tempest_fastapi_sdk.metrics.latency.LatencyWindow
::: tempest_fastapi_sdk.metrics.latency.LatencyPoint
::: tempest_fastapi_sdk.metrics.latency.UnrolledWindow
::: tempest_fastapi_sdk.metrics.latency.GaugeReading
::: tempest_fastapi_sdk.metrics.latency.GaugeSample
::: tempest_fastapi_sdk.metrics.latency.summarize_steps
::: tempest_fastapi_sdk.metrics.latency.summarize_windows
::: tempest_fastapi_sdk.metrics.latency.estimate_percentile
::: tempest_fastapi_sdk.metrics.latency.labels_match
::: tempest_fastapi_sdk.metrics.latency.bucket_label
::: tempest_fastapi_sdk.metrics.latency.parse_bucket_label
::: tempest_fastapi_sdk.metrics.latency.DEFAULT_LATENCY_BUCKETS_MS
::: tempest_fastapi_sdk.metrics.latency.INF_BUCKET_LABEL
::: tempest_fastapi_sdk.metrics.product.ProductMetrics
::: tempest_fastapi_sdk.metrics.product.ProductMetricsBatch
::: tempest_fastapi_sdk.metrics.product.DailySeries
::: tempest_fastapi_sdk.metrics.product.DailyCount
::: tempest_fastapi_sdk.metrics.product.FunnelStep
::: tempest_fastapi_sdk.metrics.product.DEFAULT_PRODUCT_RETENTION_DAYS
::: tempest_fastapi_sdk.metrics.product.MAX_PRODUCT_RETENTION_DAYS
::: tempest_fastapi_sdk.metrics.rollup.LatencyRollup
::: tempest_fastapi_sdk.metrics.rollup.LatencySummaryMixin
::: tempest_fastapi_sdk.metrics.rollup.canonical_labels_hash
::: tempest_fastapi_sdk.metrics.rollup.LATENCY_KEY_MAX_LENGTH
::: tempest_fastapi_sdk.metrics.rollup.READ_PARTITION_ROWS
::: tempest_fastapi_sdk.metrics.rollup.THREAD_MERGE_MIN_WINDOWS
::: tempest_fastapi_sdk.metrics.probes.HostResourceProbe
::: tempest_fastapi_sdk.metrics.probes.ProcessResourceProbe
::: tempest_fastapi_sdk.metrics.probes.RedisInfoProbe
::: tempest_fastapi_sdk.metrics.probes.RedisInfoClient
::: tempest_fastapi_sdk.metrics.probes.RedisInfoFieldEnum
::: tempest_fastapi_sdk.metrics.probes.HOST_CPU_KEY
::: tempest_fastapi_sdk.metrics.probes.HOST_MEMORY_KEY
::: tempest_fastapi_sdk.metrics.probes.HOST_DISK_KEY
::: tempest_fastapi_sdk.metrics.probes.PROCESS_CPU_KEY
::: tempest_fastapi_sdk.metrics.probes.PROCESS_RSS_KEY
::: tempest_fastapi_sdk.metrics.probes.DEFAULT_HOST_INTERVAL_SECONDS
::: tempest_fastapi_sdk.metrics.probes.DEFAULT_PROCESS_INTERVAL_SECONDS
::: tempest_fastapi_sdk.metrics.probes.DEFAULT_REDIS_INFO_INTERVAL_SECONDS
::: tempest_fastapi_sdk.metrics.probes.DEFAULT_REDIS_INFO_FIELDS

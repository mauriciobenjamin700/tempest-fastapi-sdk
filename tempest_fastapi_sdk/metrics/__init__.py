"""Pluggable metric sinks shared by every SDK measurer.

:class:`MetricSink` is the protocol; :class:`PrometheusSink` writes to a
``prometheus-client`` registry (``[prometheus]`` extra, imported when the
sink is built), :class:`FanOutSink` forwards to several sinks, and
:class:`RecordingSink` keeps calls in memory for tests.
:class:`DependencyMetrics` measures calls to external dependencies (an
``httpx`` transport, or a block) into any sink. The package imports without
any extra.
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
    "DEPENDENCY_KEY_FAMILY",
    "EXEMPLAR_MAX_CHARS",
    "NO_STATUS_CLASS",
    "OUTCOME_LABEL",
    "SINK_LOGGER_NAME",
    "DependencyMetrics",
    "FanOutSink",
    "GaugeRecord",
    "MetricOutcomeEnum",
    "MetricRecord",
    "MetricSink",
    "PrometheusSink",
    "RecordingSink",
    "metric_name_for",
    "outcome_for_exception",
    "report_sink_failure",
]

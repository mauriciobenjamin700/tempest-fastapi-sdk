"""Pluggable metric sinks shared by every SDK measurer.

:class:`MetricSink` is the protocol; :class:`PrometheusSink` writes to a
``prometheus-client`` registry (``[prometheus]`` extra, imported when the
sink is built), :class:`FanOutSink` forwards to several sinks, and
:class:`RecordingSink` keeps calls in memory for tests. The package imports
without any extra.
"""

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
    "EXEMPLAR_MAX_CHARS",
    "OUTCOME_LABEL",
    "SINK_LOGGER_NAME",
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

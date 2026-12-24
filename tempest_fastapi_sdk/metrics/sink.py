"""Metric sinks: the protocol every measurer writes to, and its basic writers.

Re-exported from :mod:`tempest_common.metrics.sink` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.metrics.sink``, the
module whose code reads it.
"""

from tempest_common.metrics.sink import SINK_LOGGER_NAME as SINK_LOGGER_NAME
from tempest_common.metrics.sink import FanOutSink as FanOutSink
from tempest_common.metrics.sink import GaugeRecord as GaugeRecord
from tempest_common.metrics.sink import MetricOutcomeEnum as MetricOutcomeEnum
from tempest_common.metrics.sink import MetricRecord as MetricRecord
from tempest_common.metrics.sink import MetricSink as MetricSink
from tempest_common.metrics.sink import RecordingSink as RecordingSink
from tempest_common.metrics.sink import outcome_for_exception as outcome_for_exception
from tempest_common.metrics.sink import report_sink_failure as report_sink_failure

__all__: list[str] = [
    "SINK_LOGGER_NAME",
    "FanOutSink",
    "GaugeRecord",
    "MetricOutcomeEnum",
    "MetricRecord",
    "MetricSink",
    "RecordingSink",
    "outcome_for_exception",
    "report_sink_failure",
]

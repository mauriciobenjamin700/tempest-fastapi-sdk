"""A :class:`~tempest_fastapi_sdk.metrics.MetricSink` over ``prometheus-client``.

Re-exported from :mod:`tempest_common.metrics.prometheus` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.metrics.prometheus``, the
module whose code reads it.

The ``[prometheus]`` extra is imported when the sink is built, not here.
"""

from tempest_common.metrics.prometheus import EXEMPLAR_MAX_CHARS as EXEMPLAR_MAX_CHARS
from tempest_common.metrics.prometheus import OUTCOME_LABEL as OUTCOME_LABEL
from tempest_common.metrics.prometheus import PrometheusSink as PrometheusSink
from tempest_common.metrics.prometheus import metric_name_for as metric_name_for

__all__: list[str] = [
    "EXEMPLAR_MAX_CHARS",
    "OUTCOME_LABEL",
    "PrometheusSink",
    "metric_name_for",
]

"""One object that wires a sink into every measurer of a service.

Re-exported from :mod:`tempest_common.metrics.performance` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.metrics.performance``, the
module whose code reads it.
"""

from tempest_common.metrics.performance import (
    AttachableCollector as AttachableCollector,
)
from tempest_common.metrics.performance import (
    BackgroundCollector as BackgroundCollector,
)
from tempest_common.metrics.performance import PerformanceMetrics as PerformanceMetrics

__all__: list[str] = [
    "AttachableCollector",
    "BackgroundCollector",
    "PerformanceMetrics",
]

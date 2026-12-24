"""Measure calls to external dependencies into any metric sink.

Re-exported from :mod:`tempest_common.metrics.dependency` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.metrics.dependency``, the
module whose code reads it.
"""

from tempest_common.metrics.dependency import (
    DEPENDENCY_KEY_FAMILY as DEPENDENCY_KEY_FAMILY,
)
from tempest_common.metrics.dependency import NO_STATUS_CLASS as NO_STATUS_CLASS
from tempest_common.metrics.dependency import DependencyMetrics as DependencyMetrics
from tempest_common.metrics.dependency import (
    _validate_identifier as _validate_identifier,
)

__all__: list[str] = ["DEPENDENCY_KEY_FAMILY", "NO_STATUS_CLASS", "DependencyMetrics"]

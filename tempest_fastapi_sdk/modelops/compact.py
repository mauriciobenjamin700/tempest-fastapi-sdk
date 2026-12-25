"""A model format that needs no inference runtime to read.

Re-exported from :mod:`tempest_modelops.compact` (``tempest-modelops``): every
name below is the object defined there, not a copy. A test that monkeypatches
a module global patches ``tempest_modelops.compact``, the module whose code reads
it.
"""

from tempest_modelops.compact import COMPACT_MAGIC as COMPACT_MAGIC
from tempest_modelops.compact import COMPACT_SCHEMA_VERSION as COMPACT_SCHEMA_VERSION
from tempest_modelops.compact import COMPACT_SUFFIX as COMPACT_SUFFIX
from tempest_modelops.compact import DEFAULT_TOLERANCE as DEFAULT_TOLERANCE
from tempest_modelops.compact import CompactExport as CompactExport
from tempest_modelops.compact import CompactKindEnum as CompactKindEnum
from tempest_modelops.compact import CompactLinkEnum as CompactLinkEnum
from tempest_modelops.compact import CompactTaskEnum as CompactTaskEnum
from tempest_modelops.compact import (
    UnsupportedEstimatorError as UnsupportedEstimatorError,
)
from tempest_modelops.compact import (
    export_sklearn_to_compact as export_sklearn_to_compact,
)
from tempest_modelops.compact import predict_compact as predict_compact
from tempest_modelops.compact import read_compact as read_compact

__all__: list[str] = [
    "COMPACT_MAGIC",
    "COMPACT_SCHEMA_VERSION",
    "COMPACT_SUFFIX",
    "DEFAULT_TOLERANCE",
    "CompactExport",
    "CompactKindEnum",
    "CompactLinkEnum",
    "CompactTaskEnum",
    "UnsupportedEstimatorError",
    "export_sklearn_to_compact",
    "predict_compact",
    "read_compact",
]

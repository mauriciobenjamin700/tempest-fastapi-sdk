"""Structural typing contracts for optional third-party ML objects.

Re-exported from :mod:`tempest_modelops.protocols` (``tempest-modelops``): every
name below is the object defined there, not a copy. A test that monkeypatches
a module global patches ``tempest_modelops.protocols``, the module whose code reads
it.
"""

from tempest_modelops.protocols import HasValues as HasValues
from tempest_modelops.protocols import SklearnEstimator as SklearnEstimator
from tempest_modelops.protocols import (
    SupportsAvailableProviders as SupportsAvailableProviders,
)
from tempest_modelops.protocols import TabularInput as TabularInput
from tempest_modelops.protocols import TorchExampleInput as TorchExampleInput

__all__: list[str] = [
    "HasValues",
    "SklearnEstimator",
    "SupportsAvailableProviders",
    "TabularInput",
    "TorchExampleInput",
]

"""Pluggable backends for feature flags.

Re-exported from :mod:`tempest_common.flags.backends`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.flags.backends``, the module whose code reads it.
"""

from tempest_common.flags.backends import (
    CompositeFeatureFlagBackend as CompositeFeatureFlagBackend,
)
from tempest_common.flags.backends import EnvFeatureFlagBackend as EnvFeatureFlagBackend
from tempest_common.flags.backends import FeatureFlagBackend as FeatureFlagBackend
from tempest_common.flags.backends import (
    MemoryFeatureFlagBackend as MemoryFeatureFlagBackend,
)
from tempest_common.flags.backends import (
    RedisFeatureFlagBackend as RedisFeatureFlagBackend,
)
from tempest_common.flags.backends import coerce_flag as coerce_flag

__all__: list[str] = [
    "CompositeFeatureFlagBackend",
    "EnvFeatureFlagBackend",
    "FeatureFlagBackend",
    "MemoryFeatureFlagBackend",
    "RedisFeatureFlagBackend",
    "coerce_flag",
]

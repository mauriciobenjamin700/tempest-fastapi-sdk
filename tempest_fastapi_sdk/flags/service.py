"""The :class:`FeatureFlags` service over a pluggable backend.

Re-exported from :mod:`tempest_common.flags.service`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.flags.service``, the module whose code reads it.
"""

from tempest_common.flags.service import FeatureFlags as FeatureFlags

__all__: list[str] = [
    "FeatureFlags",
]

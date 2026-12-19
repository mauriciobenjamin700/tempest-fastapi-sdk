"""Lazily-built, thread-shared model lifecycle.

Re-exported from :mod:`tempest_common.lifecycle.model` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.lifecycle.model``, the
module whose code reads it.
"""

from tempest_common.lifecycle.model import ModelLifecycle as ModelLifecycle

__all__: list[str] = [
    "ModelLifecycle",
]

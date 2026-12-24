"""Runtime type validation of a function's arguments and return.

Re-exported from :mod:`tempest_common.utils.runtime_types` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.utils.runtime_types``, the
module whose code reads it.
"""

from tempest_common.utils.runtime_types import (
    require_annotations as require_annotations,
)
from tempest_common.utils.runtime_types import strict_types as strict_types
from tempest_common.utils.runtime_types import typed as typed

__all__: list[str] = [
    "require_annotations",
    "strict_types",
    "typed",
]

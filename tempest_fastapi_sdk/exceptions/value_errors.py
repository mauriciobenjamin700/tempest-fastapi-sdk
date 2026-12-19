"""``ValueError`` subclass that carries a localizable code.

Re-exported from :mod:`tempest_common.errors.value_errors`
(``tempest-common``). Every name below is the object defined there, not a copy.
A test that monkeypatches a module global patches
``tempest_common.errors.value_errors``, the module whose code reads it.
"""

from tempest_common.errors.value_errors import (
    ValidationValueError as ValidationValueError,
)

__all__: list[str] = [
    "ValidationValueError",
]

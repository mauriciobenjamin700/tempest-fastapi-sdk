"""Constant-time comparison of text that may come from a client.

Re-exported from :mod:`tempest_common.security.constant_time`
(``tempest-common``). Every name below is the object defined there, not a copy.
A test that monkeypatches a module global patches
``tempest_common.security.constant_time``, the module whose code reads it.
"""

from tempest_common.security.constant_time import (
    constant_time_equal as constant_time_equal,
)

__all__: list[str] = [
    "constant_time_equal",
]

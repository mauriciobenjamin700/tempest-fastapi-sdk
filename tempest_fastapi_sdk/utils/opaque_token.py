"""Single-use opaque tokens hashed at rest.

Re-exported from :mod:`tempest_common.security.opaque_token`
(``tempest-common``). Every name below is the object defined there, not a copy.
A test that monkeypatches a module global patches
``tempest_common.security.opaque_token``, the module whose code reads it.
"""

from tempest_common.security.opaque_token import (
    generate_opaque_token as generate_opaque_token,
)
from tempest_common.security.opaque_token import hash_opaque_token as hash_opaque_token
from tempest_common.security.opaque_token import (
    verify_opaque_token as verify_opaque_token,
)

__all__: list[str] = [
    "generate_opaque_token",
    "hash_opaque_token",
    "verify_opaque_token",
]

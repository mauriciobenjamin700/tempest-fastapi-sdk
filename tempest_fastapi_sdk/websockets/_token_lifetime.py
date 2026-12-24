"""Bound a socket's lifetime to the ``exp`` of the token that opened it.

Re-exported from :mod:`tempest_common.security.token_lifetime` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.security.token_lifetime``,
the module whose code reads it.

The WebSocket routers close with ``4401`` at the deadline read here.
"""

from tempest_common.security.token_lifetime import token_deadline as token_deadline
from tempest_common.security.token_lifetime import (
    unverified_jwt_expiry as unverified_jwt_expiry,
)

__all__: list[str] = [
    "token_deadline",
    "unverified_jwt_expiry",
]

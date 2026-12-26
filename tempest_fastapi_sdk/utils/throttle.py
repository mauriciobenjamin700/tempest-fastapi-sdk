"""Backend-agnostic fixed-window attempt throttle.

Re-exported from :mod:`tempest_common.security.throttle`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.security.throttle``, the module whose code reads it.

The common code raises ``TooManyRequestsError`` through
``tempest_common.errors.make_error``. This module registers the SDK
exceptions on import (``register_extracted_errors``), so importing it alone
raises the SDK classes without loading FastAPI until one is raised.
"""

from tempest_common.security.throttle import AttemptThrottle as AttemptThrottle
from tempest_common.security.throttle import BlockedKey as BlockedKey
from tempest_common.security.throttle import (
    InMemoryThrottleBackend as InMemoryThrottleBackend,
)
from tempest_common.security.throttle import ThrottleBackend as ThrottleBackend
from tempest_common.security.throttle import ThrottleStatus as ThrottleStatus
from tempest_common.security.throttle import login_throttle_key as login_throttle_key

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

register_extracted_errors("tempest_common.security")

__all__: list[str] = [
    "AttemptThrottle",
    "BlockedKey",
    "InMemoryThrottleBackend",
    "ThrottleBackend",
    "ThrottleStatus",
    "login_throttle_key",
]

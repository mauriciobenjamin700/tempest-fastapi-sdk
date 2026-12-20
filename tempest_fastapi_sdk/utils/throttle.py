"""Backend-agnostic fixed-window attempt throttle.

Re-exported from :mod:`tempest_common.security.throttle`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.security.throttle``, the module whose code reads it.

The common code raises ``TooManyRequestsError`` through
``tempest_common.errors.make_error``. This module registers the SDK
exceptions on import (``register_common_error_classes``), so importing it
alone keeps raising the SDK classes it raised before.
"""

from tempest_common.security.throttle import AttemptThrottle as AttemptThrottle
from tempest_common.security.throttle import (
    InMemoryThrottleBackend as InMemoryThrottleBackend,
)
from tempest_common.security.throttle import ThrottleBackend as ThrottleBackend
from tempest_common.security.throttle import ThrottleStatus as ThrottleStatus
from tempest_common.security.throttle import login_throttle_key as login_throttle_key

from tempest_fastapi_sdk.exceptions._common_errors import (
    register_common_error_classes,
)

register_common_error_classes()

__all__: list[str] = [
    "AttemptThrottle",
    "InMemoryThrottleBackend",
    "ThrottleBackend",
    "ThrottleStatus",
    "login_throttle_key",
]

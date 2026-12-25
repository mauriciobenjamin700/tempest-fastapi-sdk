"""A host bridge that forwards every call to an agent over HTTP.

Re-exported from :mod:`tempest_hostbridge.remote` (``tempest-hostbridge``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_hostbridge.remote``, the module
whose code reads it.
"""

from tempest_hostbridge.remote import (
    DEFAULT_REMOTE_CONNECT_TIMEOUT as DEFAULT_REMOTE_CONNECT_TIMEOUT,
)
from tempest_hostbridge.remote import (
    DEFAULT_REMOTE_REQUEST_TIMEOUT as DEFAULT_REMOTE_REQUEST_TIMEOUT,
)
from tempest_hostbridge.remote import (
    DEFAULT_REMOTE_TIMEOUT_MARGIN as DEFAULT_REMOTE_TIMEOUT_MARGIN,
)
from tempest_hostbridge.remote import RemoteHostBridge as RemoteHostBridge

__all__: list[str] = [
    "DEFAULT_REMOTE_CONNECT_TIMEOUT",
    "DEFAULT_REMOTE_REQUEST_TIMEOUT",
    "DEFAULT_REMOTE_TIMEOUT_MARGIN",
    "RemoteHostBridge",
]

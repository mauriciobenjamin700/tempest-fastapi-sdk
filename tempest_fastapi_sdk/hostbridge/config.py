"""The knobs the host bridge reads, as a plain frozen value object.

Re-exported from :mod:`tempest_hostbridge.config` (``tempest-hostbridge``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_hostbridge.config``, the module
whose code reads it.
"""

from tempest_hostbridge.config import DEFAULT_COMMAND_TIMEOUT as DEFAULT_COMMAND_TIMEOUT
from tempest_hostbridge.config import (
    DEFAULT_MAX_FILE_READ_BYTES as DEFAULT_MAX_FILE_READ_BYTES,
)
from tempest_hostbridge.config import HostBridgeConfig as HostBridgeConfig

__all__: list[str] = [
    "DEFAULT_COMMAND_TIMEOUT",
    "DEFAULT_MAX_FILE_READ_BYTES",
    "HostBridgeConfig",
]

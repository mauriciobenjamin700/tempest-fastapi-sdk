"""The in-process bridge: power, commands, files and PDFs of this host.

Re-exported from :mod:`tempest_hostbridge.bridge` (``tempest-hostbridge``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_hostbridge.bridge``, the module
whose code reads it.
"""

from tempest_hostbridge.bridge import MSG_FILE_DELETED as MSG_FILE_DELETED
from tempest_hostbridge.bridge import MSG_FILE_WRITTEN as MSG_FILE_WRITTEN
from tempest_hostbridge.bridge import MSG_LOCK_TRIGGERED as MSG_LOCK_TRIGGERED
from tempest_hostbridge.bridge import MSG_LOGOFF_TRIGGERED as MSG_LOGOFF_TRIGGERED
from tempest_hostbridge.bridge import MSG_RESTART_SCHEDULED as MSG_RESTART_SCHEDULED
from tempest_hostbridge.bridge import MSG_SHUTDOWN_ABORTED as MSG_SHUTDOWN_ABORTED
from tempest_hostbridge.bridge import MSG_SHUTDOWN_SCHEDULED as MSG_SHUTDOWN_SCHEDULED
from tempest_hostbridge.bridge import HostBridge as HostBridge

__all__: list[str] = [
    "MSG_FILE_DELETED",
    "MSG_FILE_WRITTEN",
    "MSG_LOCK_TRIGGERED",
    "MSG_LOGOFF_TRIGGERED",
    "MSG_RESTART_SCHEDULED",
    "MSG_SHUTDOWN_ABORTED",
    "MSG_SHUTDOWN_SCHEDULED",
    "HostBridge",
]

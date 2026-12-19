"""Unified logging facade — class wrapper around ``configure_logging``.

Re-exported from :mod:`tempest_common.logging.log` (``tempest-common``). Every
name below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_common.logging.log``, the module whose code
reads it.
"""

from tempest_common.logging.log import LogUtils as LogUtils

__all__: list[str] = [
    "LogUtils",
]

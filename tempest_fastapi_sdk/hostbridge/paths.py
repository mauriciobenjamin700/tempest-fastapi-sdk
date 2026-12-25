"""Translate and confine a path before anything touches the filesystem.

Re-exported from :mod:`tempest_hostbridge.paths` (``tempest-hostbridge``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_hostbridge.paths``, the module
whose code reads it.

``asyncio`` stays bound here because tests replace
``create_subprocess_exec`` through this module's path.
"""

import asyncio as asyncio

from tempest_hostbridge.paths import ensure_path_allowed as ensure_path_allowed
from tempest_hostbridge.paths import to_windows_path as to_windows_path
from tempest_hostbridge.paths import to_wsl_path as to_wsl_path

__all__: list[str] = [
    "ensure_path_allowed",
    "to_windows_path",
    "to_wsl_path",
]

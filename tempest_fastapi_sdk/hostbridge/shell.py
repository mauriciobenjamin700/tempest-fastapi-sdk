"""Run a process on the host and capture what it said.

Re-exported from :mod:`tempest_hostbridge.shell` (``tempest-hostbridge``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_hostbridge.shell``, the module
whose code reads it.

``asyncio`` stays bound here because tests replace
``create_subprocess_exec`` through this module's path.
"""

import asyncio as asyncio

from tempest_hostbridge.shell import CommandResult as CommandResult
from tempest_hostbridge.shell import ps_single_quote as ps_single_quote
from tempest_hostbridge.shell import run_cmd as run_cmd
from tempest_hostbridge.shell import run_powershell as run_powershell
from tempest_hostbridge.shell import run_subprocess as run_subprocess

__all__: list[str] = [
    "CommandResult",
    "ps_single_quote",
    "run_cmd",
    "run_powershell",
    "run_subprocess",
]

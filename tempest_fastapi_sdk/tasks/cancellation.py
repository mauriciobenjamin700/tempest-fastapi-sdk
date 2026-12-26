"""Stopping work that is already running, in another process.

Re-exported from :mod:`tempest_workers.tasks.cancellation`
(``tempest-workers``). Every name below is the object defined there, not
a copy. A test that monkeypatches a module global patches that module, whose
code reads it.
"""

from tempest_workers.tasks.cancellation import (
    DEFAULT_POLL_SECONDS as DEFAULT_POLL_SECONDS,
)
from tempest_workers.tasks.cancellation import (
    StageInterruptedError as StageInterruptedError,
)
from tempest_workers.tasks.cancellation import run_cancellable as run_cancellable

__all__: list[str] = [
    "DEFAULT_POLL_SECONDS",
    "StageInterruptedError",
    "run_cancellable",
]

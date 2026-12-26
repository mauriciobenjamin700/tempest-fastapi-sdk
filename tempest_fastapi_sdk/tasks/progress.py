"""A percentage for work that has no percentage of its own.

Re-exported from :mod:`tempest_workers.tasks.progress`
(``tempest-workers``). Every name below is the object defined there, not
a copy. A test that monkeypatches a module global patches that module, whose
code reads it.
"""

from tempest_workers.tasks.cancellation import (
    DEFAULT_POLL_SECONDS as DEFAULT_POLL_SECONDS,
)
from tempest_workers.tasks.cancellation import run_cancellable as run_cancellable
from tempest_workers.tasks.progress import Phase as Phase
from tempest_workers.tasks.progress import PhasePlan as PhasePlan
from tempest_workers.tasks.progress import ProgressSink as ProgressSink
from tempest_workers.tasks.progress import ProgressTracker as ProgressTracker
from tempest_workers.tasks.progress import ResultT as ResultT

__all__: list[str] = [
    "Phase",
    "PhasePlan",
    "ProgressSink",
    "ProgressTracker",
]

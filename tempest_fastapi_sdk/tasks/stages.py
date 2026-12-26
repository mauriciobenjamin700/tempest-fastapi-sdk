"""Several independent stages of work, tracked on the record itself.

Re-exported from :mod:`tempest_workers.tasks.stages`
(``tempest-workers``). Every name below is the object defined there, not
a copy. A test that monkeypatches a module global patches that module, whose
code reads it.
"""

from tempest_workers.tasks.stages import (
    RUNNING_STAGE_STATUSES as RUNNING_STAGE_STATUSES,
)
from tempest_workers.tasks.stages import (
    TERMINAL_STAGE_STATUSES as TERMINAL_STAGE_STATUSES,
)
from tempest_workers.tasks.stages import StageColumns as StageColumns
from tempest_workers.tasks.stages import StageMap as StageMap
from tempest_workers.tasks.stages import StageStatusEnum as StageStatusEnum

__all__: list[str] = [
    "RUNNING_STAGE_STATUSES",
    "TERMINAL_STAGE_STATUSES",
    "StageColumns",
    "StageMap",
    "StageStatusEnum",
]

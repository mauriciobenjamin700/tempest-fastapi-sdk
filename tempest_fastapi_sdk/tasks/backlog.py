"""Queue depth gauges for a task queue or a raw TaskIQ broker.

Re-exported from :mod:`tempest_workers.tasks.backlog`
(``tempest-workers``). Every name below is the object defined there, not
a copy. A test that monkeypatches a module global patches that module, whose
code reads it.
"""

from tempest_workers.tasks.backlog import BACKLOG_KEY as BACKLOG_KEY
from tempest_workers.tasks.backlog import (
    DEFAULT_BACKLOG_INTERVAL_SECONDS as DEFAULT_BACKLOG_INTERVAL_SECONDS,
)
from tempest_workers.tasks.backlog import OLDEST_AGE_KEY as OLDEST_AGE_KEY
from tempest_workers.tasks.backlog import PENDING_KEY as PENDING_KEY
from tempest_workers.tasks.backlog import QueueBacklogProbe as QueueBacklogProbe
from tempest_workers.tasks.backlog import QueueBacklogSample as QueueBacklogSample

__all__: list[str] = [
    "BACKLOG_KEY",
    "DEFAULT_BACKLOG_INTERVAL_SECONDS",
    "OLDEST_AGE_KEY",
    "PENDING_KEY",
    "QueueBacklogProbe",
    "QueueBacklogSample",
]

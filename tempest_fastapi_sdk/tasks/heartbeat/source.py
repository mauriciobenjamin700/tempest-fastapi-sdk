"""The schedule source behind the scheduler heartbeat.

Re-exported from :mod:`tempest_workers.tasks.heartbeat.source`
(``tempest-workers``). Every name below is the defined there, not a copy. A test that monkeypatches a module global patches
that module, whose code reads it.
"""

from tempest_workers.tasks.heartbeat.source import (
    HEARTBEAT_SCHEDULE_ID as HEARTBEAT_SCHEDULE_ID,
)
from tempest_workers.tasks.heartbeat.source import (
    HEARTBEAT_TASK_NAME as HEARTBEAT_TASK_NAME,
)
from tempest_workers.tasks.heartbeat.source import (
    HeartbeatScheduleSource as HeartbeatScheduleSource,
)
from tempest_workers.tasks.heartbeat.source import HeartbeatWriter as HeartbeatWriter

__all__: list[str] = [
    "HeartbeatScheduleSource",
]

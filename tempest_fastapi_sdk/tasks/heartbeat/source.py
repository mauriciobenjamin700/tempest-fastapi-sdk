"""The schedule source behind the scheduler heartbeat.

Re-exported from :mod:`tempest_workers.tasks.heartbeat.source`
(``tempest-workers``). Every name below is the object defined there, not
a copy. A test that monkeypatches a module global patches that module, whose
code reads it.
"""

from tempest_workers.tasks.heartbeat import (
    HEARTBEAT_SCHEDULE_ID as HEARTBEAT_SCHEDULE_ID,
)
from tempest_workers.tasks.heartbeat import HEARTBEAT_TASK_NAME as HEARTBEAT_TASK_NAME
from tempest_workers.tasks.heartbeat.files import HeartbeatWriter as HeartbeatWriter
from tempest_workers.tasks.heartbeat.source import (
    HeartbeatScheduleSource as HeartbeatScheduleSource,
)

__all__: list[str] = [
    "HeartbeatScheduleSource",
]

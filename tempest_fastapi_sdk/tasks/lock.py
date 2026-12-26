"""Single-firing for a scheduler that runs inside the web process.

Re-exported from :mod:`tempest_workers.tasks.lock`
(``tempest-workers``). Every name below is the defined there, not a copy. A test that monkeypatches a module global patches
that module, whose code reads it.
"""

from tempest_workers.tasks.lock import DEFAULT_LOCK_NAME as DEFAULT_LOCK_NAME
from tempest_workers.tasks.lock import (
    DEFAULT_LOCK_TTL_SECONDS as DEFAULT_LOCK_TTL_SECONDS,
)
from tempest_workers.tasks.lock import RedisLockClient as RedisLockClient
from tempest_workers.tasks.lock import RedisLockHandle as RedisLockHandle
from tempest_workers.tasks.lock import RedisSchedulerLock as RedisSchedulerLock
from tempest_workers.tasks.lock import SchedulerLock as SchedulerLock
from tempest_workers.tasks.lock import safe_exc_info as safe_exc_info

__all__: list[str] = [
    "DEFAULT_LOCK_NAME",
    "DEFAULT_LOCK_TTL_SECONDS",
    "RedisLockClient",
    "RedisLockHandle",
    "RedisSchedulerLock",
    "SchedulerLock",
]

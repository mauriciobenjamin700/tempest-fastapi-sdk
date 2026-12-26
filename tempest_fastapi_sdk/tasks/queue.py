"""``TaskQueue`` — a typed facade over TaskIQ (tasks + scheduler).

The code lives in :mod:`tempest_workers.tasks.queue`
(``tempest-workers``). :class:`TaskQueue` adds only the FastAPI adapter
:attr:`~tempest_fastapi_sdk.core.lifespan.LifespanDependencyMixin.lifespan_dependency`;
a test that monkeypatches a module global patches the ``tempest_workers`` one.
"""

from __future__ import annotations

from tempest_workers.tasks.by_name import enqueue_by_name as enqueue_by_name
from tempest_workers.tasks.cron import normalize_schedule as normalize_schedule
from tempest_workers.tasks.heartbeat.files import HeartbeatLoop as HeartbeatLoop
from tempest_workers.tasks.lock import (
    DEFAULT_LOCK_TTL_SECONDS as DEFAULT_LOCK_TTL_SECONDS,
)
from tempest_workers.tasks.lock import SchedulerLock as SchedulerLock
from tempest_workers.tasks.observability import (
    make_registered_labels_middleware as make_registered_labels_middleware,
)
from tempest_workers.tasks.queue import DEFAULT_RESULT_PREFIX as DEFAULT_RESULT_PREFIX
from tempest_workers.tasks.queue import (
    DEFAULT_RESULT_SERIALIZER as DEFAULT_RESULT_SERIALIZER,
)
from tempest_workers.tasks.queue import (
    DEFAULT_RESULT_TTL_SECONDS as DEFAULT_RESULT_TTL_SECONDS,
)
from tempest_workers.tasks.queue import Hook as Hook
from tempest_workers.tasks.queue import HookT as HookT
from tempest_workers.tasks.queue import LifecycleResource as LifecycleResource
from tempest_workers.tasks.queue import LifecycleScope as LifecycleScope
from tempest_workers.tasks.queue import P as P
from tempest_workers.tasks.queue import R as R
from tempest_workers.tasks.queue import ResultSerializer as ResultSerializer
from tempest_workers.tasks.queue import Task as Task
from tempest_workers.tasks.queue import TaskIQSettingsLike as TaskIQSettingsLike
from tempest_workers.tasks.queue import TaskQueue as _TaskQueue
from tempest_workers.tasks.undeliverable import (
    install_undeliverable_guard as install_undeliverable_guard,
)

from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin


class TaskQueue(_TaskQueue, LifespanDependencyMixin["TaskQueue"]):
    """The ``tempest-workers`` class of this name, with ``lifespan_dependency``."""


__all__: list[str] = [
    "Hook",
    "LifecycleResource",
    "LifecycleScope",
    "ResultSerializer",
    "Task",
    "TaskQueue",
]

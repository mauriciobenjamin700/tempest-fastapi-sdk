"""TaskIQ-backed periodic task scheduler manager.

The code lives in :mod:`tempest_workers.tasks.scheduler`
(``tempest-workers``). :class:`AsyncTaskScheduler` adds only the FastAPI adapter
:attr:`~tempest_fastapi_sdk.core.lifespan.LifespanDependencyMixin.lifespan_dependency`;
a test that monkeypatches a module global patches the ``tempest_workers`` one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tempest_workers.tasks.scheduler import AsyncTaskScheduler as _AsyncTaskScheduler
from tempest_workers.tasks.scheduler import normalize_schedule as normalize_schedule
from tempest_workers.tasks.scheduler import spawn_background as spawn_background

from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin

if TYPE_CHECKING:
    pass


class AsyncTaskScheduler(
    _AsyncTaskScheduler, LifespanDependencyMixin["TaskiqScheduler"]
):
    """The ``tempest-workers`` class of this name, with ``lifespan_dependency``."""


__all__: list[str] = [
    "AsyncTaskScheduler",
]

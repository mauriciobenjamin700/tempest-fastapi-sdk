"""Async FastStream broker manager mirroring AsyncRedisManager.

The code lives in :mod:`tempest_workers.queue.manager`
(``tempest-workers``). :class:`AsyncQueueManager` adds only the FastAPI adapter
:attr:`~tempest_fastapi_sdk.core.lifespan.LifespanDependencyMixin.lifespan_dependency`;
a test that monkeypatches a module global patches the ``tempest_workers`` one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tempest_workers.queue.manager import AsyncQueueManager as _AsyncQueueManager

from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin

if TYPE_CHECKING:
    pass


class AsyncQueueManager(
    _AsyncQueueManager, LifespanDependencyMixin["BrokerUsecase[Any, Any]"]
):
    """The ``tempest-workers`` class of this name, with ``lifespan_dependency``."""


__all__: list[str] = [
    "AsyncQueueManager",
]

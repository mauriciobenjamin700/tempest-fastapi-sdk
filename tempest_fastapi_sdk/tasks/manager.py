"""Async TaskIQ broker manager mirroring AsyncRedisManager.

The code lives in :mod:`tempest_workers.tasks.manager`
(``tempest-workers``). :class:`AsyncTaskBrokerManager` adds only the FastAPI adapter
:attr:`~tempest_fastapi_sdk.core.lifespan.LifespanDependencyMixin.lifespan_dependency`;
a test that monkeypatches a module global patches the ``tempest_workers`` one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeAlias

from tempest_workers.tasks.manager import (
    AsyncTaskBrokerManager as _AsyncTaskBrokerManager,
)

from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin

if TYPE_CHECKING:
    from taskiq import AsyncBroker

_Resource: TypeAlias = "AsyncBroker"


class AsyncTaskBrokerManager(
    _AsyncTaskBrokerManager, LifespanDependencyMixin[_Resource]
):
    """The ``tempest-workers`` class of this name, with ``lifespan_dependency``."""


__all__: list[str] = [
    "AsyncTaskBrokerManager",
]

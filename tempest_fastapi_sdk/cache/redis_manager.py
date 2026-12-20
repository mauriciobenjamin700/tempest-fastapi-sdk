"""Async Redis connection manager with FastAPI lifespan dependency (#1104).

The framework-free implementation lives in
:class:`tempest_common.cache.AsyncRedisManager`. This subclass adds only
:class:`~tempest_fastapi_sdk.core.lifespan.LifespanDependencyMixin` so
applications can wire ``redis_manager.lifespan_dependency`` into FastAPI.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tempest_common.cache.redis_manager import (
    AsyncRedisManager as CommonAsyncRedisManager,
)
from tempest_common.cache.redis_manager import (
    _LiveRedisClientProxy as _LiveRedisClientProxy,
)
from tempest_common.cache.redis_manager import (
    _require_redis as _require_redis,
)

from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin

if TYPE_CHECKING:
    from redis.asyncio import Redis  # noqa: F401


class AsyncRedisManager(CommonAsyncRedisManager, LifespanDependencyMixin["Redis"]):
    """Manage a single async Redis client with FastAPI lifespan integration.

    Inherits the full connection lifecycle from
    :class:`tempest_common.cache.AsyncRedisManager` and adds
    :attr:`~tempest_fastapi_sdk.core.lifespan.LifespanDependencyMixin.lifespan_dependency`
    for FastAPI ``Depends(..., scope="lifespan")``.
    """


__all__: list[str] = [
    "AsyncRedisManager",
]

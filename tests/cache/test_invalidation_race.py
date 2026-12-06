"""Concurrency tests for ``CacheInvalidator`` and ``@cached`` writes (#998).

The interleavings are forced with :class:`asyncio.Event` handshakes, not
with sleeps: the invalidator talks to Redis through a proxy that, after
its ``n``-th command returns, releases a concurrent ``@cached`` write and
waits for it to finish before handing the result back.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from tempest_fastapi_sdk.cache import (
    AsyncRedisManager,
    CacheInvalidator,
    cached,
    tag_registry_key,
)

fakeredis = pytest.importorskip("fakeredis")

PREFIX: str = "users:"
TAG: str = "users"


class _PausingClient:
    """Redis client proxy that runs a hook after the ``n``-th command."""

    def __init__(
        self,
        inner: Any,
        *,
        pause_after: int,
        hook: Callable[[], Awaitable[None]],
    ) -> None:
        """Wrap ``inner``.

        Args:
            inner (Any): The real (fake) Redis client.
            pause_after (int): The 1-based command count after which the
                hook runs.
            hook (Callable[[], Awaitable[None]]): The interleaved work.
        """
        self._inner: Any = inner
        self._pause_after: int = pause_after
        self._hook: Callable[[], Awaitable[None]] = hook
        self.calls: int = 0

    def __getattr__(self, name: str) -> Any:
        """Return ``inner``'s attribute, pausing after awaited commands.

        Args:
            name (str): The attribute name.

        Returns:
            Any: The attribute, wrapped when it is callable.
        """
        attr: Any = getattr(self._inner, name)
        if not callable(attr):
            return attr

        def command(*args: Any, **kwargs: Any) -> Any:
            result: Any = attr(*args, **kwargs)
            if not inspect.isawaitable(result):
                return result
            return self._await(result)

        return command

    async def _await(self, pending: Awaitable[Any]) -> Any:
        """Await one command and run the hook after the ``n``-th.

        Args:
            pending (Awaitable[Any]): The command's awaitable.

        Returns:
            Any: The command's result.
        """
        result: Any = await pending
        self.calls += 1
        if self.calls == self._pause_after:
            await self._hook()
        return result


def _manager(client: Any) -> AsyncRedisManager:
    """Build a manager bound to ``client``.

    Args:
        client (Any): The Redis client the manager hands out.

    Returns:
        AsyncRedisManager: The manager.
    """
    manager = AsyncRedisManager("redis://fake:6379/0")
    manager._client = client
    return manager


@pytest.mark.parametrize("pause_after", [1, 2, 3])
async def test_entry_written_during_purge_stays_invalidatable(
    pause_after: int,
) -> None:
    """A write that lands mid-purge keeps its registration.

    On the three-step purge (``SUNION``, ``DEL`` members, ``DEL``
    registries) a write released after step 1 or 2 was registered in a
    set the purge then deleted, so the entry outlived every later
    invalidation (``ttl=0`` never expires it).
    """
    server = fakeredis.FakeServer()
    writer_client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
    writer = _manager(writer_client)
    release = asyncio.Event()
    written = asyncio.Event()

    @cached(writer, ttl=0, key_prefix=PREFIX, tags=[TAG])
    async def load(user_id: int) -> int:
        return user_id

    await load(1)

    async def concurrent_write() -> None:
        await release.wait()
        await load(2)
        written.set()

    async def hook() -> None:
        release.set()
        await written.wait()

    proxy = _PausingClient(
        fakeredis.aioredis.FakeRedis(server=server, decode_responses=True),
        pause_after=pause_after,
        hook=hook,
    )
    invalidator = CacheInvalidator(_manager(proxy), key_prefix=PREFIX)
    write_task = asyncio.create_task(concurrent_write())
    await invalidator.invalidate_tag(TAG)
    release.set()
    await write_task

    registry = tag_registry_key(PREFIX, TAG)
    entries: list[str] = [
        key async for key in writer_client.scan_iter(f"{PREFIX}*") if "__" not in key
    ]
    members: set[str] = await writer_client.smembers(registry)
    assert set(entries) <= members

    await CacheInvalidator(writer, key_prefix=PREFIX).invalidate_tag(TAG)
    leftover: list[str] = [
        key async for key in writer_client.scan_iter(f"{PREFIX}*") if "__" not in key
    ]
    assert leftover == []


class _FailingPipeline:
    """Pipeline proxy whose ``execute`` fails like a dropped connection."""

    def __init__(self, inner: Any) -> None:
        """Wrap ``inner``.

        Args:
            inner (Any): The real pipeline.
        """
        self._inner: Any = inner

    def __getattr__(self, name: str) -> Any:
        """Delegate to the wrapped pipeline.

        Args:
            name (str): The attribute name.

        Returns:
            Any: The wrapped pipeline's attribute.
        """
        return getattr(self._inner, name)

    async def execute(self) -> list[Any]:
        """Fail before anything reaches the server.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError("connection dropped")


class _FailingPipelineClient:
    """Client proxy handing out pipelines that fail on ``execute``."""

    def __init__(self, inner: Any) -> None:
        """Wrap ``inner``.

        Args:
            inner (Any): The real (fake) Redis client.
        """
        self._inner: Any = inner

    def __getattr__(self, name: str) -> Any:
        """Delegate to the wrapped client.

        Args:
            name (str): The attribute name.

        Returns:
            Any: The wrapped client's attribute.
        """
        return getattr(self._inner, name)

    def pipeline(self, *args: Any, **kwargs: Any) -> _FailingPipeline:
        """Return a pipeline whose ``execute`` fails.

        Args:
            *args (Any): Forwarded to the real ``pipeline``.
            **kwargs (Any): Forwarded to the real ``pipeline``.

        Returns:
            _FailingPipeline: The failing pipeline.
        """
        return _FailingPipeline(self._inner.pipeline(*args, **kwargs))


async def test_labelled_entry_is_not_stored_without_its_registration() -> None:
    """The entry and its registry memberships are written together.

    With ``SET`` outside the registration transaction, a failure between
    the two left a ``ttl=0`` entry that no invalidation could reach.
    """
    real = fakeredis.aioredis.FakeRedis(decode_responses=True)
    manager = _manager(_FailingPipelineClient(real))

    @cached(manager, ttl=0, key_prefix=PREFIX, tags=[TAG])
    async def load(user_id: int) -> int:
        return user_id

    with pytest.raises(ConnectionError):
        await load(1)
    assert [key async for key in real.scan_iter("*")] == []

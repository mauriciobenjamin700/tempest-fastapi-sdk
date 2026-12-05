"""In-memory stores drop expired keys that are never read again.

Before the sweep, an expired entry left only when the **same** key was read
again. Client-chosen idempotency keys, query strings and message ids mostly
never come back, so a long-lived process kept every one: 20 000 expired
keys stayed 20 000 entries. Each test here fails on that code.
"""

from __future__ import annotations

import pytest

from tempest_fastapi_sdk.api.middlewares.idempotency import (
    CachedResponse,
    MemoryIdempotencyStore,
)
from tempest_fastapi_sdk.api.middlewares.response_cache import (
    MemoryResponseCacheStore,
)

_EXPIRED_KEYS: int = 20_000
_LIVE_KEYS: int = 5


def _response() -> CachedResponse:
    """Return a small cached response.

    Returns:
        CachedResponse: A ``200`` with a short body.
    """
    return CachedResponse(
        status_code=200, headers=[], body=b"{}", media_type="application/json"
    )


async def _fill(store: MemoryIdempotencyStore | MemoryResponseCacheStore) -> None:
    """Write the expired keys, then the live ones, then read a hot key.

    ``ttl_seconds=0`` expires an entry at the instant it is written. The
    thousand reads of one absent key are the traffic that carries the
    sweep; none of them touches an expired key.

    Args:
        store (MemoryIdempotencyStore | MemoryResponseCacheStore): The
            store under test.
    """
    for index in range(_EXPIRED_KEYS):
        await store.set(f"gone:{index}", _response(), ttl_seconds=0)
    for index in range(_LIVE_KEYS):
        await store.set(f"live:{index}", _response(), ttl_seconds=3600)
    for _ in range(1000):
        await store.get("hot")


class TestIdempotencyStoreSweep:
    """``MemoryIdempotencyStore`` keeps only live entries after a sweep."""

    async def test_expired_keys_are_swept(self) -> None:
        store = MemoryIdempotencyStore()
        await _fill(store)
        assert len(store._store) == _LIVE_KEYS
        assert await store.get("live:0") == _response()

    async def test_max_entries_drops_the_oldest(self) -> None:
        store = MemoryIdempotencyStore(max_entries=3)
        for key in ("a", "b", "c", "d"):
            await store.set(key, _response(), ttl_seconds=3600)
        assert await store.get("a") is None
        assert await store.get("d") == _response()
        assert len(store._store) == 3

    async def test_max_entries_drops_expired_before_live(self) -> None:
        store = MemoryIdempotencyStore(max_entries=2)
        await store.set("expired", _response(), ttl_seconds=0)
        await store.set("old", _response(), ttl_seconds=3600)
        await store.set("new", _response(), ttl_seconds=3600)
        assert await store.get("old") == _response()
        assert await store.get("new") == _response()

    def test_max_entries_must_be_positive(self) -> None:
        with pytest.raises(ValueError, match="max_entries"):
            MemoryIdempotencyStore(max_entries=0)


class TestResponseCacheStoreSweep:
    """``MemoryResponseCacheStore`` keeps only live entries after a sweep."""

    async def test_expired_keys_are_swept(self) -> None:
        store = MemoryResponseCacheStore()
        await _fill(store)
        assert len(store._entries) == _LIVE_KEYS

    async def test_max_entries_drops_the_oldest(self) -> None:
        store = MemoryResponseCacheStore(max_entries=2)
        for key in ("a", "b", "c"):
            await store.set(key, _response(), ttl_seconds=3600)
        assert await store.get("a") is None
        assert len(store._entries) == 2

    async def test_overwrite_moves_the_key_to_the_back(self) -> None:
        store = MemoryResponseCacheStore(max_entries=2)
        await store.set("a", _response(), ttl_seconds=3600)
        await store.set("b", _response(), ttl_seconds=3600)
        await store.set("a", _response(), ttl_seconds=3600)
        await store.set("c", _response(), ttl_seconds=3600)
        assert await store.get("b") is None
        assert await store.get("a") == _response()

    def test_max_entries_must_be_positive(self) -> None:
        with pytest.raises(ValueError, match="max_entries"):
            MemoryResponseCacheStore(max_entries=-1)

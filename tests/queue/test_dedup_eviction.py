"""``MemoryDedupStore`` drops expired marks that are never read again.

Message ids are unique by design, so before the sweep a mark left only when
its expiry was checked on a redelivery that, for almost every id, never
comes: 20 000 expired marks stayed 20 000 entries. Each test here fails on
that code.
"""

from __future__ import annotations

import pytest

from tempest_fastapi_sdk.queue import MemoryDedupStore

_EXPIRED_KEYS: int = 20_000
_LIVE_KEYS: int = 5


class TestDedupStoreSweep:
    """``MemoryDedupStore`` keeps only live marks after a sweep."""

    async def test_expired_keys_are_swept(self) -> None:
        store = MemoryDedupStore()
        for index in range(_EXPIRED_KEYS):
            await store.complete(f"gone:{index}", ttl_seconds=0)
        for index in range(_LIVE_KEYS):
            await store.complete(f"live:{index}", ttl_seconds=3600)
        for _ in range(1000):
            await store.release("hot")
        assert len(store.entries) == _LIVE_KEYS

    async def test_max_entries_drops_the_oldest(self) -> None:
        store = MemoryDedupStore(max_entries=2)
        for key in ("a", "b", "c"):
            await store.claim(key, ttl_seconds=3600)
        assert list(store.entries) == ["b", "c"]

    def test_max_entries_must_be_positive(self) -> None:
        with pytest.raises(ValueError, match="max_entries"):
            MemoryDedupStore(max_entries=0)

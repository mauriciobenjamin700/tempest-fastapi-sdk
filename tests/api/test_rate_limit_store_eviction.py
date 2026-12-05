"""``MemoryRateLimitStore`` forgets keys whose window emptied (#949).

Before the sweep, a key was pruned only when the same key came back, so
every IP that hit once and left stayed in memory for the life of the
process.
"""

from __future__ import annotations

import asyncio

import pytest

from tempest_fastapi_sdk.api.middlewares.quota import _GC_EVERY
from tempest_fastapi_sdk.api.middlewares.rate_limit import MemoryRateLimitStore


async def test_expired_keys_are_swept() -> None:
    store = MemoryRateLimitStore()
    for i in range(20_000):
        await store.hit(f"ip:{i}", 100, 0.001)
    await asyncio.sleep(0.02)
    for i in range(10):
        await store.hit(f"live:{i}", 100, 60.0)
    for _ in range(_GC_EVERY):
        await store.hit("live:0", 10**9, 60.0)
    assert set(store._buckets) == {f"live:{i}" for i in range(10)}
    assert set(store._expires_at) == set(store._buckets)


async def test_keys_inside_their_window_survive_the_sweep() -> None:
    store = MemoryRateLimitStore()
    await store.hit("slow", 2, 60.0)
    for _ in range(_GC_EVERY):
        await store.hit("hot", 10**9, 60.0)
    result = await store.hit("slow", 2, 60.0)
    assert result.allowed
    assert result.remaining == 0
    assert not (await store.hit("slow", 2, 60.0)).allowed


async def test_rejected_hit_does_not_extend_the_window() -> None:
    store = MemoryRateLimitStore()
    await store.hit("k", 1, 0.05)
    expires = store._expires_at["k"]
    assert not (await store.hit("k", 1, 0.05)).allowed
    assert store._expires_at["k"] == expires


async def test_max_entries_evicts_the_least_recently_hit_key() -> None:
    store = MemoryRateLimitStore(max_entries=3)
    for key in ("a", "b", "c"):
        await store.hit(key, 1, 60.0)
    assert not (await store.hit("a", 1, 60.0)).allowed
    await store.hit("d", 1, 60.0)
    assert list(store._buckets) == ["c", "a", "d"]
    assert set(store._expires_at) == {"a", "c", "d"}
    assert (await store.hit("b", 1, 60.0)).allowed
    assert len(store._buckets) == 3


async def test_max_entries_never_exceeded_under_a_flood() -> None:
    store = MemoryRateLimitStore(max_entries=100)
    for i in range(5_000):
        await store.hit(f"ip:{i}", 10, 60.0)
        assert len(store._buckets) <= 100
    assert len(store._expires_at) == 100


def test_max_entries_must_be_positive() -> None:
    with pytest.raises(ValueError, match="max_entries"):
        MemoryRateLimitStore(max_entries=0)

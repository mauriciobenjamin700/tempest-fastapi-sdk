"""Tests for block listing and resetting across rate-limit stores and middleware."""

from __future__ import annotations

import asyncio
from typing import Any

import fakeredis.aioredis
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tempest_fastapi_sdk.api.middlewares import (
    BlockListingStore,
    FailOpenRateLimitStore,
    MemoryRateLimitStore,
    RateLimitMiddleware,
    RateLimitResult,
    RateLimitStore,
    RedisRateLimitStore,
)
from tempest_fastapi_sdk.api.middlewares.quota import (
    RateLimitRule,
    StaticRateLimitPolicy,
)
from tempest_fastapi_sdk.utils import BlockKeyKindEnum, BlockRegistry


class _MinimalCountingStore:
    """Custom store implementing only ``RateLimitStore.hit``."""

    async def hit(
        self,
        key: str,
        max_requests: int,
        window_seconds: float,
    ) -> RateLimitResult:
        """Always allow one hit."""
        return RateLimitResult(allowed=True, remaining=max_requests - 1, retry_after=0)


class _BrokenRedis:
    """Minimal Redis stub whose scan and delete fail."""

    async def eval(
        self,
        script: str,
        numkeys: int,
        /,
        *keys_and_args: Any,
    ) -> list[int]:
        """Fail evaluation."""
        raise RuntimeError("redis eval down")

    async def scan_iter(self, match: str | None = None) -> Any:
        """Fail scan immediately."""
        raise RuntimeError("redis scan down")
        yield ""

    async def delete(self, key: str) -> int:
        """Fail delete."""
        raise RuntimeError("redis delete down")


class _EvalOnlyRedis:
    """Redis client matching ``RedisLike`` without ``scan_iter`` or ``delete``."""

    async def eval(
        self,
        script: str,
        numkeys: int,
        /,
        *keys_and_args: Any,
    ) -> list[int]:
        """Return an allowed result."""
        return [1, 1, 0]


async def test_minimal_store_still_satisfies_rate_limit_store_protocol() -> None:
    """Adding ``BlockListingStore`` does not narrow ``RateLimitStore``."""
    store = _MinimalCountingStore()
    assert isinstance(store, RateLimitStore)
    assert not isinstance(store, BlockListingStore)


async def test_memory_store_blocked_does_not_mutate_or_reorder_buckets() -> None:
    """Listing blocked keys neither records a hit nor alters LRU eviction."""
    store = MemoryRateLimitStore(max_entries=2)
    assert store.process_local is True
    assert isinstance(store, BlockListingStore)

    await store.hit("api:first", max_requests=2, window_seconds=30.0)
    await store.hit("api:first", max_requests=2, window_seconds=30.0)
    await store.hit("api:second", max_requests=2, window_seconds=30.0)
    await store.hit("api:second", max_requests=2, window_seconds=30.0)
    ops_before = store._ops
    order_before = list(store._buckets.keys())

    blocked = await store.blocked(max_requests=2, window_seconds=30.0, prefix="api:")
    assert [item.key for item in blocked] == ["api:first", "api:second"]
    assert all(item.attempts == 2 and item.limit == 2 for item in blocked)
    assert store._ops == ops_before
    assert list(store._buckets.keys()) == order_before

    await store.hit("api:third", max_requests=2, window_seconds=30.0)
    assert "api:first" not in store._buckets
    assert "api:second" in store._buckets
    assert "api:third" in store._buckets


async def test_memory_store_prefix_max_keys_and_reset() -> None:
    """Memory store filters by prefix, caps results and resets keys."""
    store = MemoryRateLimitStore()
    for key in ("login:a", "login:b", "login:c", "other:x"):
        await store.hit(key, max_requests=1, window_seconds=60.0)

    filtered = await store.blocked(
        max_requests=1, window_seconds=60.0, prefix="login:", max_keys=2
    )
    assert len(filtered) == 2
    assert all(item.key.startswith("login:") for item in filtered)

    await store.reset("login:a")
    after = await store.blocked(max_requests=1, window_seconds=60.0, prefix="login:")
    assert "login:a" not in {item.key for item in after}


async def test_memory_store_excludes_expired_without_pruning() -> None:
    """Expired entries are ignored by listing without deleting their queue."""
    store = MemoryRateLimitStore()
    await store.hit("api:old", max_requests=1, window_seconds=0.05)
    await asyncio.sleep(0.08)

    assert await store.blocked(max_requests=1, window_seconds=0.05) == []
    assert "api:old" in store._buckets


@pytest.mark.parametrize("decode_responses", [False, True])
async def test_redis_store_lists_without_writing_and_resets(
    decode_responses: bool,
) -> None:
    """Redis store counts live hits with ``TIME``, escapes globs and resets."""
    redis = fakeredis.aioredis.FakeRedis(decode_responses=decode_responses)
    try:
        store = RedisRateLimitStore(redis, namespace="rl", fail_open=True)
        assert store.process_local is False
        assert isinstance(store, BlockListingStore)

        special_key = "api*?:[1].1.1.1"
        await store.hit(special_key, max_requests=2, window_seconds=60.0)
        await store.hit(special_key, max_requests=2, window_seconds=60.0)
        await store.hit("apiX:other", max_requests=2, window_seconds=60.0)
        await store.hit("apiX:other", max_requests=2, window_seconds=60.0)

        before_scores = await redis.zrange(f"rl:{special_key}", 0, -1, withscores=True)
        blocked = await store.blocked(
            max_requests=2, window_seconds=60.0, prefix="api*?:"
        )
        after_scores = await redis.zrange(f"rl:{special_key}", 0, -1, withscores=True)

        assert [item.key for item in blocked] == [special_key]
        assert blocked[0].attempts == 2
        assert blocked[0].limit == 2
        assert blocked[0].retry_after_seconds >= 1
        assert after_scores == before_scores

        await store.reset(special_key)
        assert (
            await store.blocked(max_requests=2, window_seconds=60.0, prefix="api*?:")
            == []
        )
        hit = await store.hit(special_key, max_requests=2, window_seconds=60.0)
        assert hit.allowed is True
    finally:
        await redis.aclose()


async def test_redis_store_raises_on_errors_even_with_fail_open() -> None:
    """Listing and resetting propagate Redis errors even when ``fail_open`` is set."""
    store = RedisRateLimitStore(_BrokenRedis(), fail_open=True)

    with pytest.raises(RuntimeError, match="redis scan down"):
        await store.blocked(max_requests=5, window_seconds=60.0)

    with pytest.raises(RuntimeError, match="redis delete down"):
        await store.reset("api:1.1.1.1")


async def test_redis_store_missing_scan_or_delete_raises_not_implemented() -> None:
    """Clients without scan/delete raise ``NotImplementedError``."""
    store = RedisRateLimitStore(_EvalOnlyRedis())

    with pytest.raises(NotImplementedError):
        await store.blocked(max_requests=5, window_seconds=60.0)

    with pytest.raises(NotImplementedError):
        await store.reset("api:1.1.1.1")


async def test_fail_open_wrapper_delegates_listing_and_reset() -> None:
    """``FailOpenRateLimitStore`` delegates block ops and rejects non-listing stores."""
    inner = MemoryRateLimitStore()
    wrapped = FailOpenRateLimitStore(inner)
    assert wrapped.process_local is True

    await wrapped.hit("api:1", max_requests=1, window_seconds=60.0)
    listed = await wrapped.blocked(max_requests=1, window_seconds=60.0)
    assert [item.key for item in listed] == ["api:1"]
    await wrapped.reset("api:1")
    assert await wrapped.blocked(max_requests=1, window_seconds=60.0) == []

    plain = FailOpenRateLimitStore(_MinimalCountingStore())
    assert plain.process_local is False
    with pytest.raises(NotImplementedError):
        await plain.blocked(max_requests=1, window_seconds=60.0)
    with pytest.raises(NotImplementedError):
        await plain.reset("api:1")


async def test_rate_limit_middleware_blocks_validation_and_registration() -> None:
    """Middleware validates ``name`` / ``policy`` and unblocks via registry."""
    registry = BlockRegistry()
    app = FastAPI()

    with pytest.raises(ValueError, match="name="):
        RateLimitMiddleware(app, blocks=registry)

    with pytest.raises(ValueError, match="policy="):
        RateLimitMiddleware(
            app,
            name="quota",
            policy=StaticRateLimitPolicy([RateLimitRule(5, 60.0)]),
            blocks=registry,
        )

    app.add_middleware(
        RateLimitMiddleware,
        name="public-api",
        max_requests=1,
        window_seconds=60.0,
        trusted_ip_header="x-real-ip",
        blocks=registry,
    )

    @app.get("/items")
    async def items() -> dict[str, bool]:
        return {"ok": True}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        first = await client.get("/items", headers={"x-real-ip": "198.51.100.7"})
        second = await client.get("/items", headers={"x-real-ip": "198.51.100.7"})
        assert first.status_code == 200
        assert second.status_code == 429

        reports = await registry.blocked()
        assert len(reports) == 1
        report = reports[0]
        assert report.name == "public-api"
        assert report.kind is BlockKeyKindEnum.IP
        assert report.process_local is True
        assert [item.key for item in report.keys] == ["public-api:198.51.100.7"]

        released = await registry.release("public-api", "public-api:198.51.100.7")
        assert released is True

        third = await client.get("/items", headers={"x-real-ip": "198.51.100.7"})
        assert third.status_code == 200

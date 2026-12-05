"""Stores suite: the in-memory and Redis stores behind the SDK middlewares.

Each store the middlewares call per request (rate limit, quota,
idempotency, response cache, queue dedup, feature flags) is measured on
both backends at concurrency 1 and 64, next to the raw ``redis-py``
command it boils down to. A retention pass then feeds every in-memory
store unique keys with a 1 s lifetime and counts what each still holds
after the lifetime passed and 1000 more operations ran on one hot key.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from redis.asyncio import Redis

from scripts.bench.ops_runner import Operation, bench_op
from scripts.bench.scenario import OpResult, Suite
from tempest_fastapi_sdk.api.middlewares import (
    CachedResponse,
    MemoryIdempotencyStore,
    MemoryQuotaStore,
    MemoryRateLimitStore,
    MemoryResponseCacheStore,
    RateLimitRule,
)
from tempest_fastapi_sdk.api.middlewares.idempotency import RedisIdempotencyStore
from tempest_fastapi_sdk.api.middlewares.quota import RedisQuotaStore
from tempest_fastapi_sdk.api.middlewares.rate_limit import RedisRateLimitStore
from tempest_fastapi_sdk.api.middlewares.response_cache import RedisResponseCacheStore
from tempest_fastapi_sdk.cache import AsyncRedisManager
from tempest_fastapi_sdk.flags.backends import (
    MemoryFeatureFlagBackend,
    RedisFeatureFlagBackend,
)
from tempest_fastapi_sdk.queue import MemoryDedupStore, RedisDedupStore

AREA: str = "stores"
CONCURRENCIES: tuple[int, ...] = (1, 64)
HOT_LIMIT: int = 1_000_000_000
RULES: tuple[RateLimitRule, ...] = (
    RateLimitRule(max_requests=HOT_LIMIT, window_seconds=60),
)
RESPONSE: CachedResponse = CachedResponse(
    status_code=200,
    headers=[("content-type", "application/json"), ("x-request-id", "abc")],
    body=b'{"id": 1, "name": "bench", "items": [1, 2, 3, 4, 5]}' * 8,
    media_type="application/json",
)

Named = tuple[str, Operation, str]
"""Row name, operation and note."""


def _store_ops(
    rate: Any, quota: Any, idem: Any, cache: Any, dedup: Any, flags: Any
) -> list[Named]:
    """Build the per-store operations shared by both backends.

    Args:
        rate (Any): A rate-limit store.
        quota (Any): A quota store.
        idem (Any): An idempotency store, pre-filled under ``"hot"``.
        cache (Any): A response-cache store, pre-filled under ``"hot"``.
        dedup (Any): A dedup store.
        flags (Any): A feature-flag backend with flag ``"beta"`` set.

    Returns:
        list[Named]: One entry per measured operation.
    """

    async def rate_hit(index: int) -> object:
        """Register one hit on a hot key.

        Args:
            index (int): Operation index (unused).

        Returns:
            object: The decision.
        """
        result: object = await rate.hit("hot", HOT_LIMIT, 60.0)
        return result

    async def quota_consume(index: int) -> object:
        """Charge one request on a hot key.

        Args:
            index (int): Operation index (unused).

        Returns:
            object: The decision.
        """
        result: object = await quota.consume("hot", RULES)
        return result

    async def idem_get(index: int) -> object:
        """Read the cached response under the hot key.

        Args:
            index (int): Operation index (unused).

        Returns:
            object: The cached response.
        """
        result: object = await idem.get("hot")
        return result

    async def idem_set(index: int) -> object:
        """Store a response under a unique key.

        Args:
            index (int): Operation index, part of the key.

        Returns:
            object: ``None``.
        """
        result: object = await idem.set(f"k{index}", RESPONSE, ttl_seconds=60)
        return result

    async def cache_get(index: int) -> object:
        """Read the cached response under the hot key.

        Args:
            index (int): Operation index (unused).

        Returns:
            object: The cached response.
        """
        result: object = await cache.get("hot")
        return result

    async def dedup_claim(index: int) -> object:
        """Claim and complete one unique message id.

        Args:
            index (int): Operation index, part of the id.

        Returns:
            object: ``None``.
        """
        await dedup.claim(f"m{index}", ttl_seconds=60)
        result: object = await dedup.complete(f"m{index}", ttl_seconds=60)
        return result

    async def flag_get(index: int) -> object:
        """Read one feature flag.

        Args:
            index (int): Operation index (unused).

        Returns:
            object: The flag value.
        """
        result: object = await flags.get("beta")
        return result

    return [
        ("rate_limit_hit", rate_hit, "hot key, sliding window 60s"),
        ("quota_consume", quota_consume, "hot key, one rule"),
        ("idempotency_get", idem_get, f"hit, body {len(RESPONSE.body)} B"),
        ("idempotency_set", idem_set, "unique keys, ttl 60s"),
        ("response_cache_get", cache_get, f"hit, body {len(RESPONSE.body)} B"),
        ("dedup_claim_complete", dedup_claim, "unique ids, ttl 60s"),
        ("flag_get", flag_get, "one flag"),
    ]


async def _measure(
    backend: str, ops: list[Named], *, operations: int
) -> list[OpResult]:
    """Run every operation at each concurrency.

    Args:
        backend (str): ``memory`` or ``redis``, prefixed to the row name.
        ops (list[Named]): What to run.
        operations (int): Operations per row.

    Returns:
        list[OpResult]: One row per operation and concurrency.
    """
    results: list[OpResult] = []
    for name, operation, note in ops:
        for concurrency in CONCURRENCIES:
            results.append(
                await bench_op(
                    AREA,
                    f"{backend}_{name}_c{concurrency}",
                    operation,
                    operations=operations,
                    concurrency=concurrency,
                    note=note,
                )
            )
    return results


async def _memory_results(*, operations: int) -> list[OpResult]:
    """Measure the in-memory stores.

    Args:
        operations (int): Operations per row.

    Returns:
        list[OpResult]: Rows.
    """
    idem = MemoryIdempotencyStore()
    await idem.set("hot", RESPONSE, ttl_seconds=3600)
    cache = MemoryResponseCacheStore()
    await cache.set("hot", RESPONSE, ttl_seconds=3600)
    flags = MemoryFeatureFlagBackend({"beta": True})
    ops = _store_ops(
        MemoryRateLimitStore(),
        MemoryQuotaStore(),
        idem,
        cache,
        MemoryDedupStore(),
        flags,
    )
    return await _measure("memory", ops, operations=operations)


async def _redis_results(url: str, *, operations: int) -> list[OpResult]:
    """Measure the Redis stores and the raw commands under them.

    Args:
        url (str): Redis URL.
        operations (int): Operations per row.

    Returns:
        list[OpResult]: Rows.
    """
    manager = AsyncRedisManager(url)
    await manager.connect()
    client: Redis = manager.client
    proxy: Any = manager.client_proxy
    await client.flushdb()
    await client.set("raw:hot", "v" * 64)
    idem = RedisIdempotencyStore(client)
    await idem.set("hot", RESPONSE, ttl_seconds=3600)
    cache = RedisResponseCacheStore(client)
    await cache.set("hot", RESPONSE, ttl_seconds=3600)
    flags = RedisFeatureFlagBackend(client)
    await flags.set("beta", True)

    async def raw_get(index: int) -> object:
        """Run one ``GET`` on the client.

        Args:
            index (int): Operation index (unused).

        Returns:
            object: The value.
        """
        return await client.get("raw:hot")

    async def proxy_get(index: int) -> object:
        """Run one ``GET`` through ``AsyncRedisManager.client_proxy``.

        Args:
            index (int): Operation index (unused).

        Returns:
            object: The value.
        """
        result: object = await proxy.get("raw:hot")
        return result

    async def raw_set(index: int) -> object:
        """Run one ``SET`` with a TTL on a unique key.

        Args:
            index (int): Operation index, part of the key.

        Returns:
            object: The reply.
        """
        return await client.set(f"raw:{index}", "v" * 64, ex=60)

    ops: list[Named] = [
        ("raw_get", raw_get, "redis-py GET baseline, 64 B value"),
        ("proxy_get", proxy_get, "AsyncRedisManager.client_proxy GET"),
        ("raw_set_ex", raw_set, "redis-py SET EX baseline, unique keys"),
        *_store_ops(
            RedisRateLimitStore(client),
            RedisQuotaStore(client),
            idem,
            cache,
            RedisDedupStore(client),
            flags,
        ),
    ]
    try:
        return await _measure("redis", ops, operations=operations)
    finally:
        await client.flushdb()
        await manager.disconnect()


async def _retention_results(*, operations: int) -> list[OpResult]:
    """Feed each in-memory store unique keys with a 1 s life, then count leftovers.

    Args:
        operations (int): Unique keys per store.

    Returns:
        list[OpResult]: One row per store; the note carries the count.
    """
    rate = MemoryRateLimitStore()
    quota = MemoryQuotaStore()
    idem = MemoryIdempotencyStore()
    cache = MemoryResponseCacheStore()
    short_rules = (RateLimitRule(max_requests=10, window_seconds=1),)

    async def rate_unique(index: int) -> object:
        """Hit a fresh key.

        Args:
            index (int): Operation index, part of the key.

        Returns:
            object: The decision.
        """
        return await rate.hit(f"ip{index}", 10, 1.0)

    async def quota_unique(index: int) -> object:
        """Consume on a fresh key.

        Args:
            index (int): Operation index, part of the key.

        Returns:
            object: The decision.
        """
        return await quota.consume(f"ip{index}", short_rules)

    async def idem_unique(index: int) -> object:
        """Store under a fresh key with a 1 s TTL.

        Args:
            index (int): Operation index, part of the key.

        Returns:
            object: ``None``.
        """
        await idem.set(f"k{index}", RESPONSE, ttl_seconds=1)
        return None

    async def cache_unique(index: int) -> object:
        """Store under a fresh key with a 1 s TTL.

        Args:
            index (int): Operation index, part of the key.

        Returns:
            object: ``None``.
        """
        await cache.set(f"k{index}", RESPONSE, ttl_seconds=1)
        return None

    async def rate_hot() -> object:
        """Hit the shared hot key once.

        Returns:
            object: The decision.
        """
        return await rate.hit("hot", HOT_LIMIT, 1.0)

    async def quota_hot() -> object:
        """Consume on the shared hot key once.

        Returns:
            object: The decision.
        """
        return await quota.consume("hot", RULES)

    async def idem_hot() -> object:
        """Read the hot key once.

        Returns:
            object: The cached response or ``None``.
        """
        return await idem.get("hot")

    async def cache_hot() -> object:
        """Read the hot key once.

        Returns:
            object: The cached response or ``None``.
        """
        return await cache.get("hot")

    probes: list[tuple[str, Operation, Callable[[], Awaitable[object]], Any]] = [
        ("rate_limit", rate_unique, rate_hot, lambda: len(rate._buckets)),
        ("quota", quota_unique, quota_hot, lambda: len(quota._expires_at)),
        ("idempotency", idem_unique, idem_hot, lambda: len(idem._store)),
        ("response_cache", cache_unique, cache_hot, lambda: len(cache._entries)),
    ]
    results: list[OpResult] = []
    for name, unique, hot, size in probes:
        row = await bench_op(
            AREA,
            f"memory_{name}_retention",
            unique,
            operations=operations,
            warmup=0,
            note="unique keys, 1s lifetime",
        )
        await asyncio.sleep(1.5)
        for _ in range(1000):
            await hot()
        row.note += f"; keys held after expiry + 1000 hot ops: {size()}"
        results.append(row)
    return results


async def run(env: Mapping[str, str], quick: bool) -> list[OpResult]:
    """Run the stores suite.

    Args:
        env (Mapping[str, str]): Must hold ``BENCH_REDIS_URL``.
        quick (bool): Small N.

    Returns:
        list[OpResult]: Every row.
    """
    memory = 20_000 if quick else 1_000_000
    redis = 2_000 if quick else 100_000
    retention = 20_000 if quick else 1_000_000
    results = await _memory_results(operations=memory)
    results.extend(await _redis_results(env["BENCH_REDIS_URL"], operations=redis))
    results.extend(await _retention_results(operations=retention))
    return results


SUITES: list[Suite] = [
    Suite(
        name="stores_memory_redis",
        area=AREA,
        description="Middleware stores, memory vs Redis, c=1/64, and key retention",
        runner="scripts.bench.suites.stores:run",
        services=("redis",),
    ),
]
"""Suites of this area."""

__all__: list[str] = ["SUITES", "run"]

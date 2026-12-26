"""Block-listing protocol and store helpers for sliding-window rate limits."""

from __future__ import annotations

import math
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import TYPE_CHECKING, Any, Protocol, cast, runtime_checkable

from tempest_common.security.throttle import BlockedKey, glob_escape

from tempest_fastapi_sdk.api.middlewares.quota import _SERVER_NOW_LUA, _validate_window

if TYPE_CHECKING:
    from tempest_fastapi_sdk.api.middlewares.rate_limit import RedisLike


@runtime_checkable
class BlockListingStore(Protocol):
    """Optional extension of ``RateLimitStore`` for listing and clearing blocks.

    Kept separate from
    :class:`~tempest_fastapi_sdk.api.middlewares.rate_limit.RateLimitStore`
    so existing consumer stores keep satisfying the counting protocol without
    changes.
    """

    async def blocked(
        self,
        *,
        max_requests: int,
        window_seconds: float,
        prefix: str = "",
        max_keys: int = 500,
    ) -> list[BlockedKey]:
        """List keys that reached ``max_requests`` inside ``window_seconds``.

        Args:
            max_requests (int): Request ceiling defining a blocked key.
            window_seconds (float): Sliding-window length in seconds.
            prefix (str): Restrict results to keys starting with this prefix.
            max_keys (int): Maximum number of blocked keys to return.

        Returns:
            list[BlockedKey]: Blocked keys, longest remaining wait first.
        """
        ...

    async def reset(self, key: str) -> None:
        """Clear all recorded hits for ``key``.

        Args:
            key (str): The domain bucket key (without any store namespace).
        """
        ...


_BLOCKED_COUNT_LUA: str = (
    _SERVER_NOW_LUA
    + """
local key = KEYS[1]
local window = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local cutoff = now - window
local count = redis.call('ZCOUNT', key, '(' .. cutoff, '+inf')
if count < limit then
  return {count, 0}
end
local idx = count - limit
local oldest = redis.call(
  'ZRANGEBYSCORE', key, '(' .. cutoff, '+inf', 'WITHSCORES', 'LIMIT', idx, 1
)
local retry = window
if oldest[2] then
  retry = (tonumber(oldest[2]) + window) - now
end
if retry < 1 then retry = 1 end
return {count, retry}
"""
)
"""Read-only Lua check counting live hits inside the Redis server window.

Uses ``TIME`` and strictly excludes ``now - window`` just like
``_SLIDING_WINDOW_LUA``, without pruning or modifying the sorted set.
Returns ``{count, retry_after_ms}``.
"""


def collect_memory_blocked(
    buckets: dict[str, deque[float]],
    *,
    now: float,
    max_requests: int,
    window_seconds: float,
    prefix: str,
    max_keys: int,
) -> list[BlockedKey]:
    """Read blocked keys from an in-memory bucket map without mutating it.

    Args:
        buckets (dict[str, deque[float]]): Per-key timestamp queues.
        now (float): Current monotonic timestamp.
        max_requests (int): Request ceiling defining a blocked key.
        window_seconds (float): Sliding-window length in seconds.
        prefix (str): Only keys starting with this prefix are included.
        max_keys (int): Maximum number of blocked keys to return.

    Returns:
        list[BlockedKey]: Blocked keys, longest remaining wait first.
    """
    _validate_window(max_requests, window_seconds)
    if max_keys <= 0:
        return []
    cutoff = now - window_seconds
    found: list[BlockedKey] = []
    for key, bucket in buckets.items():
        if prefix and not key.startswith(prefix):
            continue
        live = [timestamp for timestamp in bucket if timestamp >= cutoff]
        if len(live) < max_requests:
            continue
        retry_after = max(1, math.ceil(live[-max_requests] + window_seconds - now))
        found.append(
            BlockedKey(
                key=key,
                attempts=len(live),
                limit=max_requests,
                retry_after_seconds=retry_after,
            )
        )
    found.sort(key=lambda item: (-item.retry_after_seconds, item.key))
    return found[:max_keys]


async def collect_redis_blocked(
    redis: RedisLike,
    *,
    key_prefix: str,
    match_prefix: str,
    max_requests: int,
    window_seconds: float,
    max_keys: int,
) -> list[BlockedKey]:
    """Scan and count blocked keys on Redis without modifying any set.

    Calls ``scan_iter`` via ``getattr`` so ``RedisLike`` stays unchanged.
    Backend errors always propagate, even on stores configured with
    ``fail_open=True``.

    Args:
        redis (RedisLike): Async Redis client exposing ``eval`` and ``scan_iter``.
        key_prefix (str): The store's namespace prefix including ``":"``.
        match_prefix (str): Full namespaced prefix to scan.
        max_requests (int): Request ceiling defining a blocked key.
        window_seconds (float): Sliding-window length in seconds.
        max_keys (int): Maximum number of blocked keys to return.

    Returns:
        list[BlockedKey]: Blocked keys, longest remaining wait first.

    Raises:
        NotImplementedError: When ``redis`` does not expose ``scan_iter``.
    """
    _validate_window(max_requests, window_seconds)
    scan = getattr(redis, "scan_iter", None)
    if scan is None:
        raise NotImplementedError(
            f"{type(redis).__name__} has no scan_iter(), so its "
            "blocked keys cannot be listed"
        )
    if max_keys <= 0:
        return []
    window_ms = int(window_seconds * 1000)
    names = cast("Callable[..., AsyncIterator[str | bytes]]", scan)(
        match=f"{glob_escape(match_prefix)}*"
    )
    found: dict[str, BlockedKey] = {}
    async for raw_name in names:
        name = raw_name.decode() if isinstance(raw_name, bytes) else raw_name
        raw = await redis.eval(_BLOCKED_COUNT_LUA, 1, name, window_ms, max_requests)
        attempts = int(raw[0])
        if attempts < max_requests:
            continue
        retry_after = max(1, math.ceil(int(raw[1]) / 1000))
        key = name.removeprefix(key_prefix)
        found[key] = BlockedKey(
            key=key,
            attempts=attempts,
            limit=max_requests,
            retry_after_seconds=retry_after,
        )
        if len(found) >= max_keys:
            break
    return sorted(
        found.values(), key=lambda item: (-item.retry_after_seconds, item.key)
    )


async def reset_redis_key(redis: object, namespaced_key: str) -> None:
    """Delete ``namespaced_key`` on Redis via ``getattr`` lookup.

    Args:
        redis (object): Async Redis client exposing ``delete``.
        namespaced_key (str): Full namespaced Redis key to delete.

    Raises:
        NotImplementedError: When ``redis`` does not expose ``delete``.
    """
    delete = getattr(redis, "delete", None)
    if delete is None:
        raise NotImplementedError(
            f"{type(redis).__name__} has no delete(), so its keys cannot be reset"
        )
    await cast("Callable[[str], Awaitable[object]]", delete)(namespaced_key)


def _rate_limit_headers(
    *,
    limit: int,
    remaining: int,
    reset: int | None,
    retry_after: int | None,
    limit_headers: bool = True,
    retry_after_header: bool = True,
) -> dict[str, str]:
    """Build the ``RateLimit-*`` / ``Retry-After`` headers of a decision.

    Shared by :class:`RateLimitMiddleware` and
    :func:`~tempest_fastapi_sdk.api.make_rate_limit_dependency`, so a route
    limited by either one advertises its limit with the same headers.

    Args:
        limit (int): The ceiling that applied (``RateLimit-Limit``).
        remaining (int): Requests left in the window
            (``RateLimit-Remaining``).
        reset (int | None): Seconds until the window frees capacity
            (``RateLimit-Reset``). ``None`` omits the header: the
            sliding-window store does not report it for an accepted
            request, and a guessed number is worse than none.
        retry_after (int | None): Seconds to wait before retrying
            (``Retry-After``). ``None`` for an accepted request.
        limit_headers (bool): Whether to emit the ``RateLimit-*`` trio.
        retry_after_header (bool): Whether to emit ``Retry-After``.

    Returns:
        dict[str, str]: The headers, possibly empty.
    """
    headers: dict[str, str] = {}
    if limit_headers:
        headers["RateLimit-Limit"] = str(limit)
        headers["RateLimit-Remaining"] = str(remaining)
        if reset is not None:
            headers["RateLimit-Reset"] = str(reset)
    if retry_after_header and retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return headers


def _rate_limit_details(*, retry_after: int, limit: int) -> dict[str, Any]:
    """Build the ``details`` object of the ``429`` envelope.

    Shared by :class:`RateLimitMiddleware` and
    :func:`~tempest_fastapi_sdk.api.make_rate_limit_dependency`.

    Args:
        retry_after (int): Seconds to wait — the ``Retry-After`` value.
        limit (int): The ceiling that refused the request.

    Returns:
        dict[str, Any]: ``{"retry_after_seconds": ..., "limit": ...}``.
    """
    return {"retry_after_seconds": retry_after, "limit": limit}


__all__: list[str] = [
    "BlockListingStore",
    "_rate_limit_details",
    "_rate_limit_headers",
    "collect_memory_blocked",
    "collect_redis_blocked",
    "reset_redis_key",
]

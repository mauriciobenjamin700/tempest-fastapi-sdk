"""Sliding-window rate limit middleware with pluggable stores and keys.

The middleware counts requests per *key* inside a sliding window and
rejects excess traffic with ``429 Too Many Requests`` + ``Retry-After``.
Two axes are pluggable:

* **Store** — where the counters live. :class:`MemoryRateLimitStore`
  (default, in-process) is fine for a single worker; pass
  :class:`RedisRateLimitStore` to share state across replicas via an
  atomic Lua sliding-window log.
* **Key** — *who* a request counts against. The default keys on the
  client IP; the ``key_by_*`` factories key on the authenticated user
  (``sub`` claim), an arbitrary JWT claim (e.g. ``tenant_id``) or a
  header value (e.g. an API key), each falling back to the IP for
  anonymous traffic.
* **Policy** — *which* limits apply. Passing ``policy=`` swaps the
  single sliding window for a list of
  :class:`~tempest_fastapi_sdk.api.middlewares.quota.RateLimitRule`
  resolved per request, which is what token buckets and per-plan quotas
  need. See :mod:`tempest_fastapi_sdk.api.middlewares.quota`.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tempest_fastapi_sdk.api.middlewares._benchmark_mark import is_unlimited
from tempest_fastapi_sdk.api.middlewares._exempt import PathExemption
from tempest_fastapi_sdk.api.middlewares._rate_limit_blocks import (
    BlockListingStore as BlockListingStore,
)
from tempest_fastapi_sdk.api.middlewares._rate_limit_blocks import (
    _rate_limit_details as _rate_limit_details,
)
from tempest_fastapi_sdk.api.middlewares._rate_limit_blocks import (
    _rate_limit_headers as _rate_limit_headers,
)
from tempest_fastapi_sdk.api.middlewares._rate_limit_blocks import (
    collect_memory_blocked,
    collect_redis_blocked,
    reset_redis_key,
)
from tempest_fastapi_sdk.api.middlewares._rate_limit_keys import (
    _bearer_token as _bearer_token,
)
from tempest_fastapi_sdk.api.middlewares._rate_limit_keys import (
    key_by_header as key_by_header,
)
from tempest_fastapi_sdk.api.middlewares._rate_limit_keys import (
    key_by_ip as key_by_ip,
)
from tempest_fastapi_sdk.api.middlewares._rate_limit_keys import (
    key_by_jwt_claim as key_by_jwt_claim,
)
from tempest_fastapi_sdk.api.middlewares._rate_limit_keys import (
    key_by_jwt_subject as key_by_jwt_subject,
)
from tempest_fastapi_sdk.api.middlewares._shared_ip import rate_limit_client_ip
from tempest_fastapi_sdk.api.middlewares.quota import (
    _GC_EVERY,
    _SERVER_NOW_LUA,
    MemoryQuotaStore,
    QuotaStore,
    RateLimitPolicy,
    _validate_window,
)
from tempest_fastapi_sdk.exceptions.too_many_requests import (
    TooManyRequestsException,
)
from tempest_fastapi_sdk.utils.blocks import BlockKeyKindEnum

if TYPE_CHECKING:
    from tempest_fastapi_sdk.utils.blocks import BlockRegistry
    from tempest_fastapi_sdk.utils.throttle import BlockedKey

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    """Outcome of a single rate-limit check.

    Attributes:
        allowed (bool): ``True`` when the request fits under the limit.
        remaining (int): Requests still allowed in the current window
            (``0`` when rejected).
        retry_after (int): Seconds the caller should wait before
            retrying (``0`` when allowed). Always ``>= 1`` on rejection.
    """

    allowed: bool
    remaining: int
    retry_after: int


@runtime_checkable
class RateLimitStore(Protocol):
    """Backend that counts hits per key inside a sliding window."""

    async def hit(
        self,
        key: str,
        max_requests: int,
        window_seconds: float,
    ) -> RateLimitResult:
        """Register one hit for ``key`` and report whether it is allowed.

        Args:
            key (str): The rate-limit bucket key.
            max_requests (int): Maximum hits allowed in the window.
            window_seconds (float): Sliding-window length in seconds.

        Returns:
            RateLimitResult: The decision for this hit.
        """
        ...


class FailOpenRateLimitStore:
    """Wrap a store so that an outage lets requests through.

    Measured on 2026-08-23: with a store whose ``hit`` raises, the
    exception propagates out of :class:`RateLimitMiddleware` and the caller
    gets a 500. For most endpoints that is defensible — a limiter that
    cannot count is a limiter that cannot protect. For some it is exactly
    backwards.

    The clearest case is an error-reporting endpoint: the moment the
    counter store is unwell is the moment errors spike, and rejecting the
    reports then destroys the evidence of the incident being reported.
    Losing the report is worse than serving traffic above the ceiling.

    This wrapper makes that trade explicit at the call site instead of
    leaving it to whether Redis happens to be up:

    ```python
    store = FailOpenRateLimitStore(RedisRateLimitStore(redis))
    ```

    It does **not** swallow the outage silently — every failure is logged
    at ``WARNING`` with the key, so "the ceiling is not being enforced"
    stays visible in the logs.

    Attributes:
        inner (RateLimitStore): The store doing the real counting.
    """

    def __init__(self, inner: RateLimitStore) -> None:
        """Wrap a counter store.

        Args:
            inner (RateLimitStore): The store to guard.
        """
        self.inner: RateLimitStore = inner

    async def hit(
        self,
        key: str,
        max_requests: int,
        window_seconds: float,
    ) -> RateLimitResult:
        """Count one hit, allowing the request when counting fails.

        Args:
            key (str): The rate-limit bucket key.
            max_requests (int): Maximum hits allowed in the window.
            window_seconds (float): Sliding-window length in seconds.

        Returns:
            RateLimitResult: The inner store's decision, or an allowing
            result when the inner store raised. That result reports
            ``remaining=max_requests - 1``: what a working store answers
            to the first hit of an empty window, and the value the
            ``fail_open`` paths of :class:`RedisRateLimitStore` and
            ``RedisQuotaStore`` already report, so ``RateLimit-Remaining``
            during an outage does not depend on which wrapper absorbed it.
            Reporting ``max_requests`` would announce a value no working
            store ever sends after an allowed hit.
        """
        try:
            return await self.inner.hit(key, max_requests, window_seconds)
        except Exception as exc:
            logger.warning(
                "Rate limit not enforced for %r: counter store failed (%s)",
                key,
                exc,
            )
            return RateLimitResult(
                allowed=True, remaining=max_requests - 1, retry_after=0
            )

    @property
    def process_local(self) -> bool:
        """Whether the wrapped store holds counters in this process only.

        Returns:
            bool: Delegated to ``inner`` when it exposes ``process_local``,
            otherwise ``False``.
        """
        return bool(getattr(self.inner, "process_local", False))

    async def blocked(
        self,
        *,
        max_requests: int,
        window_seconds: float,
        prefix: str = "",
        max_keys: int = 500,
    ) -> list[BlockedKey]:
        """Delegate block listing to ``inner`` without catching failures.

        Args:
            max_requests (int): Request ceiling defining a blocked key.
            window_seconds (float): Sliding-window length in seconds.
            prefix (str): Restrict results to keys starting with this prefix.
            max_keys (int): Maximum number of blocked keys to return.

        Returns:
            list[BlockedKey]: The blocked keys reported by ``inner``.

        Raises:
            NotImplementedError: When ``inner`` does not implement
                :class:`BlockListingStore`.
        """
        if not isinstance(self.inner, BlockListingStore):
            raise NotImplementedError(
                f"{type(self.inner).__name__} does not implement BlockListingStore"
            )
        return await self.inner.blocked(
            max_requests=max_requests,
            window_seconds=window_seconds,
            prefix=prefix,
            max_keys=max_keys,
        )

    async def reset(self, key: str) -> None:
        """Delegate clearing ``key`` to ``inner`` without catching failures.

        Args:
            key (str): The rate-limit bucket key to clear.

        Raises:
            NotImplementedError: When ``inner`` does not implement
                :class:`BlockListingStore`.
        """
        if not isinstance(self.inner, BlockListingStore):
            raise NotImplementedError(
                f"{type(self.inner).__name__} does not implement BlockListingStore"
            )
        await self.inner.reset(key)


class MemoryRateLimitStore:
    """In-process sliding-window store backed by per-key timestamp logs.

    State lives in this worker's memory only — correct for a single
    process (dev, or one reverse-proxy worker). For multi-replica
    deployments use :class:`RedisRateLimitStore` so every worker shares
    the same counters.

    Keys whose window has emptied are swept every :data:`_GC_EVERY` hits,
    the same amortized sweep
    :class:`~tempest_fastapi_sdk.api.middlewares.quota.MemoryQuotaStore`
    runs. Each key records the instant its last hit falls out of the
    window; only keys past that instant are dropped, so a swept key is
    indistinguishable from one never seen and no client gains capacity
    from the sweep. Without it, a key that never came back (one IP of a
    scan, one bot) stayed in memory for the life of the process.

    ``max_entries`` additionally caps how many keys are tracked at once,
    for the case the sweep cannot cover: a flood of distinct keys that
    are all still inside their window.
    """

    def __init__(self, *, max_entries: int | None = None) -> None:
        """Initialize an empty store.

        Args:
            max_entries (int | None): Most keys tracked at once. When a
                hit for a new key finds the store full, the key that went
                the longest without a hit is evicted, and its next hit
                starts from an empty window — under a flood of distinct
                keys, the cap trades exactness for the oldest clients
                for bounded memory. ``None`` (default) means no cap:
                memory is bounded only by the keys still inside their
                window.

        Raises:
            ValueError: If ``max_entries`` is less than 1.
        """
        if max_entries is not None and max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        self._max_entries: int | None = max_entries
        self._buckets: dict[str, deque[float]] = {}
        self._expires_at: dict[str, float] = {}
        self._lock: asyncio.Lock = asyncio.Lock()
        self._ops: int = 0

    def _sweep(self, now: float) -> None:
        """Drop every key whose window has emptied by ``now``.

        Args:
            now (float): Current monotonic time.
        """
        expired = [key for key, at in self._expires_at.items() if at <= now]
        for key in expired:
            del self._expires_at[key]
            del self._buckets[key]

    def _make_room(self) -> None:
        """Evict the least recently hit key when the store is full.

        Keys are kept in hit order when ``max_entries`` is set, so the
        first key is the one idle the longest. With one window length
        that is also the key whose window empties first, which is why
        eviction does not scan for expired keys: the scan would cost
        ``O(max_entries)`` on every new key during a flood.
        """
        if self._max_entries is None or len(self._buckets) < self._max_entries:
            return
        oldest = next(iter(self._buckets))
        del self._buckets[oldest]
        del self._expires_at[oldest]

    async def hit(
        self,
        key: str,
        max_requests: int,
        window_seconds: float,
    ) -> RateLimitResult:
        """Register a hit and prune timestamps older than the window.

        Args:
            key (str): The rate-limit bucket key.
            max_requests (int): Maximum hits allowed in the window.
            window_seconds (float): Sliding-window length in seconds.

        Returns:
            RateLimitResult: The decision for this hit.
        """
        now = time.monotonic()
        async with self._lock:
            self._ops += 1
            if self._ops % _GC_EVERY == 0:
                self._sweep(now)
            if self._max_entries is None:
                bucket = self._buckets.get(key)
            else:
                bucket = self._buckets.pop(key, None)
                if bucket is not None:
                    self._buckets[key] = bucket
            if bucket is None:
                self._make_room()
                bucket = deque()
                self._buckets[key] = bucket
                self._expires_at[key] = now
            cutoff = now - window_seconds
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= max_requests:
                retry_after = max(1, math.ceil(bucket[0] + window_seconds - now))
                return RateLimitResult(
                    allowed=False,
                    remaining=0,
                    retry_after=retry_after,
                )
            bucket.append(now)
            self._expires_at[key] = now + window_seconds
            return RateLimitResult(
                allowed=True,
                remaining=max_requests - len(bucket),
                retry_after=0,
            )

    @property
    def process_local(self) -> bool:
        """Whether counters live in this worker process only.

        Returns:
            bool: Always ``True``.
        """
        return True

    async def blocked(
        self,
        *,
        max_requests: int,
        window_seconds: float,
        prefix: str = "",
        max_keys: int = 500,
    ) -> list[BlockedKey]:
        """List keys at or above ``max_requests`` without altering state.

        Reads ``_buckets`` under the store lock without recording a hit,
        pruning queues, advancing ``_ops`` or changing eviction order.

        Args:
            max_requests (int): Request ceiling defining a blocked key.
            window_seconds (float): Sliding-window length in seconds.
            prefix (str): Restrict results to keys starting with this prefix.
            max_keys (int): Maximum number of blocked keys to return.

        Returns:
            list[BlockedKey]: Blocked keys, longest wait first.
        """
        now = time.monotonic()
        async with self._lock:
            return collect_memory_blocked(
                self._buckets,
                now=now,
                max_requests=max_requests,
                window_seconds=window_seconds,
                prefix=prefix,
                max_keys=max_keys,
            )

    async def reset(self, key: str) -> None:
        """Remove ``key`` and its expiration entry from this store.

        Args:
            key (str): The rate-limit bucket key to clear.
        """
        async with self._lock:
            self._buckets.pop(key, None)
            self._expires_at.pop(key, None)


@runtime_checkable
class RedisLike(Protocol):
    """Minimal async Redis surface used by :class:`RedisRateLimitStore`.

    Matches the relevant subset of ``redis.asyncio.Redis``.
    """

    def eval(
        self,
        script: str,
        numkeys: int,
        /,
        *keys_and_args: Any,
    ) -> Awaitable[list[int]]:
        """Evaluate a Lua ``script`` server-side.

        Args:
            script (str): The Lua source to evaluate.
            numkeys (int): How many of ``keys_and_args`` are keys.
            *keys_and_args (Any): The keys, then the arguments.

        Returns:
            Awaitable[list[int]]: Resolves to ``{allowed, remaining,
                retry_after_ms}`` — the three integers
                ``_SLIDING_WINDOW_LUA`` returns. Redis converts every Lua
                number to an integer reply, so no element is ever a
                float.
        """
        ...


_SLIDING_WINDOW_LUA: str = (
    _SERVER_NOW_LUA
    + """
local key = KEYS[1]
local window = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local member = ARGV[3]
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count < limit then
  redis.call('ZADD', key, now, member)
  redis.call('PEXPIRE', key, window)
  return {1, limit - count - 1, 0}
end
local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
local retry = window
if oldest[2] then
  retry = (tonumber(oldest[2]) + window) - now
end
if retry < 1 then retry = 1 end
return {0, 0, retry}
"""
)
"""Atomic sliding-window log over one sorted set.

Drops expired members, counts the survivors and only adds the new member
when still under the limit. ``ARGV`` is ``window_ms``, ``max_requests``
and the member; the time comes from the server
(:data:`~tempest_fastapi_sdk.api.middlewares.quota._SERVER_NOW_LUA`).
Returns ``{allowed, remaining, retry_after_ms}``.
"""


class RedisRateLimitStore:
    """Distributed sliding-window store backed by a Redis sorted set.

    Every key maps to a sorted set whose members are individual request
    timestamps (in milliseconds). A single Lua script prunes expired
    members, counts the survivors and conditionally adds the new hit, so
    the check is atomic across replicas — no race between count and add.

    The timestamps come from the Redis server's clock (``TIME``, read
    inside the script), not from the calling process, so replicas whose
    wall clocks disagree still share one window. A step on the Redis
    host's clock still moves every window at once.

    When the backend raises and ``fail_open`` is ``True`` (the default),
    the request is allowed rather than locking every caller out on a
    transient Redis outage.
    """

    def __init__(
        self,
        redis: RedisLike,
        *,
        namespace: str = "ratelimit",
        fail_open: bool = True,
    ) -> None:
        """Initialize the store.

        Args:
            redis (RedisLike): Async Redis client (e.g.
                ``redis.asyncio.Redis``).
            namespace (str): Prefix for every Redis key.
            fail_open (bool): Allow the request when the backend errors.
        """
        self._redis: RedisLike = redis
        self._namespace: str = namespace
        self._fail_open: bool = fail_open

    def _key(self, key: str) -> str:
        """Return the namespaced Redis key for ``key``."""
        return f"{self._namespace}:{key}"

    async def hit(
        self,
        key: str,
        max_requests: int,
        window_seconds: float,
    ) -> RateLimitResult:
        """Register a hit atomically via the sliding-window Lua script.

        Args:
            key (str): The rate-limit bucket key.
            max_requests (int): Maximum hits allowed in the window.
            window_seconds (float): Sliding-window length in seconds.

        Returns:
            RateLimitResult: The decision for this hit. On a backend
            error this is ``allowed`` when ``fail_open`` is set.

        Raises:
            Exception: Propagates the backend error when ``fail_open``
                is ``False``.
        """
        window_ms = int(window_seconds * 1000)
        member = uuid.uuid4().hex
        try:
            raw: list[int] = await self._redis.eval(
                _SLIDING_WINDOW_LUA,
                1,
                self._key(key),
                window_ms,
                max_requests,
                member,
            )
        except Exception:
            if self._fail_open:
                return RateLimitResult(
                    allowed=True,
                    remaining=max_requests - 1,
                    retry_after=0,
                )
            raise
        allowed = bool(raw[0])
        remaining = int(raw[1])
        retry_after = 0 if allowed else max(1, math.ceil(int(raw[2]) / 1000))
        return RateLimitResult(
            allowed=allowed,
            remaining=remaining,
            retry_after=retry_after,
        )

    @property
    def process_local(self) -> bool:
        """Whether counters live in this worker process only.

        Returns:
            bool: Always ``False``.
        """
        return False

    async def blocked(
        self,
        *,
        max_requests: int,
        window_seconds: float,
        prefix: str = "",
        max_keys: int = 500,
    ) -> list[BlockedKey]:
        """List blocked keys from Redis without writing to the sorted sets.

        Backend errors always propagate, even when ``fail_open`` is ``True``.

        Args:
            max_requests (int): Request ceiling defining a blocked key.
            window_seconds (float): Sliding-window length in seconds.
            prefix (str): Restrict results to keys starting with this prefix.
            max_keys (int): Maximum number of blocked keys to return.

        Returns:
            list[BlockedKey]: Blocked keys, longest wait first.

        Raises:
            NotImplementedError: When the Redis client has no ``scan_iter``.
        """
        return await collect_redis_blocked(
            self._redis,
            key_prefix=self._key(""),
            match_prefix=self._key(prefix),
            max_requests=max_requests,
            window_seconds=window_seconds,
            max_keys=max_keys,
        )

    async def reset(self, key: str) -> None:
        """Delete the namespaced Redis key for ``key``.

        Backend errors always propagate, even when ``fail_open`` is ``True``.

        Args:
            key (str): The rate-limit bucket key to clear.

        Raises:
            NotImplementedError: When the Redis client has no ``delete``.
        """
        await reset_redis_key(self._redis, self._key(key))


@runtime_checkable
class _JWTDecoder(Protocol):
    """Minimal JWT decoder surface used by the ``key_by_jwt_*`` helpers.

    Matches :meth:`tempest_fastapi_sdk.utils.JWTUtils.decode_or_none`.
    """

    def decode_or_none(self, token: str) -> dict[str, Any] | None:
        """Decode a token, returning ``None`` when it is missing/invalid.

        Args:
            token (str): The bearer token to decode.

        Returns:
            dict[str, Any] | None: The decoded claims, or ``None`` when the
                token is absent or undecodable.
        """
        ...


class RateLimitMiddleware:
    """Rate limiter with pluggable store, key and limit policy.

    Each unique key (by default the client IP) is allowed at most
    ``max_requests`` requests inside every ``window_seconds`` window.
    Excess requests are rejected with ``429 Too Many Requests`` and a
    ``Retry-After`` header.

    By default counting happens in-process (:class:`MemoryRateLimitStore`)
    — fine for a single worker. Pass ``store=RedisRateLimitStore(redis)``
    to share counters across replicas. Pass a ``key_func`` (e.g.
    :func:`key_by_jwt_subject`) to limit per authenticated principal
    instead of per IP.

    **Token buckets and per-plan quotas.** ``max_requests`` /
    ``window_seconds`` describe a single sliding window. Pass ``policy=``
    (a :class:`~tempest_fastapi_sdk.api.middlewares.quota.RateLimitPolicy`)
    to apply a *list* of limits resolved per request instead — a token
    bucket, a per-minute limit stacked under a daily ceiling, or a
    different list per plan. The two are alternatives: with ``policy=``
    set, ``max_requests`` / ``window_seconds`` / ``store`` are unused,
    and the counters live in ``quota_store``.

    **Limiting only some routes.** ``only_paths`` and ``only_methods``
    narrow the limit to the requests that match **both**; everything else
    passes without being counted and without a ``RateLimit-*`` header. A
    path in ``exempt_paths`` or ``exempt_prefixes`` stays exempt even when
    ``only_paths`` names it: the scope says where the limit may apply, the
    exemption takes away from it. A scoped instance needs a ``name``, which
    prefixes its counter keys — two instances on the same store would
    otherwise add up in one counter.

    **Running behind a proxy:** the default IP key is the direct
    transport peer, which is the *proxy* once a reverse proxy fronts the
    app — so every client collapses into one bucket. Pass
    ``trusted_ip_header`` (e.g. ``"x-real-ip"``) naming a header your
    edge sets from its own connection (never a client-supplied
    ``X-Forwarded-For``, which is spoofable). See
    :func:`tempest_fastapi_sdk.utils.get_client_ip`.

    It is a plain ASGI middleware: the headers are added to the
    ``http.response.start`` message as it passes, so the body streams
    through untouched and no task or in-memory stream is created per
    request. Lifespan and WebSocket connections pass straight through.

    Attributes:
        app (ASGIApp): The wrapped ASGI app.
        max_requests (int): Maximum requests inside the window.
        window_seconds (float): Length of the sliding window.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_requests: int = 60,
        window_seconds: float = 60.0,
        key_func: Callable[[Request], str] | None = None,
        trusted_ip_header: str | None = None,
        store: RateLimitStore | None = None,
        policy: RateLimitPolicy | None = None,
        quota_store: QuotaStore | None = None,
        exempt_paths: tuple[str, ...] = (),
        exempt_prefixes: tuple[str, ...] = (),
        only_paths: tuple[str, ...] = (),
        only_methods: tuple[str, ...] = (),
        name: str | None = None,
        blocks: BlockRegistry | None = None,
        blocks_label: str | None = None,
        retry_after_header: bool = True,
        limit_headers: bool = True,
        error_message: str = "Too many requests",
        error_code: str = TooManyRequestsException.code,
    ) -> None:
        """Initialize the middleware.

        Args:
            app (ASGIApp): The underlying ASGI app.
            max_requests (int): Maximum requests per window.
            window_seconds (float): Window length in seconds.
            key_func (Callable[[Request], str] | None): Build a
                rate-limit key from the request. Overrides
                ``trusted_ip_header``. Defaults to the resolved client
                IP. See the ``key_by_*`` factories for per-user /
                per-tenant / per-API-key strategies.
            trusted_ip_header (str | None): When set (and ``key_func``
                is not), the rate-limit key is the client IP resolved
                from this single edge-set header (e.g. ``"x-real-ip"``),
                falling back to the transport peer. ``None`` keys on the
                transport peer only — correct only when the app is not
                behind a proxy.
            store (RateLimitStore | None): Counter backend for the
                single-window mode. Defaults to an in-process
                :class:`MemoryRateLimitStore`; pass
                :class:`RedisRateLimitStore` for multi-replica deploys.
                Unused when ``policy`` is set.
            policy (RateLimitPolicy | None): Resolves a *list* of limits
                per request — token buckets, stacked windows, per-plan
                quotas. See
                :class:`~tempest_fastapi_sdk.api.middlewares.quota.PlanRateLimitPolicy`
                and
                :class:`~tempest_fastapi_sdk.api.middlewares.quota.StaticRateLimitPolicy`.
                ``None`` (default) keeps the single-window behavior.
            quota_store (QuotaStore | None): Counter backend for the
                policy mode. Defaults to an in-process
                :class:`~tempest_fastapi_sdk.api.middlewares.quota.MemoryQuotaStore`;
                pass
                :class:`~tempest_fastapi_sdk.api.middlewares.quota.RedisQuotaStore`
                for multi-replica deploys. Ignored without ``policy``.
            exempt_paths (tuple[str, ...]): Exact paths to skip entirely
                (e.g. ``("/health/liveness", "/health/readiness")``).
            exempt_prefixes (tuple[str, ...]): Path **prefixes** that bypass
                the middleware. ``("/api/sse",)`` covers ``/api/sse/stream``.
                Matching is textual, so it also covers
                ``/api/sse-legacy``. Prefer ``exempt_paths`` here: an
                exemption is a hole in the rate limit, and a prefix
                makes a hole larger than the route you meant to name.
            only_paths (tuple[str, ...]): Exact paths the limit applies to,
                compared by equality like ``exempt_paths``. Empty (default)
                applies it to every path.
            only_methods (tuple[str, ...]): HTTP methods the limit applies
                to, in any case. Empty (default) applies it to every
                method. ``("POST",)`` leaves the ``OPTIONS`` of a CORS
                preflight out of the budget.
            name (str | None): Name of this limiter, prefixed to every
                counter key (``"<name>:<key>"``). Required with
                ``only_paths``, ``only_methods`` or ``blocks``. Give each
                instance on the same store its own; ``None`` (default) keeps
                the key as ``key_func`` returned it.
            blocks (BlockRegistry | None): Optional registry receiving this
                limiter's store under ``name`` with prefix ``"<name>:"``.
                Requires ``name`` and is incompatible with ``policy``.
            blocks_label (str | None): Optional display label for ``blocks``.
            retry_after_header (bool): Whether to add a
                ``Retry-After`` header on 429 responses.
            limit_headers (bool): Whether to advertise the limit with
                ``RateLimit-Limit`` / ``RateLimit-Remaining`` /
                ``RateLimit-Reset``. ``RateLimit-Reset`` is emitted only
                when its value is known: always in policy mode, and on
                429 in single-window mode — the sliding-window store
                does not report a reset for an accepted request, and a
                guessed number is worse than an absent header.
            error_message (str): ``detail`` of the 429 envelope. Prose
                for humans -- clients branch on ``code``.
            error_code (str): ``code`` of the 429 envelope, the stable
                identifier a client branches on. Defaults to
                :class:`~tempest_fastapi_sdk.exceptions.TooManyRequestsException`'s
                own ``TOO_MANY_REQUESTS``, so a route documented with
                ``error_responses(TooManyRequestsException)`` matches
                what the middleware actually sends.

        Raises:
            ValueError: If ``max_requests`` is not a finite number >= 1,
                ``window_seconds`` is not a finite number > 0 (``nan`` and
                ``inf`` included), both ``policy`` and ``store`` are passed (the two
                select different counter backends, so honoring one would
                silently ignore the other), ``only_paths`` / ``only_methods``
                is set without a ``name``, or ``blocks`` is passed without
                ``name`` or together with ``policy``.
        """
        self.app: ASGIApp = app
        _validate_window(max_requests, window_seconds)
        if policy is not None and store is not None:
            raise ValueError(
                "pass either store= (single-window mode) or policy= with "
                "quota_store= (policy mode), not both",
            )
        if (only_paths or only_methods) and not name:
            raise ValueError(
                "only_paths= and only_methods= need name=, which keeps this "
                "limiter's counters apart from another one on the same store",
            )
        if blocks is not None:
            if not name:
                raise ValueError(
                    "blocks= requires name=, which identifies the limiter and "
                    "prefixes its counter keys",
                )
            if policy is not None:
                raise ValueError(
                    "blocks= is supported only in single-window mode, not with policy=",
                )
        self.max_requests: int = max_requests
        self.window_seconds: float = window_seconds
        if key_func is not None:
            self._key_func: Callable[[Request], str] = key_func
        else:
            self._key_func = lambda request: rate_limit_client_ip(
                request, trusted_ip_header
            )
        self._policy: RateLimitPolicy | None = policy
        self._store: RateLimitStore = store or MemoryRateLimitStore()
        self._quota_store: QuotaStore = quota_store or MemoryQuotaStore()
        self._exempt: PathExemption = PathExemption(
            paths=exempt_paths, prefixes=exempt_prefixes
        )
        self._only_paths: frozenset[str] = frozenset(only_paths)
        self._only_methods: frozenset[str] = frozenset(
            method.upper() for method in only_methods
        )
        self._name: str | None = name
        self._retry_after_header: bool = retry_after_header
        self._limit_headers: bool = limit_headers
        self._error_message: str = error_message
        self._error_code: str = error_code
        if blocks is not None:
            assert name is not None
            blocks.add_rate_limit(
                name,
                self._store,
                max_requests=self.max_requests,
                window_seconds=self.window_seconds,
                label=blocks_label,
                kind=(
                    BlockKeyKindEnum.IP if key_func is None else BlockKeyKindEnum.CUSTOM
                ),
                prefix=f"{name}:",
            )

    def _applies_to(self, request: Request) -> bool:
        """Tell whether the limit covers a request.

        Args:
            request (Request): The inbound request.

        Returns:
            bool: ``True`` when the method and the path are in scope and the
            path is not exempt.
        """
        path = request.url.path
        if self._only_methods and request.method.upper() not in self._only_methods:
            return False
        if self._only_paths and path not in self._only_paths:
            return False
        return not self._exempt.matches(path)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Apply the rate limit before forwarding to the route handler.

        Args:
            scope (Scope): The ASGI connection scope.
            receive (Receive): The ASGI ``receive`` callable.
            send (Send): The ASGI ``send`` callable.
        """
        if scope["type"] != "http" or is_unlimited(scope):
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        if not self._applies_to(request):
            await self.app(scope, receive, send)
            return

        key = self._key_func(request)
        if self._name:
            key = f"{self._name}:{key}"
        if self._policy is not None:
            quota = await self._quota_store.consume(
                key,
                self._policy.rules_for(request),
            )
            allowed = quota.allowed
            retry_after = quota.retry_after
            limit = quota.limit
            remaining = quota.remaining
            reset: int | None = quota.reset_seconds
        else:
            result = await self._store.hit(key, self.max_requests, self.window_seconds)
            allowed = result.allowed
            retry_after = result.retry_after
            limit = self.max_requests
            remaining = result.remaining
            reset = None if allowed else result.retry_after

        headers = _rate_limit_headers(
            limit=limit,
            remaining=remaining,
            reset=reset,
            retry_after=None if allowed else retry_after,
            limit_headers=self._limit_headers,
            retry_after_header=self._retry_after_header,
        )

        if not allowed:
            response = JSONResponse(
                status_code=429,
                content={
                    "detail": self._error_message,
                    "code": self._error_code,
                    "details": _rate_limit_details(
                        retry_after=retry_after,
                        limit=limit,
                    ),
                },
                headers=headers,
            )
            await response(scope, receive, send)
            return

        if not headers:
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            """Stamp the limit headers on the response start message.

            Args:
                message (Message): The ASGI message sent downstream.
            """
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(headers)
            await send(message)

        await self.app(scope, receive, send_with_headers)


__all__: list[str] = [
    "BlockListingStore",
    "MemoryRateLimitStore",
    "RateLimitMiddleware",
    "RateLimitResult",
    "RateLimitStore",
    "RedisRateLimitStore",
    "key_by_header",
    "key_by_ip",
    "key_by_jwt_claim",
    "key_by_jwt_subject",
]

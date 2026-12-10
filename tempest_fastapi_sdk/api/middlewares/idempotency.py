"""``Idempotency-Key`` middleware for safe mutation retries.

Implements the well-known idempotency pattern used by Stripe, AWS,
GitHub and most modern payment APIs:

1. Client sends a mutating request (``POST`` / ``PUT`` / ``PATCH``
   / ``DELETE``) with a unique ``Idempotency-Key`` header.
2. Server processes the request once and stores the full response
   keyed by ``(method, path, key)``.
3. Any retry of the same request returns the cached response —
   no duplicate row in the database, no double charge.

The middleware is **opt-in per request**: requests without the
``Idempotency-Key`` header pass straight through, so existing
endpoints keep working. Only handlers the client explicitly marks
get the guarantee.

Pluggable storage
-----------------

The cache backend is abstracted behind :class:`IdempotencyStore`
so deployments can pick what they have already:

* :class:`MemoryIdempotencyStore` — in-process dict with TTL.
  Fine for single-replica services / tests.
* :class:`RedisIdempotencyStore` — backed by an async ``redis``
  client. Required when more than one replica serves traffic,
  otherwise replicas can't see each other's cached responses.

Keys are scoped to the caller
-----------------------------

The header value is chosen by the client, so it is not on its own a safe
cache key: two callers that pick the same string on the same endpoint —
by collision or by one guessing the other's — would share an entry, and
the replay hands back the stored **response**, body and headers included.
The middleware therefore folds a digest of the request's credentials
(``Authorization``, ``Cookie``, ``X-Token`` and ``X-API-Key`` by default;
``credential_headers=`` changes the list) into the key, so an entry is only
ever replayed to the credentials that created it. ``principal_resolver=``
overrides that with your own notion of identity (an API-key id) when
credentials alone are too coarse or too fine.

A request with **no** credentials has no identity to scope by, so by
default it is not cached at all: it passes straight to the handler, exactly
as if it carried no ``Idempotency-Key``. Endpoints such as login carry the
secret in the body and return a token pair, and a shared anonymous scope
would replay one caller's tokens to anyone who repeats the key.
``allow_anonymous=True`` restores a shared anonymous scope for services
whose anonymous mutations are safe to replay across callers.

Each entry is bound to the request
----------------------------------

The stored entry carries a digest of the method, path, query string and
body. A later request under the same key whose digest differs is answered
``422`` (``code="IDEMPOTENCY_KEY_REUSED"``) instead of being replayed, the
behaviour Stripe documents: a key reused for a different request is a client
bug, and silently returning the first request's response hides it.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tempest_fastapi_sdk.api.middlewares._credentials import (
    DEFAULT_CREDENTIAL_HEADERS,
    credential_digest,
    normalize_credential_headers,
)
from tempest_fastapi_sdk.api.middlewares._streaming import (
    RawHeaders,
    capture_response,
    is_unbounded_stream,
    send_buffered,
)


class _RedisLike(Protocol):
    """Minimal async-Redis surface used by :class:`RedisIdempotencyStore`.

    Lets the store accept any client (``redis.asyncio.Redis``,
    ``fakeredis.aioredis``, an in-house wrapper) without coupling
    the SDK to ``redis-py`` for type-checking purposes.
    """

    def get(self, key: str, /) -> Awaitable[str | bytes | None]:
        """Return the stored value (or ``None`` when absent).

        Declared with a positional-only parameter and an ``Awaitable``
        return rather than as ``async def``: ``redis.asyncio.Redis`` names
        the parameter ``name`` and returns ``Awaitable``, not ``Coroutine``,
        so an ``async def`` member typed ``key`` rejects the very client
        this protocol exists to accept.

        Args:
            key (str): The idempotency key from the request header.

        Returns:
            Awaitable[str | bytes | None]: The stored payload, or ``None``
            on a miss.
        """
        ...

    def set(self, key: str, value: str, /, *, ex: int) -> Awaitable[object]:
        """Store ``value`` under ``key`` with TTL ``ex`` (seconds).

        Args:
            key (str): The idempotency key from the request header.
            value (str): The serialized payload to store.
            ex (int): Time-to-live in seconds.

        Returns:
            Awaitable[object]: Whatever the client returns; the caller
            ignores it.
        """
        ...


IDEMPOTENCY_HEADER: str = "Idempotency-Key"
"""Header name canonical to the industry: Stripe, AWS and GitHub all use it."""

_MUTATING_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
"""Verbs the middleware caches; reads are idempotent and replaying them wastes
the cache."""

_UNREPLAYABLE_HEADERS: frozenset[str] = frozenset({"set-cookie"})
"""Never replayed: a ``Set-Cookie`` minted for the original caller would be
re-issued to whoever replays the key, handing over that session."""

_KEY_REUSED_CODE: str = "IDEMPOTENCY_KEY_REUSED"
"""``code`` of the ``422`` answered when a key is reused for another request."""


def _request_fingerprint(method: str, path: str, query: str, body: bytes) -> str:
    """Digest the parts of a request an idempotent replay must match.

    Each part is length-prefixed so two different requests can never
    concatenate into the same input.

    Args:
        method (str): The HTTP method.
        path (str): The URL path.
        query (str): The raw query string.
        body (bytes): The raw request body.

    Returns:
        str: The sha256 hex digest.
    """
    digest = hashlib.sha256()
    for part in (method.encode(), path.encode(), query.encode(), body):
        digest.update(len(part).to_bytes(8, "big"))
        digest.update(part)
    return digest.hexdigest()


def _cache_key(principal: str, method: str, path: str, key: str) -> str:
    """Join the parts that scope an idempotency entry, unambiguously.

    The parts were once joined with a bare ``:``, so path ``/a:b`` with key
    ``c`` and path ``/a`` with key ``b:c`` produced the same string and the
    second request was answered ``422`` against the first one's entry. Each
    part now has ``%`` escaped as ``%25`` and ``:`` as ``%3A`` before the
    join, so the ``:`` separators are the only ones left and distinct parts
    can never produce the same key.

    Escaping rather than hashing keeps the stored key byte-identical to the
    old format whenever no part contains ``:`` or ``%`` — the common case,
    where the principal is a hex digest, the method a verb, the path plain
    and the key a UUID — so entries written before the change keep being
    found. An entry whose path, key or principal did contain one of them is
    stored under a key the new code never builds: a retry of it within the
    entry's TTL runs the handler again, once.

    Args:
        principal (str): The caller identity from the resolver or the
            credential digest.
        method (str): The HTTP method.
        path (str): The URL path.
        key (str): The ``Idempotency-Key`` header value.

    Returns:
        str: The scoped store key.
    """
    return ":".join(
        part.replace("%", "%25").replace(":", "%3A")
        for part in (principal, method, path, key)
    )


@dataclass(frozen=True, slots=True)
class CachedResponse:
    """Serialized response stored under an idempotency key.

    Attributes:
        status_code (int): HTTP status of the original response.
        headers (list[tuple[str, str]]): Response headers as a flat
            list of ``(name, value)`` pairs (preserving duplicates
            for ``Set-Cookie``).
        body (bytes): Raw response body bytes.
        media_type (str | None): Original ``Content-Type``.
        fingerprint (str): Digest of the request that produced the response
            (method, path, query and body). Empty for entries that are not
            bound to a request, such as the response cache's.
    """

    status_code: int
    headers: list[tuple[str, str]]
    body: bytes
    media_type: str | None
    fingerprint: str = ""


@runtime_checkable
class IdempotencyStore(Protocol):
    """Protocol every idempotency cache implements."""

    async def get(self, key: str) -> CachedResponse | None:
        """Return the cached response for ``key`` or ``None`` when missing.

        Args:
            key (str): The idempotency key from the request header.

        Returns:
            CachedResponse | None: The stored response, or ``None`` on a miss.
        """
        ...

    async def set(
        self,
        key: str,
        response: CachedResponse,
        *,
        ttl_seconds: int,
    ) -> None:
        """Store ``response`` under ``key`` with a TTL.

        Args:
            key (str): The idempotency key from the request header.
            response (CachedResponse): The response to remember for replays.
            ttl_seconds (int): How long the entry stays replayable.
        """
        ...


_SWEEP_EVERY: int = 1000
"""Store operations between two sweeps of expired entries.

The value :class:`~tempest_fastapi_sdk.api.middlewares.quota.MemoryQuotaStore`
already uses: a sweep walks every entry, so running it once per thousand
operations keeps its cost per operation a thousandth of the table size.
"""


class _ExpiringEntries[V]:
    """A ``dict`` of values with an expiry each, swept as it is used.

    Without the sweep an expired entry only leaves when the **same** key is
    read again, and the keys these stores hold (client-chosen idempotency
    keys, URLs with a query string) mostly never come back: a long-lived
    process kept every one of them. Every :data:`_SWEEP_EVERY` reads or
    writes, every expired entry is dropped.

    With ``max_entries`` set, a write of a new key into a full table first
    drops the expired entries and then, if still full, the entry written
    longest ago (overwriting a key moves it to the back of that order).
    """

    __slots__ = ("_entries", "_max_entries", "_ops")

    def __init__(self, *, max_entries: int | None) -> None:
        """Initialize the empty table.

        Args:
            max_entries (int | None): The most entries kept at once, or
                ``None`` for no bound beyond expiry.

        Raises:
            ValueError: When ``max_entries`` is not positive.
        """
        if max_entries is not None and max_entries < 1:
            raise ValueError("max_entries must be positive")
        self._entries: dict[str, tuple[float, V]] = {}
        self._max_entries: int | None = max_entries
        self._ops: int = 0

    def __len__(self) -> int:
        """Return how many entries are held, expired ones not yet swept included.

        Returns:
            int: The table size.
        """
        return len(self._entries)

    def _tick(self, now: float) -> None:
        """Count one operation and sweep when the count comes round.

        Args:
            now (float): The current monotonic time.
        """
        self._ops += 1
        if self._ops >= _SWEEP_EVERY:
            self._ops = 0
            self.sweep(now)

    def sweep(self, now: float) -> None:
        """Drop every entry whose expiry is not after ``now``.

        Args:
            now (float): The current monotonic time.
        """
        expired = [
            key for key, (expires_at, _) in self._entries.items() if expires_at <= now
        ]
        for key in expired:
            del self._entries[key]

    def get(self, key: str, now: float) -> V | None:
        """Return the live value for ``key``, dropping it when expired.

        Args:
            key (str): The entry key.
            now (float): The current monotonic time.

        Returns:
            V | None: The value, or ``None`` when absent or expired.
        """
        self._tick(now)
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at <= now:
            del self._entries[key]
            return None
        return value

    def set(self, key: str, value: V, expires_at: float, now: float) -> None:
        """Store ``value`` under ``key`` until ``expires_at``.

        Args:
            key (str): The entry key.
            value (V): The value to store.
            expires_at (float): Monotonic time the entry stops being live.
            now (float): The current monotonic time.
        """
        self._tick(now)
        self._entries.pop(key, None)
        if self._max_entries is not None and len(self._entries) >= self._max_entries:
            self.sweep(now)
            while len(self._entries) >= self._max_entries:
                del self._entries[next(iter(self._entries))]
        self._entries[key] = (expires_at, value)


class MemoryIdempotencyStore:
    """In-process :class:`IdempotencyStore` with TTL eviction.

    Single-replica only — a second replica won't see entries
    stored by the first. Suitable for dev, tests, and small
    services that haven't scaled out yet.

    An expired entry is dropped when its key is read, and every 1000
    reads or writes a sweep drops every other expired entry, so keys
    that never come back do not accumulate. ``max_entries`` bounds the
    table outright.
    """

    def __init__(self, *, max_entries: int | None = None) -> None:
        """Initialize the in-memory store.

        Args:
            max_entries (int | None): The most entries kept at once.
                ``None`` (default) bounds the table only by expiry. When
                set, storing a new key in a full table drops the expired
                entries and then, if still full, the entry stored longest
                ago — a retry of that key afterwards is not recognized and
                runs the handler again, so size it above the keys you
                expect inside one ``ttl_seconds``.

        Raises:
            ValueError: When ``max_entries`` is not positive.
        """
        self._store: _ExpiringEntries[CachedResponse] = _ExpiringEntries(
            max_entries=max_entries
        )

    async def get(self, key: str) -> CachedResponse | None:
        """Return the cached response, evicting if expired.

        Args:
            key (str): The idempotency key from the request header.

        Returns:
            CachedResponse | None: The stored response, or ``None`` on a miss.
        """
        return self._store.get(key, time.monotonic())

    async def set(
        self,
        key: str,
        response: CachedResponse,
        *,
        ttl_seconds: int,
    ) -> None:
        """Store the response with an expiry.

        Args:
            key (str): The idempotency key from the request header.
            response (CachedResponse): The response to remember for replays.
            ttl_seconds (int): How long the entry stays replayable.
        """
        now = time.monotonic()
        self._store.set(key, response, now + ttl_seconds, now)


class RedisIdempotencyStore:
    """:class:`IdempotencyStore` backed by an async ``redis`` client.

    The cached payload is encoded as JSON so the schema stays
    portable across SDK versions: ``{"status_code", "headers",
    "body_b64", "media_type"}`` with the body base64-encoded
    because Redis values are bytes.

    Use this in production / multi-replica deployments. Requires
    the ``[cache]`` extra so the ``redis`` async client is
    available.
    """

    def __init__(
        self,
        client: _RedisLike,
        *,
        prefix: str = "idem:",
    ) -> None:
        """Initialize.

        Args:
            client (_RedisLike): Async Redis-like client exposing
                ``get(key)`` / ``set(key, value, ex)`` (e.g.
                ``redis.asyncio.Redis`` or any equivalent).
            prefix (str): Key prefix so idempotency entries don't
                collide with other cached data.
        """
        self.client: _RedisLike = client
        self.prefix: str = prefix

    def _key(self, key: str) -> str:
        return f"{self.prefix}{key}"

    async def get(self, key: str) -> CachedResponse | None:
        """Fetch and decode the cached response.

        Args:
            key (str): The idempotency key from the request header.

        Returns:
            CachedResponse | None: The stored response, or ``None`` on a miss.
        """
        import base64

        raw = await self.client.get(self._key(key))
        if raw is None:
            return None
        payload = json.loads(raw)
        return CachedResponse(
            status_code=payload["status_code"],
            headers=[tuple(h) for h in payload["headers"]],
            body=base64.b64decode(payload["body_b64"]),
            media_type=payload.get("media_type"),
            fingerprint=str(payload.get("fingerprint", "")),
        )

    async def set(
        self,
        key: str,
        response: CachedResponse,
        *,
        ttl_seconds: int,
    ) -> None:
        """Serialize and write with EXPIRE.

        Args:
            key (str): The idempotency key from the request header.
            response (CachedResponse): The response to remember for replays.
            ttl_seconds (int): How long the entry stays replayable.
        """
        import base64

        payload = json.dumps(
            {
                "status_code": response.status_code,
                "headers": list(response.headers),
                "body_b64": base64.b64encode(response.body).decode("ascii"),
                "media_type": response.media_type,
                "fingerprint": response.fingerprint,
            }
        )
        await self.client.set(self._key(key), payload, ex=ttl_seconds)


class IdempotencyMiddleware:
    """ASGI middleware caching responses by ``Idempotency-Key``.

    Only mutating verbs (``POST`` / ``PUT`` / ``PATCH`` /
    ``DELETE``) are eligible. The key is scoped per
    ``(caller, method, path, key)`` so a key reused across different
    endpoints — or by a different caller — doesn't collide, and a hit
    replays only when the method, path, query and body match the request
    that created the entry (``422`` otherwise). Requests without
    credentials are not cached unless ``allow_anonymous=True``.

    Add to FastAPI like any other ASGI middleware:

        from tempest_fastapi_sdk.api import (
            IdempotencyMiddleware,
            MemoryIdempotencyStore,
        )

        app.add_middleware(
            IdempotencyMiddleware,
            store=MemoryIdempotencyStore(),
            ttl_seconds=24 * 3600,
        )
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        store: IdempotencyStore,
        ttl_seconds: int = 24 * 3600,
        header_name: str = IDEMPOTENCY_HEADER,
        principal_resolver: Callable[[Request], str] | None = None,
        cache_server_errors: bool = False,
        credential_headers: tuple[str, ...] = DEFAULT_CREDENTIAL_HEADERS,
        allow_anonymous: bool = False,
    ) -> None:
        """Initialize the middleware.

        Args:
            app (ASGIApp): The wrapped ASGI app.
            store (IdempotencyStore): Backend used to cache responses.
                Pass :class:`MemoryIdempotencyStore` for single-replica
                deployments, :class:`RedisIdempotencyStore` otherwise.
            ttl_seconds (int): How long to keep cached responses.
                Stripe defaults to 24 hours — long enough to cover
                client retries with exponential backoff.
            header_name (str): Header carrying the idempotency key.
                Defaults to the canonical ``Idempotency-Key``.
            principal_resolver (Callable[[Request], str] | None): Returns
                the caller identity folded into the cache key. ``None``
                (default) digests the ``credential_headers``, which is right
                whenever those carry the identity. Supply your own when
                identity lives elsewhere, and derive it from a credential
                the resolver **verifies** (a signed token's subject): the
                middleware runs before any auth dependency, so a value read
                from a plain client header (a tenant id) isolates nothing.
                An empty string means anonymous. Returning a constant
                restores cross-caller sharing and is unsafe on a
                multi-tenant endpoint.
            cache_server_errors (bool): Whether a ``5xx`` is stored and
                replayed. ``False`` (default) lets the client's retry
                actually reach the handler — a transient failure cached
                for ``ttl_seconds`` would otherwise pin that key to the
                error for as long as the entry lives.
            credential_headers (tuple[str, ...]): Request headers digested
                into the caller identity when ``principal_resolver`` is
                ``None``. The default covers ``Authorization``, ``Cookie``,
                ``X-Token`` (the header of ``make_token_dependency``) and
                ``X-API-Key``; add the header your own auth reads when it is
                none of those.
            allow_anonymous (bool): Whether requests without an identity
                (no credential header, or a resolver returning ``""``) share
                one cached scope. ``False`` (default) passes them to the
                handler uncached: anonymous endpoints such as login carry the
                credential in the body, and a shared scope would replay one
                caller's response to another.

        Raises:
            ValueError: When ``credential_headers`` is empty.
        """
        self.app: ASGIApp = app
        self.store: IdempotencyStore = store
        self.ttl_seconds: int = ttl_seconds
        self.header_name: str = header_name
        self.principal_resolver: Callable[[Request], str] | None = principal_resolver
        self.cache_server_errors: bool = cache_server_errors
        self.credential_headers: tuple[str, ...] = normalize_credential_headers(
            credential_headers
        )
        self.allow_anonymous: bool = allow_anonymous
        self._locks: dict[str, asyncio.Lock] = {}
        self._lock_users: dict[str, int] = {}
        self._locks_guard: asyncio.Lock = asyncio.Lock()

    def _principal(self, request: Request) -> str:
        """Return the caller identity to scope the cache key by.

        Args:
            request (Request): The inbound request.

        Returns:
            str: A short, opaque identity token. Empty string for an
            unauthenticated request, which is cached only under
            ``allow_anonymous=True`` (all anonymous callers then share one
            scope).
        """
        if self.principal_resolver is not None:
            return self.principal_resolver(request)
        digest = credential_digest(request, self.credential_headers)
        return "" if digest is None else digest[:32]

    async def _lock_for(self, cache_key: str) -> asyncio.Lock:
        """Return the process-local lock guarding ``cache_key``.

        Serializes concurrent requests that share a key so the second one
        waits and then replays the first's stored response, instead of both
        reaching the handler and doing the work twice. This is per-process:
        with several replicas behind a load balancer the store still
        deduplicates retries, but two *simultaneous* requests landing on
        different replicas can both execute.

        Args:
            cache_key (str): The scoped cache key.

        Returns:
            asyncio.Lock: The lock for that key.
        """
        async with self._locks_guard:
            lock = self._locks.get(cache_key)
            if lock is None:
                lock = asyncio.Lock()
                self._locks[cache_key] = lock
            self._lock_users[cache_key] = self._lock_users.get(cache_key, 0) + 1
            return lock

    async def _release_lock(self, cache_key: str) -> None:
        """Give up this request's claim on the lock for ``cache_key``.

        The lock is dropped once no request holds **or waits for** it,
        which keeps :attr:`_locks` from growing once per key seen — over a
        long-lived process with client-generated keys an unbounded leak.

        Every :meth:`_lock_for` is counted and every call here uncounts
        one. ``lock.locked()`` alone is not enough: the moment the holder
        releases, ``locked()`` is ``False`` while a waiter has been woken
        but not yet run, and dropping the lock then let a third request
        create a fresh lock and run the handler next to that waiter. That
        only showed when the holder stored nothing (a ``5xx``), since a
        stored entry is replayed to both.

        Args:
            cache_key (str): The scoped cache key.
        """
        async with self._locks_guard:
            users = self._lock_users.get(cache_key, 0) - 1
            if users > 0:
                self._lock_users[cache_key] = users
                return
            self._lock_users.pop(cache_key, None)
            lock = self._locks.get(cache_key)
            if lock is not None and not lock.locked():
                del self._locks[cache_key]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Replay the cached response when the same key reappears.

        Pure ASGI: anything that is not an HTTP request with a mutating
        method, an ``Idempotency-Key`` and (unless ``allow_anonymous``) a
        caller identity goes to the wrapped app untouched, lifespan and
        websocket scopes included.

        Args:
            scope (Scope): The ASGI connection scope.
            receive (Receive): The ASGI ``receive`` callable.
            send (Send): The ASGI ``send`` callable.
        """
        if scope["type"] != "http" or scope["method"] not in _MUTATING_METHODS:
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        key = request.headers.get(self.header_name)
        if not key:
            await self.app(scope, receive, send)
            return

        principal = self._principal(request)
        if not principal and not self.allow_anonymous:
            await self.app(scope, receive, send)
            return

        path = request.url.path
        cache_key = _cache_key(principal, request.method, path, key)
        body = await request.body()
        fingerprint = _request_fingerprint(
            request.method, path, request.url.query, body
        )
        lock = await self._lock_for(cache_key)
        try:
            async with lock:
                await self._serve_locked(
                    scope, _replay_body(body, receive), send, cache_key, fingerprint
                )
        finally:
            await self._release_lock(cache_key)

    async def _serve_locked(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        cache_key: str,
        fingerprint: str,
    ) -> None:
        """Serve the cached response for ``cache_key`` or produce and store it.

        A hit whose stored fingerprint differs from ``fingerprint`` is not
        replayed: it is answered ``422``. That includes entries written
        before fingerprints existed, which carry an empty one.

        A miss runs the wrapped app. A body that may never end
        (:func:`~._streaming.is_unbounded_stream`) is streamed through and
        not stored; any other is held, stored, and then sent with the
        headers the handler set, duplicates included.

        Args:
            scope (Scope): The ASGI connection scope.
            receive (Receive): A ``receive`` that yields the already-read
                request body first.
            send (Send): The ASGI ``send`` callable.
            cache_key (str): The caller-scoped cache key.
            fingerprint (str): Digest of this request, from
                :func:`_request_fingerprint`.
        """
        cached = await self.store.get(cache_key)
        if cached is not None:
            if not hmac.compare_digest(cached.fingerprint, fingerprint):
                rejection = JSONResponse(
                    status_code=422,
                    content={
                        "detail": (
                            f"{self.header_name} was already used for a "
                            "different request"
                        ),
                        "code": _KEY_REUSED_CODE,
                        "details": {},
                    },
                )
                await rejection(scope, receive, send)
                return
            await send_buffered(
                send, cached.status_code, _replay_headers(cached), cached.body
            )
            return

        captured = await capture_response(
            self.app,
            scope,
            receive,
            send,
            should_buffer=_is_bounded,
        )
        if captured is None:
            return

        replayable_headers = [
            (name.decode("latin-1"), value.decode("latin-1"))
            for name, value in captured.headers
            if name.decode("latin-1").lower() not in _UNREPLAYABLE_HEADERS
        ]
        if self.cache_server_errors or captured.status < 500:
            await self.store.set(
                cache_key,
                CachedResponse(
                    status_code=captured.status,
                    headers=replayable_headers,
                    body=captured.body,
                    media_type=None,
                    fingerprint=fingerprint,
                ),
                ttl_seconds=self.ttl_seconds,
            )
        await send_buffered(send, captured.status, captured.headers, captured.body)


def _replay_headers(cached: CachedResponse) -> RawHeaders:
    """Rebuild the raw header list a replay sends, repeated names included.

    The pairs go out in stored order, so two ``Link`` headers replay as two
    (a ``dict`` keeps only the last). ``Set-Cookie`` is dropped even though
    it is no longer stored, for entries an older release wrote with it.
    ``Content-Type`` and ``Content-Length`` are filled in from
    :attr:`CachedResponse.media_type` and the body only when the stored
    headers lack them, which only entries from a custom store do.

    Args:
        cached (CachedResponse): The stored response.

    Returns:
        RawHeaders: The headers, latin-1 encoded with lowercase names.
    """
    headers: RawHeaders = [
        (name.lower().encode("latin-1"), value.encode("latin-1"))
        for name, value in cached.headers
        if name.lower() not in _UNREPLAYABLE_HEADERS
    ]
    names = {name for name, _ in headers}
    if cached.media_type is not None and b"content-type" not in names:
        headers.append((b"content-type", cached.media_type.encode("latin-1")))
    if b"content-length" not in names:
        headers.append((b"content-length", str(len(cached.body)).encode("latin-1")))
    return headers


def _is_bounded(status: int, headers: RawHeaders) -> bool:
    """Return whether a response is safe to hold back and store.

    Args:
        status (int): The response status (any status is stored; the
            ``5xx`` policy is applied after the body is read).
        headers (RawHeaders): The response's raw headers.

    Returns:
        bool: ``True`` unless the body may never end.
    """
    return not is_unbounded_stream(headers)


def _replay_body(body: bytes, receive: Receive) -> Receive:
    """Return a ``receive`` that yields ``body`` once, then defers to ``receive``.

    The middleware reads the whole request body to fingerprint it, which
    consumes it from the server's channel; the wrapped app reads it again
    from here. Later calls (``http.disconnect``) go to the real channel.

    Args:
        body (bytes): The request body already read.
        receive (Receive): The server's ``receive`` callable.

    Returns:
        Receive: The replaying ``receive``.
    """
    delivered = False

    async def replay() -> Message:
        """Yield the stored body on the first call, the real channel after.

        Returns:
            Message: An ``http.request`` with the whole body, then whatever
            the server sends.
        """
        nonlocal delivered
        if delivered:
            return await receive()
        delivered = True
        return {"type": "http.request", "body": body, "more_body": False}

    return replay


__all__: list[str] = [
    "IDEMPOTENCY_HEADER",
    "CachedResponse",
    "IdempotencyMiddleware",
    "IdempotencyStore",
    "MemoryIdempotencyStore",
    "RedisIdempotencyStore",
]

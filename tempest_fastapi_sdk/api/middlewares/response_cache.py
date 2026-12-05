"""HTTP response caching: ETag / conditional-GET / ``Cache-Control``.

Two wins, layered:

* **ETag + conditional GET (always on).** Every cacheable response gets a
  strong ``ETag`` (a hash of the body) and a ``Cache-Control`` header. When the
  client sends a matching ``If-None-Match``, the middleware answers ``304 Not
  Modified`` with an empty body — the handler still runs, but the bytes never
  go over the wire.

* **Server-side response cache (opt-in via ``store=``).** With a
  :class:`ResponseCacheStore` wired, a cacheable ``GET`` / ``HEAD`` response is
  stored for ``ttl_seconds``; a later matching request is served **without
  running the handler at all** (``X-Cache: HIT``), and an ``If-None-Match`` hit
  against the stored ETag still short-circuits to ``304``.

Only safe methods and successful responses are cached, and responses that opt
out (``Cache-Control: no-store``/``private`` or a ``Set-Cookie``) are never
stored. Vary the cache key on request headers with ``vary=`` (also emitted as a
``Vary`` response header). The store mirrors the idempotency store shape
(memory + Redis, raw client), so it composes with the SDK's existing Redis.

**Credentialed requests never share a cache entry.** A request carrying any
credential header (``Authorization``, ``Cookie``, ``X-Token``, ``X-API-Key``
by default; ``credential_headers=`` changes the list) bypasses the shared
store entirely,
because its response is presumed to be about *that* caller — caching it under
a key made of method + path would serve one user's data to the next. Those
requests still get an ``ETag`` and a ``304``, which is per-response and safe.
Pass ``cache_credentialed=True`` to opt a deployment back in; the credential
headers are then folded (hashed) into the key so each caller gets its own
entry. The emitted ``Cache-Control`` also defaults to ``private``, so no
browser or CDN in the path stores a personalized response either.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Awaitable, Callable
from typing import Protocol, runtime_checkable

from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from tempest_fastapi_sdk.api.middlewares._credentials import (
    DEFAULT_CREDENTIAL_HEADERS,
    credential_digest,
    normalize_credential_headers,
)
from tempest_fastapi_sdk.api.middlewares._exempt import PathExemption
from tempest_fastapi_sdk.api.middlewares._streaming import (
    RawHeaders,
    capture_response,
    header_value,
    is_unbounded_stream,
    send_buffered,
)
from tempest_fastapi_sdk.api.middlewares.idempotency import (
    CachedResponse,
    _ExpiringEntries,
)
from tempest_fastapi_sdk.utils._http_cache import etag_matches

_ETAG_HEADER = "etag"


def _compute_etag(body: bytes) -> str:
    """Return a strong ETag (quoted sha256 hex) for ``body``.

    Args:
        body (bytes): The response body.

    Returns:
        str: The quoted ETag value (e.g. ``'"a1b2..."'``).
    """
    return f'"{hashlib.sha256(body).hexdigest()}"'


@runtime_checkable
class ResponseCacheStore(Protocol):
    """Where full cached responses live (get/set with TTL)."""

    async def get(self, key: str) -> CachedResponse | None:
        """Return the cached response for ``key``, or ``None``.

        Args:
            key (str): The cache key.

        Returns:
            CachedResponse | None: The stored response, or ``None`` on miss.
        """
        ...

    async def set(
        self,
        key: str,
        response: CachedResponse,
        *,
        ttl_seconds: int,
    ) -> None:
        """Store ``response`` under ``key`` for ``ttl_seconds``.

        Args:
            key (str): The cache key.
            response (CachedResponse): The response to cache.
            ttl_seconds (int): Time-to-live in seconds.
        """
        ...


class MemoryResponseCacheStore:
    """In-process :class:`ResponseCacheStore` (one worker only).

    Fine for a single process / tests; use :class:`RedisResponseCacheStore` to
    share a cache across workers.

    An expired entry is dropped when its key is read, and every 1000 reads
    or writes a sweep drops every other expired entry — a cache keyed on
    the query string otherwise keeps every URL it ever saw.
    ``max_entries`` bounds the table outright.
    """

    def __init__(self, *, max_entries: int | None = None) -> None:
        """Initialize the empty store.

        Args:
            max_entries (int | None): The most responses kept at once.
                ``None`` (default) bounds the table only by expiry. When
                set, storing a new key in a full table drops the expired
                entries and then, if still full, the entry stored longest
                ago; that URL is a miss on its next request and is stored
                again.

        Raises:
            ValueError: When ``max_entries`` is not positive.
        """
        self._entries: _ExpiringEntries[CachedResponse] = _ExpiringEntries(
            max_entries=max_entries
        )

    async def get(self, key: str) -> CachedResponse | None:
        """Return the live cached response for ``key`` (expired entries drop).

        Args:
            key (str): Cache key derived from method, path and the ``vary``
                headers.

        Returns:
            CachedResponse | None: The stored response, or ``None`` on a miss.
        """
        return self._entries.get(key, time.monotonic())

    async def set(
        self,
        key: str,
        response: CachedResponse,
        *,
        ttl_seconds: int,
    ) -> None:
        """Store ``response`` under ``key`` with a monotonic-clock expiry.

        Args:
            key (str): Cache key derived from method, path and the ``vary``
                headers.
            response (CachedResponse): The response to store.
            ttl_seconds (int): How long the entry stays fresh.
        """
        now = time.monotonic()
        self._entries.set(key, response, now + ttl_seconds, now)


@runtime_checkable
class _RedisLike(Protocol):
    """The subset of ``redis.asyncio.Redis`` the Redis store uses."""

    def get(self, key: str, /) -> Awaitable[str | bytes | None]:
        """Return the raw stored value for ``key``, or ``None`` when absent.

        Positional-only, and typed as returning an ``Awaitable`` rather
        than declared ``async def``: ``redis.asyncio.Redis`` names this
        parameter ``name`` and returns ``Awaitable``, so the stricter
        spelling rejects the client this protocol is written for.

        Args:
            key (str): The cache key.

        Returns:
            Awaitable[str | bytes | None]: The stored payload, or ``None``
            on a miss.
        """
        ...

    def set(self, key: str, value: str, /, *, ex: int) -> Awaitable[object]:
        """Store ``value`` under ``key`` with a TTL.

        Args:
            key (str): The cache key.
            value (str): The payload to store.
            ex (int): Time-to-live in seconds.

        Returns:
            Awaitable[object]: Whatever the client returns; the caller
            ignores it.
        """
        ...


class RedisResponseCacheStore:
    """Redis-backed :class:`ResponseCacheStore`, shared across workers.

    Serializes each response as JSON (body base64-encoded), the same wire shape
    the idempotency store uses.
    """

    def __init__(self, client: _RedisLike, *, prefix: str = "respcache:") -> None:
        """Configure the store.

        Args:
            client (_RedisLike): A raw async Redis client (``get`` / ``set``).
            prefix (str): Key prefix namespacing this cache.
        """
        self._client = client
        self._prefix = prefix

    def _key(self, key: str) -> str:
        """Return the namespaced Redis key."""
        return f"{self._prefix}{key}"

    async def get(self, key: str) -> CachedResponse | None:
        """Return the cached response for ``key``, or ``None`` on miss.

        Args:
            key (str): Cache key derived from method, path and the ``vary``
                headers.

        Returns:
            CachedResponse | None: The stored response, or ``None`` on a miss.
        """
        import base64
        import json

        raw = await self._client.get(self._key(key))
        if raw is None:
            return None
        payload = json.loads(raw)
        return CachedResponse(
            status_code=int(payload["status_code"]),
            headers=[(name, value) for name, value in payload["headers"]],
            body=base64.b64decode(payload["body"]),
            media_type=payload["media_type"],
        )

    async def set(
        self,
        key: str,
        response: CachedResponse,
        *,
        ttl_seconds: int,
    ) -> None:
        """Store ``response`` under ``key`` with ``ex=ttl_seconds``.

        Args:
            key (str): Cache key derived from method, path and the ``vary``
                headers.
            response (CachedResponse): The response to store.
            ttl_seconds (int): How long the entry stays fresh.
        """
        import base64
        import json

        payload = json.dumps(
            {
                "status_code": response.status_code,
                "headers": [[name, value] for name, value in response.headers],
                "body": base64.b64encode(response.body).decode("ascii"),
                "media_type": response.media_type,
            }
        )
        await self._client.set(self._key(key), payload, ex=ttl_seconds)


class ResponseCacheMiddleware:
    """Add ETag / conditional-GET and optional server-side response caching.

    Example:

        >>> app.add_middleware(ResponseCacheMiddleware, ttl_seconds=30)
        >>> app.add_middleware(
        ...     ResponseCacheMiddleware,
        ...     store=RedisResponseCacheStore(redis),
        ...     ttl_seconds=60,
        ...     vary=("Accept-Encoding",),
        ... )
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        store: ResponseCacheStore | None = None,
        ttl_seconds: int = 60,
        max_age: int | None = None,
        cache_control: str | None = None,
        methods: tuple[str, ...] = ("GET", "HEAD"),
        cacheable_status: tuple[int, ...] = (200,),
        vary: tuple[str, ...] = (),
        exempt_paths: tuple[str, ...] = (),
        exempt_prefixes: tuple[str, ...] = (),
        cacheable: Callable[[Request], bool] | None = None,
        cache_credentialed: bool = False,
        credential_headers: tuple[str, ...] = DEFAULT_CREDENTIAL_HEADERS,
    ) -> None:
        """Configure the middleware.

        Args:
            app (ASGIApp): The wrapped application.
            store (ResponseCacheStore | None): When set, full responses are
                cached server-side and served without re-running the handler.
                When ``None``, only ETag / ``304`` handling is applied.
            ttl_seconds (int): Server-cache TTL and the default ``max-age``.
            max_age (int | None): ``Cache-Control: max-age`` value; defaults to
                ``ttl_seconds``.
            cache_control (str | None): Explicit ``Cache-Control`` value; when
                set it overrides the ``max_age``-derived one. The default is
                ``private, max-age=<max_age>`` — ``private`` because the
                middleware cannot know whether a given route's body is
                personalized, and a wrong ``public`` there means a shared
                proxy serves one user's response to another. Set it to
                ``"public, max-age=…"`` deliberately, on a router that only
                serves shared content.
            methods (tuple[str, ...]): HTTP methods eligible for caching.
            cacheable_status (tuple[int, ...]): Status codes eligible for
                caching (default: only ``200``).
            vary (tuple[str, ...]): Request headers folded into the cache key
                and emitted as ``Vary``.
            exempt_paths (tuple[str, ...]): Exact paths that bypass the
                middleware.
            exempt_prefixes (tuple[str, ...]): Path **prefixes** that bypass
                the middleware. ``("/api/sse",)`` covers ``/api/sse/stream``.
                Matching is textual, so it also covers ``/api/sse-legacy``.
            cacheable (Callable[[Request], bool] | None): Optional predicate;
                when it returns ``False`` the request bypasses caching.
            cache_credentialed (bool): Whether a request carrying any of
                ``credential_headers`` may use the shared store. ``False``
                (default) makes such requests bypass it — their response
                belongs to one caller, and the key does not identify
                callers. ``True`` folds a digest of those headers
                into the key, so each set of credentials gets its own entry;
                only turn it on once you have checked that the cached routes
                do not embed a second identity (a tenant header, a
                path-independent session).
            credential_headers (tuple[str, ...]): Request headers whose
                presence marks a request as credentialed. The default covers
                ``Authorization``, ``Cookie``, ``X-Token`` (the header of
                ``make_token_dependency``) and ``X-API-Key``. Add the header
                your own auth reads when it is none of those: a request
                authenticated through an unlisted header looks anonymous, and
                its response would be stored under the shared key and served
                to the next caller before the auth dependency runs.

        Raises:
            ValueError: When ``ttl_seconds`` is not positive, or when
                ``credential_headers`` is empty.
        """
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.app: ASGIApp = app
        self._store = store
        self._ttl = ttl_seconds
        resolved_max_age = ttl_seconds if max_age is None else max_age
        self._cache_control = (
            cache_control
            if cache_control is not None
            else f"private, max-age={resolved_max_age}"
        )
        self._methods = frozenset(methods)
        self._cacheable_status = frozenset(cacheable_status)
        self._vary = tuple(vary)
        self._exempt: PathExemption = PathExemption(
            paths=exempt_paths, prefixes=exempt_prefixes
        )
        self._cacheable = cacheable
        self._cache_credentialed = cache_credentialed
        self._credential_headers: tuple[str, ...] = normalize_credential_headers(
            credential_headers
        )

    def _credentials(self, request: Request) -> str | None:
        """Return a digest of the request's credential headers, if any.

        Args:
            request (Request): The inbound request.

        Returns:
            str | None: A short digest identifying the caller's credentials,
            or ``None`` when the request carries none.
        """
        return credential_digest(request, self._credential_headers)

    def _build_key(self, request: Request, credentials: str | None) -> str:
        """Build the cache key from method, path, query, and varied headers.

        Args:
            request (Request): The inbound request.
            credentials (str | None): Digest from :meth:`_credentials`, folded
                in so two callers never collide on one entry.

        Returns:
            str: The cache key.
        """
        parts = [request.method, request.url.path, request.url.query]
        parts.extend(f"{name}={request.headers.get(name, '')}" for name in self._vary)
        if credentials is not None:
            parts.append(f"cred={credentials}")
        return "|".join(parts)

    def _decorate(self, headers: dict[str, str], etag: str) -> dict[str, str]:
        """Return ``headers`` with ETag / ``Cache-Control`` / ``Vary`` set."""
        headers[_ETAG_HEADER] = etag
        headers.setdefault("cache-control", self._cache_control)
        if self._vary:
            headers["vary"] = ", ".join(self._vary)
        return headers

    def _not_modified(self, etag: str) -> Response:
        """Build a ``304 Not Modified`` response carrying the cache headers."""
        headers = self._decorate({}, etag)
        return Response(status_code=304, headers=headers)

    def _should_buffer(self, status: int, headers: RawHeaders) -> bool:
        """Return whether a downstream response is to be hashed and stored.

        Args:
            status (int): The response status.
            headers (RawHeaders): The response's raw headers.

        Returns:
            bool: ``True`` for a cacheable status whose response does not
            opt out of caching and whose body is known to end.
        """
        if status not in self._cacheable_status or _skip_caching(headers):
            return False
        return not is_unbounded_stream(headers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Serve from cache / ``304`` when possible, else cache the response.

        Pure ASGI: a scope that is not HTTP (lifespan, websocket), a method
        outside ``methods``, an exempt path and a request ``cacheable``
        refuses go to the wrapped app untouched. Otherwise a store hit is
        answered without running the app, and a miss runs it and — for a
        cacheable, bounded response — holds the body to compute its ETag,
        store it, and answer ``304`` or the body.

        Args:
            scope (Scope): The ASGI connection scope.
            receive (Receive): The ASGI ``receive`` callable.
            send (Send): The ASGI ``send`` callable.
        """
        if scope["type"] != "http" or scope["method"] not in self._methods:
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        if self._exempt.matches(request.url.path) or (
            self._cacheable is not None and not self._cacheable(request)
        ):
            await self.app(scope, receive, send)
            return

        credentials = self._credentials(request)
        share_store = credentials is None or self._cache_credentialed
        store = self._store if share_store else None
        key_credentials = credentials if self._cache_credentialed else None
        key = self._build_key(request, key_credentials)
        if_none_match = request.headers.get("if-none-match")

        if store is not None:
            cached = await store.get(key)
            if cached is not None:
                etag = dict(cached.headers).get(
                    _ETAG_HEADER, _compute_etag(cached.body)
                )
                response: Response
                if if_none_match and etag_matches(if_none_match, etag):
                    response = self._not_modified(etag)
                else:
                    headers = self._decorate(dict(cached.headers), etag)
                    headers["x-cache"] = "HIT"
                    response = Response(
                        content=cached.body,
                        status_code=cached.status_code,
                        headers=headers,
                        media_type=cached.media_type,
                    )
                await response(scope, receive, send)
                return

        captured = await capture_response(
            self.app,
            scope,
            receive,
            send,
            should_buffer=self._should_buffer,
        )
        if captured is None:
            return

        etag = _compute_etag(captured.body)
        headers = self._decorate(
            {k.decode("latin-1"): v.decode("latin-1") for k, v in captured.headers},
            etag,
        )

        if store is not None:
            stored = CachedResponse(
                status_code=captured.status,
                headers=list(headers.items()),
                body=captured.body,
                media_type=None,
            )
            await store.set(key, stored, ttl_seconds=self._ttl)

        if if_none_match and etag_matches(if_none_match, etag):
            await self._not_modified(etag)(scope, receive, send)
            return

        if store is not None:
            headers["x-cache"] = "MISS"
        await send_buffered(
            send,
            captured.status,
            [(k.encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()],
            captured.body,
        )


def _skip_caching(headers: RawHeaders) -> bool:
    """Return whether a response opts out of caching.

    Args:
        headers (RawHeaders): The downstream response's raw headers.

    Returns:
        bool: ``True`` when it sets a cookie or declares ``no-store`` /
        ``private`` — such responses are personalized and must not be cached.
    """
    cache_control = (header_value(headers, b"cache-control") or "").lower()
    if "no-store" in cache_control or "private" in cache_control:
        return True
    return header_value(headers, b"set-cookie") is not None


__all__: list[str] = [
    "MemoryResponseCacheStore",
    "RedisResponseCacheStore",
    "ResponseCacheMiddleware",
    "ResponseCacheStore",
]

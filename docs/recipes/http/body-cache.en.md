---
description: "Use to refuse a large body with 413 before parsing, answer 304 with ETag without mixing authenticated requests and mark a per-reader response private."
---

# Body size limit and HTTP cache (ETag / 304)

Use to refuse a large body with 413 before parsing, answer 304 with ETag without mixing authenticated requests and mark a per-reader response `private` with `Vary`.

Part of the [HTTP layer](../http.md) recipe.

## Request body size limit (`BodySizeLimitMiddleware`)

A 2 GB upload against an endpoint that expects JSON kills the worker before
Pydantic validates anything. `BodySizeLimitMiddleware` is pure ASGI and stops it
at the door:

```python
# src/api/app.py
from fastapi import FastAPI
from tempest_fastapi_sdk.api import BodySizeLimitMiddleware

app: FastAPI = FastAPI()

app.add_middleware(
    BodySizeLimitMiddleware,
    max_bytes=2 * 1024 * 1024,                           # 2 MiB for any request
    overrides={"/api/files/upload": 200 * 1024 * 1024},  # 200 MiB for uploads only
    error_message="File larger than allowed.",
)
```

There are **two** checks:

1. **Header** — a `Content-Length` above the cap answers `413` immediately,
   without reading a single body byte. This covers the common case where the
   client knows the size.
2. **Streaming** — on a `chunked` upload (no `Content-Length`), the middleware
   counts the bytes of the `http.request` messages and aborts once the cap is
   crossed.

The response is the SDK's canonical envelope, with HTTP 413 and the cap that
refused the request:
`{"detail": "File larger than allowed.", "code": "REQUEST_BODY_TOO_LARGE", "details": {"max_bytes": 2097152}}`.
`error_message=` and `error_code=` replace the first two fields; without them,
`detail` is `"Request body too large."`.

### One cap per route (`overrides`)

Use `overrides` *(v1.10.0+)* when a route needs a **different** cap, higher or
lower. Each key is a path prefix and the value is the cap in bytes:

- the longest matching prefix wins, in any order;
- `0` lifts the cap of that prefix, as `max_bytes=0` lifts the general one. With
  `max_bytes=0`, only the `overrides` apply;
- a path in `exclude_paths` has no cap even when an `overrides` entry matches it.

Exempting the upload route with `exclude_paths` leaves it with **no cap at all**
here. Prefer `overrides`; `exclude_paths` is for the route that enforces its own
limit.

In the streaming case (and with a lying `Content-Length`, which falls into the
same count), the middleware answers `413` and hands `http.disconnect` to the
app, so a handler that reads the body (`await request.body()`) gets
`ClientDisconnect`. Since #973 that exception is not a server error: the
middleware drops it, and the `ErrorEnvelopeMiddleware` from
`register_exception_handlers` lets it through with no log and no
`on_server_error`. Measured with uvicorn and a 25-byte `chunked` upload against
`max_bytes=10`: before, `ERROR: Exception in ASGI application` with a traceback
(no handlers) or `Unhandled exception during POST /echo` (with handlers); now
only the `413`. A `ClientDisconnect` that did not come from the `413` still
surfaces as before.

### The cap of a single route (`exact_overrides`)

`overrides` match by prefix, and a sibling route inherits the cap: with
`"/api/profiles"` at 200 MiB, `/api/profiles/settings` accepts 200 MiB too. For
an upload that lives at the root of the resource, declare the exact path
*(v1.15.0+)*:

```python
from fastapi import FastAPI
from tempest_fastapi_sdk.api import BodySizeLimitMiddleware

app: FastAPI = FastAPI()

app.add_middleware(
    BodySizeLimitMiddleware,
    max_bytes=2 * 1024 * 1024,
    exact_overrides={"/api/profiles": 200 * 1024 * 1024},
)
```

- it covers `/api/profiles` and `/api/profiles/`, and nothing else;
- it is read before `overrides`;
- it compares the path of the request, not the route template:
  `/orders/{id}/photo` never matches.

!!! info "`exclude_paths` matches by prefix"
    The match is `startswith`, so the more specific the prefix the better —
    `("/api/files",)` exempts everything under `/api/files`. Use it for the
    route that deliberately accepts a large file and enforces its **own** limit
    (via `UploadUtils(max_size=...)`, say). `max_bytes=0` disables the check —
    never ship that to production.

## HTTP response cache (ETag / 304)

`ResponseCacheMiddleware` delivers two performance wins, layered.

**ETag + conditional GET (always on).** Every cacheable response gets a strong `ETag` (a hash of the body) and a `Cache-Control`. When the client sends a matching `If-None-Match`, the middleware answers `304 Not Modified` with no body — the handler still runs, but the bytes never go over the wire.

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import ResponseCacheMiddleware


def create_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(ResponseCacheMiddleware, ttl_seconds=30)   # ETag/304 only
    return app
```

**Server-side cache (opt-in via `store=`).** With a store wired, a cacheable `GET`/`HEAD` response is stored for `ttl_seconds`; a later matching request is served **without running the handler** (`X-Cache: HIT`), and an `If-None-Match` hit against the stored ETag still short-circuits to `304`.

```python
from typing import Any

from fastapi import FastAPI

from tempest_fastapi_sdk.api import RedisResponseCacheStore, ResponseCacheMiddleware


def create_app(redis: Any) -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        ResponseCacheMiddleware,
        store=RedisResponseCacheStore(redis),   # shared across replicas
        ttl_seconds=60,
        vary=("Accept-Encoding",),               # varies the key and emits Vary
    )
    return app
```

Only safe methods (`GET`/`HEAD`) and successful responses (`200` by default) are cached. Responses that opt out — `Cache-Control: no-store`/`private` or a `Set-Cookie` (personalized) — are **never** stored.

!!! tip "Cache key"
    The key is `method|path|query` plus the headers listed in `vary=`. Pass `cacheable=<predicate>` to exclude specific requests, or `exempt_paths=(...)` to skip exact paths. The store mirrors the idempotency one (memory or Redis with a raw client), so it composes with the service's existing Redis.

!!! tip "Bounding `MemoryResponseCacheStore`"
    With the query string in the key, every distinct URL is an entry. Every 1000 reads or writes the in-memory store drops every expired entry, and `MemoryResponseCacheStore(max_entries=5_000)` sets a hard ceiling: a write into a full table drops the expired entries and then, if still full, the entry stored longest ago, which is a `MISS` on its next request and is stored again.

### A stream is never drained (and `exempt_paths` is equality)

Caching means **reading the body to the end** to hash and store it. In a
`text/event-stream` the body only ends when the client disconnects, so
through 0.285.0 an SSE route behind this middleware never answered at all:
the request hung until nginx's `proxy_read_timeout` and became a `504`.

Since 0.286.0 the middleware **passes a stream straight through**. There
is nothing to configure: a response with `Content-Type:
text/event-stream`, or with no `Content-Length`, is neither cached nor
given an `ETag`.

!!! warning "The same was true of `IdempotencyMiddleware`"
    It drains the body so it can replay the response on a retry, and it
    had no exemption list at all. A `POST` that answers with a stream —
    such as `make_genai_router`'s `/generate/stream` — hung the same way
    whenever the client sent an `Idempotency-Key`. It passes through now
    too: a stream is not replayable from any store.

**`exempt_paths` changed meaning in two middlewares.** It was equality in
`ResponseCacheMiddleware`, `RateLimitMiddleware` and
`GracefulShutdownMiddleware`, and prefix in `AccessLogMiddleware` and
`HoneypotBanMiddleware` — one argument name, two behaviours. A service
exempting its SSE route from both passed **the same tuple** to each and
got an exemption in one and a no-op in the other.

Now `exempt_paths` is **equality in all five**, and prefix matching has a
name of its own:

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import AccessLogMiddleware, ResponseCacheMiddleware


def create_app() -> FastAPI:
    """Build an app whose SSE subtree is exempt from both middlewares."""
    app: FastAPI = FastAPI()
    app.add_middleware(
        ResponseCacheMiddleware,
        ttl_seconds=30,
        exempt_paths=("/health/liveness",),      # this path, and only it
        exempt_prefixes=("/api/sse",),           # and everything under /api/sse
    )
    app.add_middleware(
        AccessLogMiddleware,
        exempt_prefixes=("/api/sse",),           # was: exempt_paths
    )
    return app
```

!!! danger "Migration: a prefix `exempt_paths` becomes `exempt_prefixes`"
    Only `AccessLogMiddleware` and `HoneypotBanMiddleware` change
    behaviour. If you passed `exempt_paths=("/api/sse",)` to either of
    them expecting it to cover `/api/sse/stream`, **rename it to
    `exempt_prefixes`** — otherwise the exemption stops applying to child
    routes.

    Widening the other way — making everything a prefix — was rejected on
    purpose: in `RateLimitMiddleware` an exemption is a **hole in the rate
    limit**, and `exempt_paths=("/health",)` would start exempting
    `/health-admin` too, without anyone asking.


### A credentialed request does not share a cache entry

Notice what the key does **not** contain: who asked. If two people's `GET /api/me` land on the same key, the first stored response is served to the second — and to any anonymous caller hitting the same path.

So a request carrying `Authorization`, `Cookie`, `X-Token` or `X-API-Key` **bypasses the shared store**. It still gets an `ETag` and a `304` (both per-response, and safe); it just never enters a cache someone else can read. If your auth reads another header, pass the list in `credential_headers=`. A route gated by `make_token_dependency` also answers `Cache-Control: no-store`, so it stays out of the store even with a `header_name=` the list does not know — as long as the header reaches the response: if the route returns a `Response` of its own, see [the section below](#dependency-headers-on-a-route-that-returns-a-response).

```python
from typing import Any

from fastapi import FastAPI

from tempest_fastapi_sdk.api import RedisResponseCacheStore, ResponseCacheMiddleware


def create_app(redis: Any) -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        ResponseCacheMiddleware,
        store=RedisResponseCacheStore(redis),
        ttl_seconds=60,
        cache_credentialed=True,   # opt in: the key now includes the credential
    )
    return app
```

With `cache_credentialed=True` a digest of the credential headers joins the key, so each caller gets its own entry and caching works for authenticated routes again. Only turn it on after checking that the cached routes do not carry a **second** identity the credential does not stand for (a tenant header, a session independent of the path) — there, credentials alone do not separate enough.

!!! warning "`Cache-Control` defaults to `private`"
    The emitted default is `private, max-age=<max_age>`. The middleware cannot know whether a route's body is personalized, and a wrong `public` there makes a shared proxy serve one user's response to another. Pass `cache_control="public, max-age=…"` **deliberately**, on a router that only serves shared content.

## A response that depends on who reads it (`PrivateResponseMiddleware`)

Use it when the same URL answers different things depending on the user — an
`is_favorite` per reader, a price per customer. A shared cache in front of the
app must not store that response, and the browser cache has to know which header
selects the variant: `Cache-Control: private` and `Vary: Authorization`.

Writing both on the injected `Response` covers the `2xx` only: the exception
handler builds another response, and the `404` of the same route leaves without
them. Mark the **request** instead, in the dependency that resolves the reader:

```python
# src/api/app.py
from fastapi import Depends, FastAPI, Request

from tempest_fastapi_sdk import NotFoundException, register_exception_handlers
from tempest_fastapi_sdk.api import PrivateResponseMiddleware, mark_private_response

app: FastAPI = FastAPI()
app.add_middleware(PrivateResponseMiddleware)
register_exception_handlers(app)


async def get_reader(request: Request) -> str | None:
    """Resolve who is reading, marking the response as theirs."""
    mark_private_response(request)
    return request.headers.get("authorization")


@app.get("/products/{product_id}")
async def get_product(
    product_id: int,
    reader: str | None = Depends(get_reader),
) -> dict[str, bool]:
    """Return a product as this reader sees it."""
    if product_id != 1:
        raise NotFoundException(message="Product not found")
    return {"is_favorite": reader is not None}
```

`GET /products/1` and `GET /products/2` both leave with `Cache-Control: private`
and `Vary: Authorization`. So do the `422` and, with
`register_exception_handlers`, the `500` of an unhandled exception; a route that
did not mark the request gets nothing (`tests/api/test_private_response.py`).

- **Mark before refusing.** A dependency that raises `401` before calling
  `mark_private_response` leaves the `401` without the headers.
- **Token in a cookie.** When the request has no `Authorization` and does send a
  cookie, `Vary` reads `Authorization, Cookie`. A service that delivers the token
  by cookie should pass `vary=("Authorization", "Cookie")`, so the response to a
  visitor with no cookie yet varies on it too.
- **What the route wrote is merged.** `no-store` and `private` stay as they are;
  `public` and `s-maxage` are dropped; `max-age` is kept.
- **Next to `ResponseCacheMiddleware`,** add `PrivateResponseMiddleware`
  **before** it: the cache sees `private` and never stores the marked response,
  which also leaves without an `ETag`. Added after, it keeps its `ETag`/`304`,
  and only the credential headers decide what enters the store.

## Dependency headers on a route that returns a `Response`

Use it when a route behind `make_token_dependency`, `make_rate_limit_dependency` or `make_csrf_token_dependency` returns a `Response` of its own (`JSONResponse`, `StreamingResponse`, `RedirectResponse`…). Those dependencies write headers to the `Response` FastAPI injects into them, and FastAPI copies those headers onto the final response only when the route returns **data**. With a `Response` of its own they are dropped: `make_token_dependency`'s `Cache-Control: no-store`, the per-route limit's `RateLimit-*` and the CSRF token's `Set-Cookie`. Without `no-store`, a cache in front of the app can store the secret-gated response and serve it to someone without the secret.

`DependencyHeadersMiddleware` puts those headers on the response actually sent:

```python
# src/api/app.py
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse

from tempest_fastapi_sdk.api import DependencyHeadersMiddleware, make_token_dependency

app: FastAPI = FastAPI()
app.add_middleware(DependencyHeadersMiddleware)


@app.get("/internal/report", dependencies=[Depends(make_token_dependency("s3cr3t"))])
async def report() -> JSONResponse:
    """Return the report as a response built by hand."""
    return JSONResponse({"ok": True})
```

Measured with `httpx.ASGITransport` (`tests/api/test_dependency_headers.py`): without the middleware, `GET /internal/report` with the right token goes out **without** `Cache-Control`; with it, it goes out with `no-store`, and so does the `401` of a wrong token. The same holds for `StreamingResponse`: the middleware only adds headers to the start message, and the body passes as it came. A route that returns data still gets a single `no-store`: the middleware does not repeat a name/value pair the response already has. A `Cache-Control` the route wrote with another value stays, and `no-store` goes next to it — a cache that sees `no-store` in any of them does not store.

The middleware's position in the stack does not matter. A dependency of yours that writes a header to the injected `Response` gets the same treatment by calling `carry_dependency_headers(request, response)`; without the middleware installed that call does nothing.

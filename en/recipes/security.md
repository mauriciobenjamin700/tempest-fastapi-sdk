# Security

Defensive primitives: rate-limit by failure (login/OTP), opaque single-use tokens, hardened static-file serving with security headers, HttpOnly/Secure/SameSite cookie helpers, and a client-IP resolver scoped to trusted proxy headers.

## Brute-force throttling

`AttemptThrottle` counts failed attempts per key (typically `<endpoint>:<identifier>` — login email, password-reset target, IP, etc.). When the threshold is crossed, `raise_if_blocked` throws `TooManyRequestsException` directly; or you can read `status`/`hit` and decide what to do.

!!! info "`AttemptThrottle` comes from `tempest-common`"
    `AttemptThrottle`, `InMemoryThrottleBackend` and `login_throttle_key` are defined in [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/en/throttle/) and re-exported from `tempest_fastapi_sdk.utils`. A block still raises `TooManyRequestsException` (or the class passed as `exception=`), with the `Retry-After` header.

!!! tip "Using `make_auth_router`? Login is already limited"
    The auth router applies a per-e-mail `AttemptThrottle` to `/auth/login` by default, and accepts per-IP `login_ip_throttle` and `signup_throttle`. See [Login and signup attempt limits](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-flow/endpoints.md#login-and-signup-attempt-limits). This section is for the flow you write by hand.

The constructor takes a `backend` (anything matching the `ThrottleBackend` Protocol) + `max_attempts` + `window_seconds`. For a single process (a dev server, tests) the bundled `InMemoryThrottleBackend` works without Redis; it counts per process, so with more than one worker use the Redis client from `AsyncRedisManager`.

!!! check "`redis.asyncio.Redis` and `fakeredis` satisfy the Protocol, measured"

    Since v0.263.0 every required parameter of `ThrottleBackend` is
    positional-only, so what the client calls its own parameters no longer
    matters. Checked in both type-checkers against redis-py 8.1.0 and
    `fakeredis.aioredis.FakeRedis`: mypy and basedpyright accept both.
    Through v0.262.0 basedpyright rejected both, because the protocol
    demanded `expire(..., seconds=...)` and redis-py calls that parameter
    `time`.

```python
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from tempest_fastapi_sdk import UnauthorizedException
from tempest_fastapi_sdk.exceptions import TooManyRequestsException
from tempest_fastapi_sdk.utils import AttemptThrottle, PasswordUtils
from tempest_fastapi_sdk.cache import AsyncRedisManager

from src.core.settings import settings
from src.db.models import User
from src.db.repositories import UserRepository

# In a service the session comes from `db.get_session_context()`; here, SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

password_utils = PasswordUtils()

users_repo = UserRepository(session)


cache = AsyncRedisManager(settings.REDIS_URL)
throttle: AttemptThrottle


async def on_startup() -> None:
    """Connect Redis and build the throttle at application startup.

    `cache.client` raises RuntimeError until `connect()` runs, so the
    manager must be connected before the throttle is built. Wire this
    to your app lifespan (`FastAPI(lifespan=...)`).
    """
    global throttle
    await (
        cache.connect()
    )  # required — `cache.client` raises RuntimeError until connected
    # `cache.client` is `redis.asyncio.Redis` — matches the ThrottleBackend Protocol
    throttle = AttemptThrottle(
        cache.client,
        max_attempts=5,
        window_seconds=300,  # fixed window; also the TTL applied on the first failure
        namespace="login",  # key prefix — multiple throttles can share a backend
        fail_open=True,  # Redis outage = allow, instead of locking everyone out
    )


async def login(email: str, password: str) -> User:
    key = f"login:{email}"
    await throttle.reserve(key)  # spend 1 attempt before verifying; 429 if over budget

    user = await users_repo.get_or_none({"email": email})
    if user is None or not await password_utils.verify_async(password, user.hashed_password):
        raise UnauthorizedException(message="Invalid credentials.")

    await throttle.reset(key)  # clear counter on success
    return user
```

`throttle.status(key)` (peek, no increment) and `throttle.hit(key)` (increment) both return a `ThrottleStatus` — a frozen dataclass with:

- `attempts: int` — failures recorded in the current window.
- `blocked: bool` — `True` when `attempts >= max_attempts`.
- `retry_after_seconds: int` — seconds until the window resets (`0` when not blocked).

!!! warning "Reserve before verifying"
    `raise_if_blocked` only **reads** the counter. Followed by a `hit` after verification, it bounds sequential attempts but not concurrent ones: a burst of simultaneous requests all read "not blocked" before any `hit` lands, and every one of them checks the password. `reserve` increments (atomically, `INCR`) before the check and refuses whoever goes past `max_attempts`, so at most `max_attempts` verifications run per window. When the attempt is not a failure, `reset` clears the key or `release` gives back just that slot.

Use the fields to build friendly error payloads. `raise_if_blocked` already crafts a `TooManyRequestsException` with the `Retry-After` header — you don't need to read them by hand.

!!! note "Connect the `AsyncRedisManager` at startup"
    `cache.client` raises `RuntimeError` until `connect()` is called. Connect the manager at application startup (via `FastAPI(lifespan=...)` or `on_startup`) before accessing `cache.client` — and call `cache.disconnect()` on shutdown.

!!! warning "`InMemoryThrottleBackend` counts per process"
    Under `uvicorn --workers`, gunicorn or more than one pod, each process keeps its own counter and the effective limit becomes `max_attempts` times the number of workers: that is where the backend is Redis. To test against the Redis API without running one, use [fakeredis](https://github.com/cunla/fakeredis-py) (`pip install fakeredis`): `fakeredis.aioredis.FakeRedis` satisfies the `ThrottleBackend` Protocol (`get`, `incr`, `expire`, `ttl`, `delete`) with a fully in-memory Redis API. Checked in the type-checkers **and** at runtime: `tests/utils/test_throttle.py::TestTheClientsTheRecipeNames` drives a whole window over a `FakeRedis` — counting, blocking, `TooManyRequestsException`, `reset`, and the 900s TTL the first `hit` wrote.

## JWT token types (`typ`)

A service running the bundled auth flow mints three JWTs **with one secret**: the access token, the refresh token, and the intermediate token bridging the two steps of an MFA login. A valid signature therefore says nothing about *which* one arrived — and a route guard that only reads `sub` would take all three.

`typ` is what separates them. `UserAuthService` stamps one on everything it issues:

| Token | `typ` | Valid at |
| --- | --- | --- |
| Access | `ACCESS_TOKEN_TYPE` (`"access"`) | Any authenticated route |
| Refresh | `REFRESH_TOKEN_TYPE` (`"refresh"`) | `POST /auth/refresh` only |
| MFA pending | `MFA_TOKEN_TYPE` (`"mfa"`) | `POST /auth/mfa/verify` only |

`make_bearer_token_dependency` and `make_jwt_user_dependency` accept **only** `access` by default:

```python
from tempest_fastapi_sdk.api import make_bearer_token_dependency
from tempest_fastapi_sdk.utils import ACCESS_TOKEN_TYPE, REFRESH_TOKEN_TYPE, JWTUtils

tokens = JWTUtils(secret="…" * 8)

# Default: access-only. A refresh or MFA-pending token gets a 401.
require_claims = make_bearer_token_dependency(tokens)

# A route that deliberately takes another type (e.g. a rotation endpoint):
require_refresh = make_bearer_token_dependency(
    tokens,
    accepted_typ=(REFRESH_TOKEN_TYPE,),
)
```

!!! danger "Why this matters"
    `/login` returns the `mfa_token` to a client that has proven **only the password**. Without the type check it works as a bearer on every authenticated route — the second factor becomes decoration. Same for the refresh token: it is long-lived on purpose, and accepting it as an access token defeats the reason the access token is short.

!!! note "A token without `typ` still works"
    An access token signed directly with `JWTUtils.encode()` and carrying no type at all is still accepted, otherwise upgrading the SDK would log every live session out. The two legacy markers the SDK already stamped — `refresh: True` and `purpose: "mfa_pending"` — are recognized and **rejected** as access, and so is **any other `purpose`**: a token that declares what it is for (`{"purpose": "password_reset"}`) is a single-purpose token, never a session. A single-purpose token you sign yourself — a reset link, an invite — should stamp its own `typ` (`{"sub": ..., "typ": "password_reset"}`) and check it when it is consumed; then no access guard accepts it, `strict` or not. Use `token_type_allowed()` when you need the same decision outside a dependency.

!!! warning "If **your** service already spelled the type under another claim"
    The default above is safe for tokens this SDK minted, and a hole for tokens
    you minted with a type claim of your own: with no `typ` and none of the
    SDK's two markers, the token lands on "accept", and a refresh token
    authorizes API calls for as long as the refresh TTL lasts.

    The two most common names, `type` and `token_type`, are read **by
    default** (`DEFAULT_LEGACY_TYPE_CLAIMS`), always after `typ`:

    ```python
    from tempest_fastapi_sdk.utils import ACCESS_TOKEN_TYPE, token_type_allowed

    token_type_allowed({"sub": "u1", "type": "refresh"}, [ACCESS_TOKEN_TYPE])
    # False — `type` is read, and refresh is not access

    token_type_allowed(
        {"sub": "u1", "type": "refresh"},
        [ACCESS_TOKEN_TYPE],
        legacy_claims=(),
    )
    # True  — an explicit `legacy_claims` replaces the default; `()` reads none
    ```

    A claim under **another** name stays invisible. For that one, the two
    keyword-only arguments close the hole:

    ```python
    from tempest_fastapi_sdk.utils import ACCESS_TOKEN_TYPE, token_type_allowed

    legacy = {"sub": "u1", "kind": "refresh"}

    token_type_allowed(legacy, [ACCESS_TOKEN_TYPE])
    # True  — the SDK does not know the `kind` claim, and undeclared means accept

    token_type_allowed(
        legacy,
        [ACCESS_TOKEN_TYPE],
        strict=True,
        legacy_claims=("kind",),
    )
    # False — reads the type from your claim, and refuses what stays untyped
    ```

    `legacy_claims` is read in order, and only when `typ` is absent — a new
    token still decides by `typ`. `strict=True` on its own refuses whatever
    stays unclassified, but does **not** switch off the SDK's legacy markers:
    `refresh: True` is still a refresh token, strict or not.

    The factories forward both:

    ```python
    from tempest_fastapi_sdk.api import make_bearer_token_dependency
    from tempest_fastapi_sdk.utils import JWTUtils

    tokens: JWTUtils = JWTUtils(secret="a-32-character-secret-for-tests!")
    claims_dependency = make_bearer_token_dependency(
        tokens,
        strict=True,
        legacy_claims=("kind",),
    )
    ```

    The same pair works on `make_jwt_user_dependency`, on
    `make_mfa_required_dependency`, on
    `UserAuthService.current_user_dependency` and — as `token_strict=` /
    `token_legacy_claims=` — on `make_auth_router`, which is what guards
    `/auth/me`, `/auth/password-change` and the rest of the bundled flow's
    authenticated routes. Measured with `make_bearer_token_dependency`, the
    token presented as a bearer:

    ```text
    {"type": "refresh"}, default                       -> HTTP 401
    {"type": "refresh"}, legacy_claims=()              -> HTTP 200
    {"type": "access"},  default                       -> HTTP 200
    {"kind": "refresh"}, default                       -> HTTP 200
    {"kind": "refresh"}, strict=True                   -> HTTP 401
    {"kind": "refresh"}, strict=True, legacy=("kind",) -> HTTP 401
    {"kind": "access"},  strict=True, legacy=("kind",) -> HTTP 200
    ```

    !!! note "Changed: `type` and `token_type` read by default"
        Until the previous release the `legacy_claims` default was `()`, and
        `{"type": "refresh"}` passed as an access token (HTTP 200). If **your**
        access tokens carry `type`/`token_type` with a value other than
        `"access"`, they are now refused: pass `legacy_claims=()` (or add the
        value to `accepted_typ`) to keep the old reading.

!!! info "`WWW-Authenticate` on the 401"
    Every 401 from the bearer dependencies (`make_bearer_token_dependency`,
    `make_jwt_user_dependency`, `make_mfa_required_dependency`) carries the
    RFC 6750 §3 challenge. Measured with the three dependencies mounted under
    `register_exception_handlers`:

    ```text
    no token                    -> 401 UNAUTHORIZED  WWW-Authenticate: Bearer
    malformed token             -> 401 INVALID_TOKEN WWW-Authenticate: Bearer error="invalid_token"
    expired token               -> 401 TOKEN_EXPIRED WWW-Authenticate: Bearer error="invalid_token"
    ```

    A type refused by `accepted_typ` and a subject declined by the
    `user_loader` also answer with `error="invalid_token"`. The 403
    `MFA_REQUIRED` (valid token without a second factor) carries no header.

## Opaque single-use tokens

`generate_opaque_token()` returns `(plaintext, token_hash)` in one call — `plaintext` is a URL-safe string (default 32 bytes ≈ 43 chars), `token_hash` is the lowercase SHA-256 hex digest (64 chars). You store **only the hash** in the DB; `plaintext` leaves via email/SMS exactly once. Use it for password reset, email confirmation, API keys, opaque session IDs — anything where the issued secret is never inspected again.

!!! info "No pepper, no HMAC"
    The hash is plain SHA-256 (`hashlib.sha256(plain).hexdigest()`) by design: opaque tokens carry 256 bits of entropy (already beyond brute-force reach), so an extra pepper buys no practical security. For low-entropy credentials (human passwords), use `PasswordUtils.hash` (bcrypt) — not these helpers.

```python
from datetime import timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from tempest_fastapi_sdk.utils import (
    generate_opaque_token,
    hash_opaque_token,
    verify_opaque_token,
)
from tempest_fastapi_sdk.utils import utcnow

from src.db.models import PasswordResetToken
from src.db.repositories import UserTokenRepository

# In a service the session comes from `db.get_session_context()`; here, SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

reset_tokens_repo = UserTokenRepository(session)


async def issue_reset_token(user_id: UUID) -> str:
    plaintext, token_hash = generate_opaque_token()
    await reset_tokens_repo.add(
        PasswordResetToken(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=utcnow() + timedelta(hours=1),
        ),
    )
    return plaintext  # show once — never store


async def consume_reset_token(plaintext: str, user_id: UUID) -> bool:
    record = await reset_tokens_repo.get_or_none(
        {"user_id": user_id, "used_at": None},
    )
    if record is None or record.expires_at < utcnow():
        return False
    if not verify_opaque_token(plaintext, record.token_hash):
        return False
    record.used_at = utcnow()
    await reset_tokens_repo.update(record)
    return True
```

!!! tip "For the full flow, use `UserAuthService`"
    Signup + activation + login + password reset with opaque one-shot tokens, TTL, anti-enumeration, and bundled Jinja2 email already ship in [`auth-flow.md`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-flow.md). Use these helpers directly only when you need a custom flow outside `UserAuthService`.

## Hardened static files

`HardenedStaticFiles` extends `starlette.staticfiles.StaticFiles` by stamping anti-XSS headers on every response — defense in depth in case a malicious file ever lands in the directory (upload-validation bypass, manual operator action) and gets served as a stored-XSS primitive.

`DEFAULT_STATIC_SECURITY_HEADERS` applies:

- `X-Content-Type-Options: nosniff` — the browser doesn't sniff the MIME from the bytes.
- `Content-Security-Policy: default-src 'none'; sandbox` — embedded scripts cannot execute; sandbox blocks forms and top-level navigation.
- `Cross-Origin-Resource-Policy: same-site` — bounds cross-origin readability.

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import DEFAULT_STATIC_SECURITY_HEADERS, HardenedStaticFiles

app = FastAPI()
app.mount(
    "/static",
    HardenedStaticFiles(
        directory="public/",
        # Override or extend the defaults — merging is the caller's job.
        security_headers={
            **DEFAULT_STATIC_SECURITY_HEADERS,
            "Cache-Control": "public, max-age=86400, immutable",
        },
    ),
    name="static",
)
```

### Downloads carry the same headers

A file served by `DownloadUtils`, `FileStoreUtils` or
`AsyncS3Client.download_response` does not go through
`HardenedStaticFiles`, but carries the same `DEFAULT_STATIC_SECURITY_HEADERS`
— a header of the same name passed in `headers=` wins. And
`as_attachment=False` only becomes `inline` for a type in
`INLINE_SAFE_MEDIA_TYPES` (raster image, PDF, plain text, audio and video);
HTML and SVG go out as `attachment`. In `X-Accel-Redirect` mode nginx delivers
the bytes, and the headers go in its block. Details in
[Downloads](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/downloads.md#security-headers-and-what-goes-inline) and
[Storage](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/storage.md#the-nginx-block).

## CSRF for cookie-based flows (`CSRFMiddleware`)

A cookie session has a problem a bearer token does not: the browser resends the
cookie **on its own**, even on a request triggered by another site. `SameSite=lax`
blocks most of that, but not a subdomain form POST nor an old client.
`CSRFMiddleware` closes the gap with double-submit:

```python
# src/api/app.py
from fastapi import FastAPI
from tempest_fastapi_sdk.api import CSRFMiddleware

app: FastAPI = FastAPI()

app.add_middleware(
    CSRFMiddleware,
    exclude_paths=("/api/", "/webhooks/"),
)
```

On `POST`/`PUT`/`PATCH`/`DELETE` the request must carry **both** values, equal to
each other: the `csrf_token` cookie and the `X-CSRF-Token` header. Missing or
mismatched, the answer is `403` in the SDK's canonical envelope. `GET`/`HEAD`/
`OPTIONS` always pass. The defaults live in `CSRF_COOKIE_NAME` and
`CSRF_HEADER_NAME`; override with `cookie_name=`/`header_name=`.

!!! info "Why exclude `/api/`"
    A route authenticated by `Authorization: Bearer` is **not** CSRF-vulnerable —
    the browser never attaches that header by itself. Demanding a token there
    would only break mobile clients. Same for a signed webhook
    (`WebhookSignatureVerifier`): the signature already is the authentication.
    `exclude_paths` matches by prefix (`startswith`).

To issue the token, mount `make_csrf_token_dependency()` on the route that
renders the page — it **writes the cookie** when absent (or empty,
`csrf_token=`) and returns the value for the template. Both halves are required: double-submit compares cookie
against header, so a dependency that only returned the value left the cookie
missing and the next `POST` — the very one the page was rendered to make — was
rejected with a 403. If the route returns a `Response` of its own instead of
data, FastAPI drops the dependency's `Set-Cookie`; install
[`DependencyHeadersMiddleware`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/http/body-cache.md#dependency-headers-on-a-route-that-returns-a-response)
so it reaches the response.

```python
# src/api/routers/pages.py
from fastapi import APIRouter, Depends
from tempest_fastapi_sdk.api import make_csrf_token_dependency

router: APIRouter = APIRouter()
csrf_token = make_csrf_token_dependency()


@router.get("/login")
async def login_page(token: str = Depends(csrf_token)) -> dict[str, str]:
    """Render the login shell carrying the CSRF token."""
    return {"csrf_token": token}
```

!!! info "This cookie is deliberately not `HttpOnly`"
    The client has to **read** the value to echo it in the `X-CSRF-Token`
    header — that is the whole double-submit mechanism, and `HttpOnly` would
    break it. It is safe as long as the cookie carries only the CSRF token;
    never put anything else in it. It goes out with `Secure` and
    `SameSite=Lax` by default: use `make_csrf_token_dependency(secure=False)`
    only on a plain-HTTP dev server, and `samesite="none"` (with
    `secure=True`) when the frontend lives on another origin.

The client echoes that value in the header on every write:

```javascript
await fetch("/auth/login", {
  method: "POST",
  credentials: "include",
  headers: { "X-CSRF-Token": token, "Content-Type": "application/json" },
  body: JSON.stringify({ email, password }),
});
```

`generate_csrf_token(n_bytes=32)` is exported for issuing the token outside a
dependency (an SSR handler, for instance).

!!! warning "CSRF only matters when the credential travels automatically"
    Use it when the session lives in a cookie — `AUTH_TOKEN_DELIVERY=cookie`/`both`
    ([auth recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-flow.md)) or a server-side session
    ([sessions recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/sessions.md)). A bearer-only service does not need the
    middleware.

## Session cookies

`set_cookie` / `clear_cookie` write cookies with secure defaults (`HttpOnly=True`, `Secure=True`, `samesite="lax"`). `SameSite` is a **type alias** `Literal["lax", "strict", "none"]` — pass the string literal, not an enum.

```python
from fastapi import Response

from tempest_fastapi_sdk.api import clear_cookie, set_cookie


def login(response: Response, token: str) -> None:
    set_cookie(
        response,
        "session",                 # name (positional)
        token,                     # value (positional)
        max_age=3600,
        samesite="lax",            # "lax" (default), "strict" or "none"
        # secure=True,             # default — set False only for plain HTTP local dev
        # http_only=True,          # default
        path="/",
    )


def logout(response: Response) -> None:
    clear_cookie(response, "session", path="/")
```

!!! warning "`SameSite=\"none\"` requires `Secure=True`"
    When the browser sees `SameSite=None` without `Secure`, it rejects the cookie. The SDK does **not** auto-enable `secure=True` — pass `samesite="none", secure=True` explicitly for cross-site scenarios (iframe widget, OAuth callback from another domain).

## Client IP extraction

`get_client_ip(request)` and `get_client_ip_from_scope(scope)` return the real client IP behind proxies. By a simple design: the function accepts **one** trusted header name (`trusted_header=`) that your infrastructure guarantees only the edge proxy can set (typical: `"x-real-ip"` behind an Nginx that overwrites it, `"cf-connecting-ip"` behind Cloudflare). Without `trusted_header=`, the function falls back to the peer address.

The header's value must be **one** IP address (`parse_client_ip`, over `ipaddress.ip_address`), and comes back in canonical form (`2001:0db8::1` becomes `2001:db8::1`). A list, a port, a hostname or arbitrary text falls back to the peer address — without that, a client the edge forgot to sanitize sent a new value per request and got a fresh rate-limit budget each time.

```python
from fastapi import APIRouter, Request

from tempest_fastapi_sdk.utils import AttemptThrottle, get_client_ip

from src.schemas import LoginIn, LoginOut

# Built in the app lifespan: `cache.client` raises until `connect()` runs.
throttle: AttemptThrottle | None = None

router = APIRouter()


@router.post("/login")
async def login(request: Request, payload: LoginIn) -> LoginOut:
    # Behind Nginx that overwrites X-Real-IP with the actual peer:
    ip = get_client_ip(request, trusted_header="x-real-ip")
    await throttle.reserve(f"login:{ip}")
    ...
```

!!! warning "Configure trust at the edge, not in Python"
    Defense against `X-Forwarded-For` spoofing must happen at the proxy (Nginx, ALB, CloudFront) — the proxy **overwrites** the header with the real peer before the request hits FastAPI. The SDK only reads the header you trust. If you expose the app directly to the internet, **do not** pass `trusted_header=` — fall back to the peer address.

Use `get_client_ip_from_scope(scope, trusted_header=...)` in middleware or WebSocket handlers where only the ASGI scope is reachable.

### One setting for all of them: `TRUSTED_IP_HEADER`

The same header name has to reach **every** place that resolves the IP:
`get_client_ip`, `RateLimitMiddleware`, `AccessLogMiddleware`,
`HoneypotBanMiddleware`. Forgetting one leaves that one keyed on the proxy's
address — every client becomes the same client. `ServerSettings` models the
value once, as `TRUSTED_IP_HEADER`:

```bash
# .env
TRUSTED_IP_HEADER=X-Real-IP
```

```python
from fastapi import FastAPI, Request
from tempest_fastapi_sdk.api import (
    AccessLogMiddleware,
    HoneypotBanMiddleware,
    MemoryBanStore,
    RateLimitMiddleware,
)
from tempest_fastapi_sdk.settings import BaseAppSettings, ServerSettings
from tempest_fastapi_sdk.utils import get_client_ip


class Settings(ServerSettings, BaseAppSettings):
    """Service settings."""


settings = Settings()

app = FastAPI()
app.add_middleware(
    RateLimitMiddleware,
    max_requests=100,
    window_seconds=60.0,
    trusted_ip_header=settings.TRUSTED_IP_HEADER,
)
app.add_middleware(AccessLogMiddleware, trusted_ip_header=settings.TRUSTED_IP_HEADER)
app.add_middleware(
    HoneypotBanMiddleware,
    store=MemoryBanStore(),
    trusted_ip_header=settings.TRUSTED_IP_HEADER,
)


@app.get("/whoami")
async def whoami(request: Request) -> dict[str, str]:
    """Return the IP the app sees."""
    return {"ip": get_client_ip(request, trusted_header=settings.TRUSTED_IP_HEADER)}
```

With `X-Real-IP: 203.0.113.7` on the request, `/whoami` answers
`{"ip": "203.0.113.7"}`. The value is lowercased
(`settings.TRUSTED_IP_HEADER == "x-real-ip"`) and an empty one becomes `None` —
the direct peer.

!!! danger "`X-Forwarded-For` is refused"
    `TRUSTED_IP_HEADER=X-Forwarded-For` (or `Forwarded`) fails validation, with
    the reason in the message: a proxy **appends** to these headers instead of
    overwriting them, so their content is whatever the client sent. Configure
    the edge to overwrite a single-hop header (on Nginx,
    `proxy_set_header X-Real-IP $remote_addr`) or use the CDN's verified header
    (`cf-connecting-ip`, `true-client-ip`).

## Public scheme behind a proxy (`SERVER_PUBLIC_SCHEME`)

With a proxy terminating TLS in front (nginx, Caddy, the platform's load
balancer), the browser speaks `https` to the proxy and the proxy speaks
`http` to the app. Starlette builds every absolute URL — `request.url_for`,
and through it the `action` of each admin panel form — from the connection's
scheme, so the HTTPS page renders `<form action="http://...">`. The browser
flags the password form as **not secure**, and the admin's `Secure` cookies
do not come back on submit.

`ServerSettings` declares the scheme once, and `PublicSchemeMiddleware`
stamps it on every request:

```bash
# .env
SERVER_PUBLIC_SCHEME=https
```

```python
from fastapi import FastAPI, Request
from tempest_fastapi_sdk.api import PublicSchemeMiddleware
from tempest_fastapi_sdk.settings import BaseAppSettings, ServerSettings


class Settings(ServerSettings, BaseAppSettings):
    """Service settings."""


settings = Settings()

app = FastAPI()
app.add_middleware(PublicSchemeMiddleware, scheme=settings.SERVER_PUBLIC_SCHEME)


@app.get("/whereami", name="whereami")
async def whereami(request: Request) -> dict[str, str]:
    """Return the URL the app builds for this route."""
    return {"url": str(request.url_for("whereami"))}
```

With `SERVER_PUBLIC_SCHEME=https`, a request that arrives from the proxy as
`http://api.example.com/whereami` answers
`{"url": "https://api.example.com/whereami"}`. Empty (the default) keeps the
connection's scheme — right for local development with no proxy. Websockets
get `wss`.

Add the middleware **last** in `create_app`: the last `add_middleware` is the
outermost layer, so every layer below it builds URLs in the public scheme.
Projects created by `tempest new` already do this.

!!! warning "Why not `--forwarded-allow-ips`?"
    uvicorn reads `X-Forwarded-Proto` from the IPs listed in
    `FORWARDED_ALLOW_IPS`, and trusts `X-Forwarded-For` along with it. With
    the app port published (`ports:` in compose), a request that skips the
    proxy arrives from the Docker gateway — trusting that subnet lets any
    client forge the forwarded headers, including the IP the rate limit keys
    on. Declared in configuration, the scheme depends on nothing the client
    sends.

The admin panel tells you when this is missing: with `cookie_secure=True`, a
`GET /admin/login` that arrives as `http` on a public host (anything but
`localhost`, `127.0.0.1` and `::1`) logs a `WARNING` on
`tempest_fastapi_sdk.admin.router` naming `SERVER_PUBLIC_SCHEME=https`.

## Scanner bans (`HoneypotBanMiddleware`)

Every public API receives a constant stream of automated scanners requesting
`/.env`, `/.git/config`, `/wp-admin/`, `/phpmyadmin/`, `/xmlrpc.php` and a few
hundred siblings. None of those is a path an honest client ever requests, which
makes **a single hit** a far more reliable signal than anything a rate limiter
can infer from volume.

`RateLimitMiddleware` cannot express this. It answers *did this key exceed N
requests in W seconds*, and a scanner that probes twelve paths once each and
moves on never trips it. The two are complementary: the limiter bounds honest
clients, this bounds dishonest ones.

```python
# src/api/app.py
from fastapi import FastAPI
from tempest_fastapi_sdk.api import HoneypotBanMiddleware, RedisBanStore

from src.db.configs.redis import redis_manager

app: FastAPI = FastAPI()

app.add_middleware(
    HoneypotBanMiddleware,
    store=RedisBanStore(redis_manager.client),
    trusted_ip_header="x-real-ip",
)
```

A banned IP is answered **before** routing, before authentication and before the
rate limiter — the cheapest possible rejection, which is the point of banning
rather than limiting.

### The list is the deliverable

`DEFAULT_HONEYPOT_PATTERNS` is what this middleware really ships: a curated,
versioned set of signatures — dotfiles, PHP recon, CMS scanners, backup/dump
extensions and credential probes — matched against the **path**, none of it
specific to whichever service hosts it. The query string, which carries what the
user types, is matched separately by `DEFAULT_HONEYPOT_QUERY_PATTERNS`, which
only recognizes the PHP-CGI argument injection (`?-d+...`). It is pure research
and it goes stale; coming from the SDK, you pick up new signatures with a bump
instead of maintaining regexes by hand.

It is overridable on purpose, because the judgement is not universal — a service
that legitimately serves `/wp-admin` exists somewhere:

```python
# src/api/app.py
import re

from fastapi import FastAPI
from tempest_fastapi_sdk.api import (
    DEFAULT_HONEYPOT_PATTERNS,
    HoneypotBanMiddleware,
    RedisBanStore,
)

from src.db.configs.redis import redis_manager

app: FastAPI = FastAPI()

EXTRA: tuple[re.Pattern[str], ...] = (re.compile(r"(?:^|/)\.terraform(?:/|$)"),)

app.add_middleware(
    HoneypotBanMiddleware,
    store=RedisBanStore(redis_manager.client),
    patterns=DEFAULT_HONEYPOT_PATTERNS + EXTRA,
    exempt_paths=("/wp-admin",),
)
```

`/.well-known/` is **not** on the list: ACME and `security.txt` live there and
are legitimate, so the dotfile rules name the directories rather than matching a
generic `/.`.

One hit earns a 24-hour ban for the whole IP (and everyone behind the same
NAT), so the list stays clear of what an honest client requests:

- a loose word (`phpinfo`, `server-status`) only matches as a whole path
  segment — a search for `?q=phpinfo` does not ban;
- backup/dump extensions (`.zip`, `.sql`, `.bak`) and the editor-backup `~`
  only match a file at the root or under `/backup/` — the signed download
  `/storage/<bucket>/<uuid>.zip` from `make_local_storage_router` passes;
- `credentials` and `secrets` only match at the root — the auth router's
  `/auth/webauthn/credentials` passes;
- the CMS and database-panel words (`administrator`, `mysql`, `pma`,
  `joomla`, `drupal`, `magento`, `prestashop`) and `config.<ext>` also only
  match at the root — `/api/roles/administrator` and
  `/api/settings/config.json` reach the route. Up to 1.6.1 they matched any
  segment and banned the client.

### A browser request is refused, not banned

A browser sends `Sec-Fetch-Site` on every request to a secure origin (HTTPS or
`localhost`) — including the ones a third-party page makes it send. Up to
1.6.1, an `<img src="https://api.example/.env">` on a site, forum or HTML
e-mail earned the 24-hour ban for whoever opened it, and for everyone behind
the same NAT. Now a probe carrying `Sec-Fetch-Site` (any value) gets the same
`403` but no ban is written; an automated scanner does not send the header and
is still banned on its first hit (`tests/api/test_honeypot_false_bans.py`).

The cost: a scanner that forges the header escapes the ban, not the refusal
(each probe gets `403`). `ban_browser_requests=True` restores the old behavior.
Over plain HTTP the browser sends no fetch metadata, so cross-site still bans.

Until 0.334.1 `patterns=` was matched against `path?query`. A custom pattern
that targets the query moves to `query_patterns=`.

The two sides are matched separately: `patterns=` against the already-decoded
path and `query_patterns=` against the raw query string. A `%3F` in the path
stays path — `GET /a%3F/.env` is refused and banned, and `GET /foo%3F-d+x` is
not read as the query `-d+x`.

### It fails open, by default

Every call into the store is guarded. A store that raises is logged at `WARNING`
and the request proceeds. A blocklist that cannot reach Redis **must** let
traffic through — getting this backwards turns a cache outage into a full
outage. The failure stays visible in the logs rather than being swallowed.

The only effect of a store outage on the write path is that the ban is not
recorded: the offending request is refused either way.

Nor is there a ban when the key is everyone's: an IP that does not resolve
(`"unknown"`, no transport peer and no `trusted_ip_header`) and, since 1.10.0, an IP that is
not public (`172.18.0.1`), which behind a proxy is usually the proxy's own. The probe gets
`403`, and the log names the cause. How to check the proxy, two Nginx in a row and
`ban_private_ips=True`: [The visitor's IP behind a proxy](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/http/client-ip.md).

!!! danger "The IP must come from a header only the edge writes"
    Behind nginx, `X-Forwarded-For` is **appended** to whatever the client sent,
    so its leftmost entry is attacker-chosen. A hand-rolled blocklist that reads
    that header directly bans the wrong IP — and can be induced into banning a
    real user. `trusted_ip_header` is passed through to
    `get_client_ip_from_scope`, which reads **one** edge-set header and falls
    back to the transport peer when it is absent. With no proxy in front, leave
    the parameter out.

### The response says nothing

The 403 carries only `{"detail": "Forbidden"}`. A scanner that learns it is
banned learns to rotate. `status_code=` changes the code if you prefer another;
`ban_seconds=` changes the duration (24 h by default — long enough to outlast a
scan pass, short enough that a recycled address is not punished for its
predecessor).

### Stores

| Store | When |
| --- | --- |
| `MemoryBanStore` | a single worker, or a test. Bans die with the process. |
| `RedisBanStore` | anything with replicas: the ban is shared the moment it is written, and Redis owns the expiry. Needs the `[cache]` extra. |

The contract is `BanStore` — `is_banned(ip)` and
`ban(ip, ttl_seconds=…, reason=…)` — so your own store (Postgres, a reputation
service) drops in without touching the middleware.

## Recap

- `AttemptThrottle` counts failures per key (`login:<email>`, `reset:<ip>`) and
  blocks the key, not the service — brute force gets expensive without
  punishing someone who mistyped once.
- The `typ` claim separates the three JWTs that share one secret: access,
  refresh and the MFA intermediate. Without it, a refresh token would pass as
  an access token.
- `generate_opaque_token()` returns `(plaintext, token_hash)` in one call: the
  plaintext goes in the email, the hash goes in the database, and a table leak
  does not become a login.
- `HardenedStaticFiles` stamps security headers on every response and refuses
  any path that escapes the base — defence in depth against traversal. The
  download helpers carry the same headers and only serve a safe type `inline`.
- `CSRFMiddleware` covers what bearer tokens never need and cookies always do:
  the browser replaying a credential on a request your service did not start.
- `set_cookie` / `clear_cookie` default to `HttpOnly`, `Secure` and a safe
  `SameSite`, and `get_client_ip` resolves the real client IP behind a proxy.
- `TRUSTED_IP_HEADER` on `ServerSettings` carries the same header to
  `get_client_ip` and the three middlewares, and refuses `X-Forwarded-For`.
- `SERVER_PUBLIC_SCHEME=https` with `PublicSchemeMiddleware` makes every
  absolute URL come out as `https://` behind a TLS-terminating proxy — the
  admin login form included.

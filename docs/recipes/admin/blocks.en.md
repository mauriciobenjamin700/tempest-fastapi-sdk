---
description: "Use to list and release blocked throttle and rate-limit keys from the admin panel, with `BlockRegistry`, auditing and a single-process warning."
---

# Blocks — list and unblock active keys

Use to inspect blocked accounts, IPs or rate-limit keys in the admin and clear them with CSRF protection, a single-use nonce and auditing, by wiring a `BlockRegistry`.

Part of the [Admin site](../admin.md) recipe.

`BlockRegistry` gathers `AttemptThrottle` and single-window `RateLimitMiddleware` counters in one place. Passed to `make_admin_router`, it mounts the **Blocks** screen in the sidebar with the router's own throttles already registered.

```python
from fastapi import FastAPI

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.admin import AdminSite, UserModelAuthBackend, make_admin_router
from tempest_fastapi_sdk.api import RateLimitMiddleware
from tempest_fastapi_sdk.db import BaseAuditLogModel, BaseUserModel
from tempest_fastapi_sdk.db.audit import AuditRequestMixin
from tempest_fastapi_sdk.utils import AttemptThrottle, BlockKeyKindEnum, BlockRegistry


class UserModel(BaseUserModel):
    __tablename__ = "users"


class AuditLogModel(AuditRequestMixin, BaseAuditLogModel):
    __tablename__ = "audit_log"


def build_app(
    db: AsyncDatabaseManager,
    reset_throttle: AttemptThrottle,
    secret_key: str,
) -> FastAPI:
    app: FastAPI = FastAPI()
    blocks: BlockRegistry = BlockRegistry()
    blocks.add_throttle(
        "reset-password",
        reset_throttle,
        label="Password reset",
        kind=BlockKeyKindEnum.CUSTOM,
        prefix="reset:",
    )
    app.add_middleware(
        RateLimitMiddleware,
        name="public-api",
        max_requests=60,
        window_seconds=60.0,
        trusted_ip_header="x-real-ip",
        blocks=blocks,
    )
    app.include_router(
        make_admin_router(
            AdminSite(title="Ops"),
            db=db,
            auth_backend=UserModelAuthBackend(UserModel),
            secret_key=secret_key,
            trusted_ip_header="x-real-ip",
            blocks=blocks,
            blocks_audit_model=AuditLogModel,
        )
    )
    return app
```

Without `blocks=`, neither route nor sidebar link is mounted (`GET /admin/blocks` returns `404`). With `blocks=`, two routes are added and gated by `AdminSurfaceEnum.BLOCKS`:

| Route | What it does |
| --- | --- |
| `GET /admin/blocks` | lists every registered source, listing errors and blocked keys |
| `POST /admin/blocks/release` | unblocks one key with CSRF + single-use nonce and redirects `303` |

## Automatic registrations

Each factory accepts `blocks: BlockRegistry | None = None` and registers its **resolved** active throttles, always scoped by prefix so shared Redis namespaces never mix:

| Where | Registered sources | Prefix | Kind (`BlockKeyKindEnum`) |
| --- | --- | --- | --- |
| `make_admin_router` | `admin-login`, `admin-login-ip`, `admin-mfa` | `login:`, `admin-login-ip:`, `admin-mfa:` | `IDENTIFIER`, `IP`, `ACCOUNT` |
| `make_auth_router` | `auth-login`, `auth-login-ip`, `auth-mfa`, `auth-signup` | `login:`, `login-ip:`, `mfa:`, `signup:` | `IDENTIFIER`, `IP`, `ACCOUNT`, `IP` |
| `make_auth_pages_router` | `auth-pages-login`, `auth-pages-login-ip`, `auth-pages-mfa`, `auth-pages-signup`, `auth-pages-activation` | `login:`, `login-ip:`, `mfa:`, `signup-page:`, `activation-page:` | `IDENTIFIER`, `IP`, `ACCOUNT`, `IP`, `IP` |
| `RateLimitMiddleware` | `<name>` | `<name>:` | `IP` (or `CUSTOM` with `key_func=`) |
| `HoneypotBanMiddleware` | `honeypot` (`blocks_name=`) | — (ban list) | `IP` |

Registering the same `name` again replaces the previous entry, so rebuilding a middleware stack never duplicates sources.

Built-in SDK sources receive default labels matching the `AdminSite` locale (for example, `auth-login` → `"App login (by account)"` in `en`, `"Login do app (por conta)"` in `pt-BR`). To override any source label, use `BlockRegistry(labels={...})`, `blocks.set_label(name, label)`, `RateLimitMiddleware(blocks_label=...)`, or `HoneypotBanMiddleware(blocks_label=...)`.

### IPs banned by the honeypot

Pass `blocks=blocks` to `HoneypotBanMiddleware` to list and unblock banned IPs on the same screen. The store implements the optional `BanListingStore` protocol (`banned(max_keys=)` and `unban(ip)`) — both `MemoryBanStore` and `RedisBanStore` implement it; custom stores without those methods keep working in the middleware and report an error on the listing screen.

The table displays the IP, the reason (the probed path, credential-redacted and HTML-escaped), and the remaining time; the **Attempts / limit** column shows `—`. Newest bans appear first when the 500-key cap truncates the list.

!!! warning "A banned operator cannot open the admin"
    If the admin panel sits behind the same `HoneypotBanMiddleware`, a banned IP receives `403` on `/admin/blocks` as well. Remove the key directly in Redis (or sign in from another IP) to lift it.

## Readable accounts and auditing

Per-account login keys store only the SHA-256 of the identifier (`login:<hash>`). When at least one `IDENTIFIER` key is blocked, the page calls `auth_backend.resolve_login_keys(session, keys)`. `UserModelAuthBackend` selects only the `email` column in batches of 500 and stops as soon as every key is matched. A key with no account makes it read every address, each time the page opens, and renders as `"identifier with no account (<hash prefix>)"`.

With `blocks_audit_model=`, the panel commits an `EVENT` row (`ADMIN_BLOCK_RELEASED_EVENT`) **before** calling `blocks.release(source, key)`, recording the operator, the source and the raw key — never the resolved e-mail. If the audit commit fails, the release does not run.

That row records the request, not the outcome. If the backend fails or the key is still blocked, a second `ADMIN_BLOCK_RELEASE_FAILED_EVENT` row follows, with the reason in `context["reason"]`. To know what was actually released, read both events.

Each release attempt also goes to the logger, with the operator id, the source, the raw key and the outcome: `logger.info`, or `logger.exception` when the backend raises.

!!! note "Up to 500 keys per source"
    The page lists at most 500 blocked keys from each source, and releases only the ones it lists. For any other key, call `reset(key)` on the `AttemptThrottle` or the store itself.

## Single-process warning

!!! warning "In-memory stores with multiple workers"
    With `InMemoryThrottleBackend` or `MemoryRateLimitStore`, every worker keeps its own counters. The page displays a warning whenever any source is process-local: with more than one worker, the list and each unblock apply only to the process that handled the request. Over Redis (`RedisRateLimitStore` or Redis-backed `AttemptThrottle`), both apply across all workers.

!!! note "Errors do not become empty lists"
    When a source fails or its backend cannot enumerate keys (`scan_iter` / `BlockListingStore`), the error banner appears for that source even with `fail_open=True`. The other sources still render normally.

## Recap

- `BlockRegistry` collects throttles and rate-limit stores without importing FastAPI.
- `make_admin_router(blocks=...)` mounts `GET /admin/blocks` and `POST /admin/blocks/release`, with access decided by `surface_policy` (`AdminSurfaceEnum.BLOCKS`); with only `access_policy` configured, the page is refused.
- `blocks_audit_model=` commits the request before releasing, and a second row if it fails, always storing the raw key and never the resolved e-mail.
- `RateLimitMiddleware(blocks=...)` requires `name=` and refuses `policy=`.

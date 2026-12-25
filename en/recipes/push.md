# Push (web + mobile in one flow)

A product with a site **and** an app ends up with two notification APIs:
one for the browser, one for the phone, and a caller that has to know
which kind of device it is talking to before sending anything. The
`tempest_fastapi_sdk.push` module exists to erase that difference.

You say "notify this user". The SDK reads their devices, routes each one
through the right transport, and **deletes exactly the ones the provider
disowned** — 404/410 on Web Push, `UNREGISTERED` on FCM. One rule, two
vocabularies.

!!! info "Installation"
    - Web: the `[webpush]` extra — `uv add "tempest-fastapi-sdk[webpush]"`.
    - Mobile: the `[firebase]` extra —
      `uv add "tempest-fastapi-sdk[firebase]"` (the same extra and the
      same service account as [Firebase auth](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/firebase-auth.md); one
      credential serves both features).
    - Web only, mobile only, or both: you install what you use.
      `import tempest_fastapi_sdk.push` works with neither.

!!! info "I already use `webpush` — does this break it?"
    No. `tempest_fastapi_sdk.webpush` still exports `WebPushDispatcher`,
    `WebPushSubscriptionService`, `make_web_push_router` and the schemas —
    same code, same names. The `push` module is an **addition**, not a
    replacement: reach for it when you want one path for browsers and
    phones. The [Web Push](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/webpush.md) recipe still applies to a
    browser-only service.

## The minimal path

### 1. The device table

```python
# src/db/models/device.py
from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from uuid import UUID

from tempest_fastapi_sdk.db import BaseDeviceTokenModel


class DeviceModel(BaseDeviceTokenModel):
    """One device — browser or phone — that receives notifications."""

    __tablename__ = "device_tokens"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
```

One table for both worlds: a browser row keeps `p256dh` / `auth`; a
mobile row leaves those `NULL` and puts the FCM registration token in
`token`.

??? info "My users have an integer primary key"
    `user_id_column` builds the foreign key either way: `UUID` (the
    default) or `int`. With `int` the column is `BIGINT`, which PostgreSQL
    accepts pointing at an `INTEGER` or a `BIGINT` primary key. The
    `# type: ignore` is there because the base annotates `Mapped[UUID]`.

    ```python
    # src/db/models/device.py
    from sqlalchemy.orm import Mapped

    from tempest_fastapi_sdk.db import BaseDeviceTokenModel, user_id_column


    class DeviceModel(BaseDeviceTokenModel):
        """One device of a user with an integer key."""

        __tablename__ = "device_tokens"

        user_id: Mapped[int] = user_id_column(  # type: ignore[assignment]
            "users", user_id_type=int
        )
    ```

    The service takes the key's type as its second parameter:
    `DeviceService[DeviceModel, int]`. Without it, it stays `UUID`.

### 2. The transports

```python
# src/api/dependencies/push.py
from tempest_fastapi_sdk.auth import FirebaseAuth
from tempest_fastapi_sdk.push import FCMTransport, WebPushTransport
from tempest_fastapi_sdk.webpush import WebPushDispatcher

from src.core.settings import settings

firebase = FirebaseAuth(credentials_path=settings.FIREBASE_CREDENTIALS_PATH)

transports = [
    WebPushTransport(WebPushDispatcher(**settings.webpush_kwargs())),
    FCMTransport(auth=firebase),
]
```

`FCMTransport(auth=...)` reuses the Firebase app that ID token
verification already initialized — one service account loaded, two
features.

### 3. The service and the route

```python
# src/api/dependencies/services.py
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.push import DeviceService

from src.api.dependencies.push import transports
from src.db.models import DeviceModel


def device_service(session: AsyncSession) -> DeviceService[Any]:
    """Build the request-scoped device service."""
    repository: BaseRepository[Any] = BaseRepository(session, model=DeviceModel)
    return DeviceService(repository, transports)
```

```python
# src/api/routers/push.py
from tempest_fastapi_sdk.push import make_push_router

from src.api.dependencies.auth import current_user_id
from src.api.dependencies.services import device_service
from src.core.settings import settings
from src.db.session import get_session

router = make_push_router(
    service_factory=device_service,
    session_factory=get_session,
    current_user_id=current_user_id,
    vapid_public_key=settings.VAPID_PUBLIC_KEY,
)
```

That gives you `POST /api/push/register`, `POST /api/push/unregister` and
`GET /api/push/vapid-public-key`.

!!! info "`/unregister` only removes the caller's own device"
    A device token is a credential, but it leaks — a third-party log, a
    shared phone. So the router passes the authenticated user to
    `DeviceService.unregister(token, user_id=...)`: another account's token
    stays registered, and the answer is the same `200` as for an unknown
    token, without revealing who owns it. If you override `unregister` with
    the old signature (no `user_id`), the router checks ownership through
    `list_for_user` before calling your override.

!!! info "An internal web endpoint is refused at `/register`"
    A `web` registration goes through the `WebPushTransport` dispatcher
    before it is stored (`WebPushDispatcher.check_endpoint`): an endpoint
    that is not `https`, or that is or resolves to loopback, a private
    network or link-local, answers `422 PUSH_ENDPOINT_NOT_PUBLIC`. It is the
    same rule as delivery, with the same `allow_private_networks` — details
    in [Web Push](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/webpush.md#where-a-dispatch-goes).

### 4. Notify

```python
import asyncio
from typing import Any
from uuid import UUID

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.push import DeviceService, PushPayloadSchema

from src.api.dependencies.push import transports
from src.db.models import DeviceModel
from src.db.session import get_session


async def main() -> None:
    """Run this example."""
    async for session in get_session():
        repository: BaseRepository[Any] = BaseRepository(session, model=DeviceModel)
        service: DeviceService[Any] = DeviceService(repository, transports)
        result = await service.notify_user(
            UUID("2f1b0f1e-0f4a-4e35-9a5f-2c8a2f9a1234"),
            PushPayloadSchema(
                title="Order confirmed",
                body="Order #1042 is out for delivery.",
                tag="order:1042",
                data={"url": "/orders/1042"},
            ),
        )
        print(result.as_dict())


asyncio.run(main())
```

A typical result with three devices, one of them dead:

```json
{"delivered": 2, "pruned": ["ios/9f2c1a0b3d4e"], "failed": [], "skipped": []}
```

## How it works, piece by piece

### The contract: one method

```python
from typing import Protocol

from tempest_fastapi_sdk.push import PushDevice, PushPayloadSchema


class PushDispatcher(Protocol):
    """Deliver one notification to one device."""

    platforms: frozenset[str]

    async def send(self, device: PushDevice, payload: PushPayloadSchema) -> str | None:
        """Deliver the payload and return the message id, when there is one."""
        ...
```

It is a `Protocol`, in the same shape `UploadStorage` uses for storage:
the service depends on the contract, never on a concrete backend. A test
passes a fake transport without inheriting anything; a new provider
(direct APNs, Huawei Push) plugs in without touching the service.

The `str` is the id the provider gave the accepted message; a provider
that issues none returns `None`. A transport annotated `-> None` is still
valid.

Everything interesting — fan-out, pruning, partial failure — is the
**service**'s job, not the transport's. That is what keeps the two halves
from drifting apart.

### The payload that survives both

`PushPayloadSchema` is the intersection that carries on both providers:

| Field | On the browser | On FCM |
| --- | --- | --- |
| `title` / `body` | `Notification` | `messaging.Notification` |
| `image` | notification `icon` | `notification.image` |
| `tag` | `tag` (coalescing) | `android.collapse_key` + `apns-collapse-id` |
| `data` | `notificationclick` payload | `data` |

!!! warning "`data` is `dict[str, str]`, and that is not fussiness"
    FCM **rejects** non-string values. The schema narrows the type here so
    the error appears at the edge, with a field name, instead of becoming
    a provider rejection halfway through a fan-out.

### Pruning: one rule, two codes

This is the point of the module. When the provider says the device is
gone, the row leaves the database — but each provider says it its own
way:

| Provider | Signal | Becomes |
| --- | --- | --- |
| Web Push | HTTP 404 / 410 | `PushDeviceGoneError` → row deleted |
| Web Push | `p256dh` off the P-256 curve or `auth` that is not base64url; IPv6-literal endpoint or one with `user:password@` (`py_vapid` does not sign its `aud`) | `PushDeviceGoneError` → row deleted (#1041) |
| FCM | `UnregisteredError` | `PushDeviceGoneError` → row deleted |
| FCM | `SenderIdMismatchError` (token from another project) | `PushDeviceGoneError` → row deleted |
| FCM | `InvalidArgumentError` with the sentence "The registration token is not a valid FCM registration token" | `PushDeviceGoneError` → row deleted (#1192) |
| FCM | credential refused by Google (`RefreshError` for `invalid_grant`, a revoked key, a skewed clock) | `PushError` → row **kept**: the service is at fault, not the device (#1042) |
| Either | any other failure | `PushError` → row **kept**, retried next time |

!!! danger "FCM's `InvalidArgumentError` prunes only when the sentence blames the token"
    FCM raises `InvalidArgumentError` both for a bad token and for a
    **malformed payload**, and the exception type does not separate the
    two. Treating the type as "dead device" would delete the user's entire
    fleet the first time a notification body is wrong. `firebase-admin`
    keeps the sentence of the answer, and only the one saying the
    registration token is not valid prunes; any other keeps the row, at the
    cost of one failed attempt per fan-out until the client re-registers.

    The structured detail (`fieldViolations` on `message.token`) is **not**
    used: FCM has been reported answering it for a
    [valid token with a payload problem](https://github.com/firebase/firebase-admin-node/issues/1224).

### One device failing never aborts the others

Deliveries run concurrently and independently. The result says what
happened to each one. This also holds for a transport that raises something
other than `PushError` (one of your own, or `FCMTransport` before #1042,
which let `RefreshError` escape and took the web devices down with it):
`DeviceService` logs the exception with its traceback and marks only that
device as failed, without deleting the row.

```python
import asyncio
from typing import Any
from uuid import UUID

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.push import DeviceService, PushFanoutResult, PushPayloadSchema

from src.api.dependencies.push import transports
from src.db.models import DeviceModel
from src.db.session import get_session


async def main() -> None:
    """Run this example."""
    async for session in get_session():
        repository: BaseRepository[Any] = BaseRepository(session, model=DeviceModel)
        service: DeviceService[Any] = DeviceService(repository, transports)
        result: PushFanoutResult = await service.notify_user(
            UUID("2f1b0f1e-0f4a-4e35-9a5f-2c8a2f9a1234"),
            PushPayloadSchema(title="Hi"),
        )
        print(result.delivered)   # how many accepted
        print(result.pruned)      # deleted (masked)
        print(result.failed)      # failed, still in the table
        print(result.skipped)     # no transport configured


asyncio.run(main())
```

#### Why did this device not receive it?

Each item of `result.results` is a `PushResult` with what the provider
answered:

| Outcome | `delivered` | `pruned` | `error_code` | `status_code` |
| --- | --- | --- | --- | --- |
| Accepted | `True` | `False` | `None` | `None` |
| Dead token (FCM) | `False` | `True` | `UNREGISTERED` | `404` |
| Malformed token (FCM) | `False` | `True` | `INVALID_ARGUMENT` | `400` |
| Invalid payload (FCM) | `False` | `False` | `INVALID_ARGUMENT` | `400` |
| Dead subscription (Web Push) | `False` | `True` | `None` | `404` / `410` |
| Any other refusal (Web Push) | `False` | `False` | `None` | the HTTP status |
| Google credential refused, or VAPID claims that cannot be signed | `False` | `False` | `CREDENTIAL_REFUSED` | `None` |
| No answer: DNS, connection, timeout | `False` | `False` | `NETWORK_ERROR` | `None` |

On acceptance, `message_id` carries the id FCM issued
(`projects/<project>/messages/<id>`); Web Push issues none, so there it
stays `None`. When no provider answered, `error_code` is a
`PushErrorCodeEnum` value; otherwise it is the provider's own word.

!!! tip "A device token never reaches a log line"
    A registration token is a credential: whoever holds it can notify that
    device. Everything the result exposes — and everything the SDK logs —
    goes through `mask_push_token`, which keeps a 12-character SHA-256
    prefix. Same treatment `_mask_endpoint` already gave the Web Push
    endpoint.

### `skipped` is not `pruned`

A service that wired **only** Web Push and has iOS rows in the database
does not delete them: the device is alive, the wiring is missing. They
come back under `skipped`, and start being delivered the day an
`FCMTransport` is added.

### Keeping what happened

`PushFanoutResult` is gone when the call returns. To answer "why did it not
arrive?" next week, build the service with `delivery_log=` and each device
becomes a line in a table, masked, with the reason. The recipe is in
[Notification center](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/notifications.md#push-alone-without-the-center).

### Narrowing the fan-out

```python
import asyncio
from typing import Any
from uuid import UUID

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.push import DeviceService, PushPayloadSchema, PushPlatformEnum

from src.api.dependencies.push import transports
from src.db.models import DeviceModel
from src.db.session import get_session


async def main() -> None:
    """Run this example."""
    async for session in get_session():
        repository: BaseRepository[Any] = BaseRepository(session, model=DeviceModel)
        service: DeviceService[Any] = DeviceService(repository, transports)
        await service.notify_user(
            UUID("2f1b0f1e-0f4a-4e35-9a5f-2c8a2f9a1234"),
            PushPayloadSchema(title="Browsers only"),
            platforms=[PushPlatformEnum.WEB],
            exclude_tokens=["https://push.example/the-device-that-caused-it"],
        )


asyncio.run(main())
```

`exclude_tokens` is the multi-device sync case: whoever made the change
must not notify themselves. An excluded device is never contacted **and
never pruned**.

### Registration is idempotent by token

Registering the same token twice, from the same account, updates the row
and refreshes `last_seen_at` instead of duplicating.

A token already registered by **another account** does not change owner:
the row stays untouched and the answer is the same as for a new
registration (`201`, `{"status": "registered"}`), so the route is no oracle
for "this token belongs to someone". Before v0.330.0, whoever knew the token
took the device from the other account. On a shared handset the app calls
`POST /unregister` on sign-out, before the next account registers; without
it, the device stays with the previous account.

When moving a device between accounts is a real case, turn it on
explicitly: `DeviceService.register(..., transfer_ownership=True)`, or
`make_push_router(..., transfer_ownership=True)`.

### Configuration

```python
from tempest_fastapi_sdk.settings import BaseAppSettings
from tempest_fastapi_sdk.settings import PushSettings


class Settings(PushSettings, BaseAppSettings):
    """Settings for a service notifying browsers and phones."""


settings = Settings()
print(settings.web_enabled, settings.mobile_enabled, settings.enabled)
```

`PushSettings` joins `WebPushSettings` and `FirebaseSettings` and adds the
question neither half answers: `enabled`, "can this service notify
anyone?". The halves stay readable through `web_enabled` /
`mobile_enabled`. Composing the two mixins by hand, each channel answers
through its own name: `webpush_enabled` and `firebase_enabled`. Up to
0.352.0 both were called `enabled`, and the MRO silently picked the Web
Push one (#742).

## Testing

The contract is a `Protocol`, so a fake transport is a class with one
method:

```python
from tempest_fastapi_sdk.push import PushDevice, PushDeviceGoneError, PushPayloadSchema


class FakeTransport:
    """Accepts everything except the tokens you ask it to disown."""

    platforms: frozenset[str] = frozenset({"web", "ios", "android"})

    def __init__(self, gone: set[str]) -> None:
        """Store the tokens to disown."""
        self.gone: set[str] = gone
        self.sent: list[str] = []

    async def send(self, device: PushDevice, payload: PushPayloadSchema) -> None:
        """Record the delivery or disown the device."""
        if device.token in self.gone:
            raise PushDeviceGoneError("gone", masked_token=device.masked_token)
        self.sent.append(device.token)
```

The SDK's own suite goes further on the real transports: the FCM test
builds the message with the genuine `firebase_admin` classes and asserts
the serialized JSON carries `token`. That pins a measured detail — on
7.5.0 `Message.token` is **deprecated** in favour of `fid`, but the two
are **different wire fields** (`{"token": ...}` vs `{"fid": ...}`), and an
FCM registration token belongs in `token`. Following the deprecation
literally would send the wrong field.

## Mobile push switched off (`FIREBASE_ENABLED=false`)

Push does not raise: with `FIREBASE_ENABLED=false`, `settings.firebase_enabled`
(and `PushSettings.mobile_enabled`) answers `False`, so wiring that
already reads that flag builds no `FCMTransport` and `DeviceService` skips
mobile devices (they show up in `PushFanoutResult.skipped`). If the
transport is built anyway on a `FirebaseAuth(**settings.firebase_kwargs())`,
it claims no platform, logs one warning when built, and the outcome is
the same: mobile push is discarded. Only a direct call to
`FCMTransport.send` raises `IntegrationDisabledException`. See
[Switching integrations on and off](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/system-checks.md#switching-integrations-on-and-off-phased-deploys).

## Recap

- One `PushDispatcher` (`Protocol`), two transports: `WebPushTransport`
  and `FCMTransport`.
- One table (`BaseDeviceTokenModel`) and one service (`DeviceService`)
  for browsers and phones.
- Unified pruning: 404/410 and `UNREGISTERED` / `SenderIdMismatch` delete
  the row; any other failure keeps it and retries. FCM's
  `InvalidArgument` prunes only when the answer blames the token, so a bad
  payload cannot wipe the fleet.
- One device failing never aborts the others; `PushFanoutResult` reports
  who delivered, who was pruned, who failed and who had no transport,
  with `message_id`, `error_code` and `status_code` per device.
- Tokens never appear in logs or responses — only the masked hash.
- `tempest_fastapi_sdk.webpush` is unchanged; `push` is an addition.

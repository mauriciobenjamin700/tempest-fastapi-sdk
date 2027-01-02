# Notification center

The order shipped and the customer has to know. Saying it once should be
enough, but a notice has several destinations: the app's inbox, the tab that is
open right now, the phone, the e-mail. And when somebody says it never arrived,
you have to find out why.

The `tempest_fastapi_sdk.notifications` module takes care of both ends:

- you call `notifier.notify(user_id, ...)` and it stores and delivers on every
  channel;
- each attempt becomes a line in the **delivery log**, including the one that
  never left.

!!! info "No extra"
    The module uses only the SDK core. Each channel needs the extra of what it
    wraps: push needs `[webpush]` or `[firebase]`, e-mail needs `[email]`.

## The whole example

Copy it into `main.py`. It uses SQLite, creates the tables by itself and takes
the user from a header, so you can see it working before you plug in your
authentication.

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import FastAPI, Header
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.notifications import (
    NotificationDeliveryLog,
    NotificationInbox,
    NotificationProcessor,
    SSENotificationChannel,
    UserNotifier,
    make_notification_delivery_model,
    make_notification_model,
    make_notifications_router,
)
from tempest_fastapi_sdk.sse import SSEBroker


class UserModel(BaseUserModel):
    __tablename__ = "users"


NotificationModel = make_notification_model()
NotificationDeliveryModel = make_notification_delivery_model(
    notification_table="notifications"
)

db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
broker: SSEBroker = SSEBroker()

notifier: UserNotifier = UserNotifier(
    NotificationProcessor(
        db=db,
        model=NotificationModel,
        channels=[SSENotificationChannel(broker)],
        delivery_log=NotificationDeliveryLog(db, NotificationDeliveryModel),
    )
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await db.connect()
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    yield
    await notifier.drain()
    await db.disconnect()


async def get_session() -> AsyncIterator[AsyncSession]:
    async with db.get_session_context() as session:
        yield session


async def current_user_id(x_user_id: UUID = Header()) -> UUID:
    return x_user_id


app = FastAPI(lifespan=lifespan)
app.include_router(
    make_notifications_router(
        inbox_factory=lambda session: NotificationInbox(
            BaseRepository(session, model=NotificationModel)
        ),
        session_factory=get_session,
        current_user_id=current_user_id,
    )
)


@app.post("/demo/users")
async def create_user(email: str) -> dict[str, UUID]:
    async with db.get_session_context() as session:
        user = UserModel(email=email, hashed_password="demo")
        session.add(user)
        await session.flush()
        user_id: UUID = user.id
    return {"id": user_id}


@app.post("/demo/orders/{number}/ship")
async def ship(number: int, user_id: UUID) -> dict[str, UUID | None]:
    sent = await notifier.notify(
        user_id,
        "Order shipped",
        f"Order {number} is on its way.",
        kind="order",
        url=f"/orders/{number}",
    )
    return {"notification": sent}
```

Run it and try:

```bash
uv run uvicorn main:app

curl -X POST "localhost:8000/demo/users?email=ana@example.com"
# {"id":"2f1b..."}

curl -X POST "localhost:8000/demo/orders/1024/ship?user_id=2f1b..."
curl localhost:8000/api/notifications -H "X-User-Id: 2f1b..."
```

```json
{
  "items": [
    {
      "id": "ca41058e-463b-41da-aaee-cd3b0368e834",
      "kind": "order",
      "title": "Order shipped",
      "message": "Order 1024 is on its way.",
      "url": "/orders/1024",
      "data": {},
      "read_at": null,
      "created_at": "2026-12-24T14:29:56.870785Z"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "pages": 1,
  "unread": 1
}
```

Three pieces did that:

- **`UserNotifier`** is what your code calls. It does not wait for the delivery,
  which runs in the background of the same process.
- **`NotificationProcessor`** writes to the inbox, **commits** and only then
  delivers on each channel. A channel that breaks neither stops the others nor
  loses the notification.
- **`make_notifications_router`** gives users their inbox: the page, the unread
  number, marking one as read and marking them all.

!!! warning "Call it after the commit"
    Delivery reads the database on another connection. If you notify before
    committing the order and the transaction fails, the customer hears about an
    order that does not exist.

!!! note "`notify` does not raise"
    A notification is the consequence of something that already happened, and the
    order cannot fail because of it. The error goes to the log and `notify`
    returns `None`. For a person sending by hand, use `strict=True`: then the
    error goes back to them.

## More channels

The tab, the phone and the e-mail use what the service already has. Each channel
takes the ready-made piece:

```python
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.notifications import (
    EmailNotificationChannel,
    NotificationChannel,
    PushNotificationChannel,
    SSENotificationChannel,
)
from tempest_fastapi_sdk.push import DeviceService
from tempest_fastapi_sdk.sse import SSEBroker
from tempest_fastapi_sdk.utils import EmailUtils

from src.api.dependencies.resources import db
from src.api.dependencies.services import build_device_service
from src.db.models import UserModel


async def address_of(user_id: UUID | int) -> str | None:
    """Return the user's address, or None to skip the e-mail."""
    async with db.get_session_context() as session:
        user = await session.get(UserModel, user_id)
        return user.email if user is not None else None


def build_channels(broker: SSEBroker, mailer: EmailUtils) -> list[NotificationChannel]:
    """List every channel this service delivers on."""

    def devices(session: AsyncSession) -> DeviceService[Any, Any]:
        return build_device_service(session)

    return [
        SSENotificationChannel(broker),
        PushNotificationChannel(db, devices),
        EmailNotificationChannel(
            mailer, address_of, base_url="https://app.example.com"
        ),
    ]
```

| Channel | What arrives | Detail |
| --- | --- | --- |
| `SSENotificationChannel` | a `notification` event on the user's stream | publishes on the channel [`make_sse_router`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/sse.md) uses by default: the user's id |
| `PushNotificationChannel` | a push on each registered device | `data.url` is never empty: without a `url`, a click opens `/` |
| `EmailNotificationChannel` | a plain-text e-mail | a relative `url` only becomes a link with `base_url`. `UserEmailNotificationChannel` is the version that [mails only confirmed addresses](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-flow/verified-email.md) |

To use only some of them, pass `channels=["push"]`. Asking for a channel the
service does not have is not an error: it is recorded as skipped.

### Your own channel

A channel is a name, a choice and a method:

```python
from collections.abc import Sequence

from tempest_fastapi_sdk.notifications import (
    DeliveryOutcomeEnum,
    DeliveryResult,
    NotificationMessage,
)
from tempest_fastapi_sdk.utils import HTTPClient


class SmsChannel:
    """Send the notification as a text message."""

    name: str = "sms"
    delivers_signals: bool = False

    def __init__(self, client: HTTPClient) -> None:
        self._client: HTTPClient = client

    async def deliver(
        self, notification: NotificationMessage, /
    ) -> Sequence[DeliveryResult]:
        """Send one message."""
        await self._client.post(
            "/messages",
            json={"to": str(notification.user_id), "text": notification.message},
        )
        return [DeliveryResult(outcome=DeliveryOutcomeEnum.DELIVERED)]
```

You can let the exception go up: the center records the failure and moves on to
the other channels. The `name` takes at most 32 characters, the size of the log's
column.

## In the reader's language

The sender does not know the recipient's language, and a worker has no
`Accept-Language`. So instead of a ready-made text, send an **event**. The text
lives in a catalog, under the keys `<event>.title` and `<event>.body`:

```python
from uuid import UUID

from tempest_fastapi_sdk.notifications import (
    NotificationProcessor,
    NotificationTexts,
    UserNotifier,
)

from src.api.dependencies.resources import db
from src.db.models import NotificationModel, UserModel

texts: NotificationTexts = NotificationTexts(
    {
        "pt-BR": {
            "order.shipped.title": "Pedido enviado",
            "order.shipped.body": "O pedido {number} saiu para entrega.",
        },
        "en-US": {
            "order.shipped.title": "Order shipped",
            "order.shipped.body": "Order {number} is on its way.",
        },
    },
    default_locale="pt-BR",
)


async def locale_of(user_id: UUID | int) -> str | None:
    """Return the language the user chose, or None for the default."""
    async with db.get_session_context() as session:
        user = await session.get(UserModel, user_id)
        return user.locale if user is not None else None


notifier: UserNotifier = UserNotifier(
    NotificationProcessor(
        db=db, model=NotificationModel, texts=texts, locale_of=locale_of
    )
)


async def order_shipped(user_id: UUID, number: int) -> None:
    """Tell the customer, each in their own language."""
    await notifier.notify(user_id, event="order.shipped", params={"number": number})
```

Forgot `number`? The notification does not go out and the log says which
parameter is missing. The raw `{number}` never reaches the user. The check covers
**every** language before sending, so a text broken only in English shows up in
your test in Portuguese. An event with text in some language and none in the
`default_locale` is refused too: it is almost always a forgotten `default_locale`.

!!! tip "An event without text is a signal"
    `notify(user_id, event="cart.changed")`, with no text in the catalog, is not
    something to read: it tells the open screen to refresh. Only channels with
    `delivers_signals = True` get it (SSE), and it does not enter the inbox.

## Those who do not want it

A user turns promotions off on the phone and still hears about the order. The key
is the `kind`, and your service answers:

```python
from uuid import UUID

from tempest_fastapi_sdk.notifications import NotificationProcessor

from src.api.dependencies.resources import db
from src.db.models import NotificationModel, NotificationOptOutModel


class Preferences:
    """Answer from the project's own opt-out table."""

    async def allows(self, user_id: UUID | int, kind: str, channel: str, /) -> bool:
        """Return False when the user turned this kind off on this channel."""
        async with db.get_session_context() as session:
            row = await session.get(NotificationOptOutModel, (user_id, kind, channel))
            return row is None


processor: NotificationProcessor = NotificationProcessor(
    db=db, model=NotificationModel, preferences=Preferences()
)
```

The inbox still receives everything; the opt-out applies to the channels. If the
lookup fails, the channel does **not** send and the failure is recorded: sending
to someone who may have refused is the worse mistake.

## Why did it not arrive?

That is the support question, and the delivery log answers it. Each line has the
channel, the outcome, the reason and what triggered it:

| `outcome` | Means | Where to look |
| --- | --- | --- |
| `delivered` | the channel accepted it | `message_id`, when the provider gives one |
| `failed` | the provider refused or the channel broke | `error_code`, `status_code` |
| `pruned` | the provider disowned the device, which was deleted | `status_code` |
| `skipped` | nothing was sent | `error_code`: `NO_DEVICE`, `OPTED_OUT`, `NO_ADDRESS`, `EMAIL_UNVERIFIED`, `NO_TRANSPORT`, `CHANNEL_NOT_CONFIGURED`, `INTEGRATION_DISABLED` |

```python
from datetime import timedelta
from uuid import UUID

from tempest_fastapi_sdk.db import purge_older_than
from tempest_fastapi_sdk.notifications import (
    DeliverySkipReasonEnum,
    NotificationDeliveryLog,
)
from tempest_fastapi_sdk.utils.datetime import utcnow

from src.api.dependencies.resources import db
from src.db.models import NotificationDeliveryModel

log: NotificationDeliveryLog = NotificationDeliveryLog(db, NotificationDeliveryModel)


async def support_screen(user_id: UUID) -> None:
    """Show one user's history and the week's most common reasons."""
    history = await log.page(user_id, page=1, page_size=20)
    for line in history["items"]:
        print(line.created_at, line.channel, line.outcome, line.error_code)

    for reason in await log.failure_reasons(since=utcnow() - timedelta(days=7)):
        print(reason.channel, reason.error_code, reason.count)


async def campaign_skips(opted_out: list[UUID]) -> None:
    """Record who a campaign left out, in one insert."""
    await log.record_skipped(
        opted_out,
        channel="push",
        reason=DeliverySkipReasonEnum.OPTED_OUT,
        kind="campaign",
        source={"campaign": 7},
    )


async def purge() -> int:
    """Drop what is older than 90 days, in batches."""
    return await purge_older_than(db, NotificationDeliveryModel, "created_at", days=90)
```

!!! note "The log never gets in the way"
    It writes on a connection of its own and does not raise. If the write fails,
    the push still goes out and the error goes to the application log, without the
    notification's text. The device token is never stored: `target` only has the
    masked device.

### Push alone, without the center

A service that already sends through [`DeviceService`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/push.md) gets the log
without adopting the rest. Pass `delivery_log=` and say where each send came
from:

```python
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.notifications import NotificationDeliveryLog
from tempest_fastapi_sdk.push import DeviceService, PushPayloadSchema

from src.api.dependencies.resources import db, push_transports
from src.db.models import DeviceTokenModel, NotificationDeliveryModel


def build_device_service(session: AsyncSession) -> DeviceService[DeviceTokenModel]:
    """Build the device service with a delivery log."""
    return DeviceService(
        BaseRepository(session, model=DeviceTokenModel),
        push_transports,
        delivery_log=NotificationDeliveryLog(db, NotificationDeliveryModel),
    )


async def remind(session: AsyncSession, user_id: UUID) -> None:
    """Send one push and record each device."""
    await build_device_service(session).notify_user(
        user_id,
        PushPayloadSchema(title="Your bill is due tomorrow", data={"url": "/bills"}),
        kind="billing",
        source={"job": "bill-reminder"},
    )
```

Without `delivery_log`, `DeviceService` behaves as before. The log opens a second
connection while the request's session still holds its own: count on that when
you size the pool.

!!! warning "Send after the commit"
    The record points to the user. If your transaction still holds that row
    (`for_update=True`, or a changed e-mail), the write waits for it, and it waits
    for the write. The log lets its caller go after 5 seconds (`write_timeout=`) and
    writes as soon as the row is released, but the request already lost that time.

On shutdown, call `await log.drain()` before disconnecting the database, for the
writes still waiting. `notifier.drain()` already does it for the center.

### Did it really arrive?

`delivered` says the channel took it, not that the client got it. To know, turn on
the **receipt**: the notification carries a signed URL in `data.ack_url`, and the
app or the service worker calls it on arrival.

```python
from tempest_fastapi_sdk.notifications import (
    NotificationAckSigner,
    make_notification_delivery_model,
)

from src.core.settings import settings

NotificationDeliveryModel = make_notification_delivery_model(
    notification_table="notifications", track_receipts=True
)
signer: NotificationAckSigner = NotificationAckSigner(
    settings.JWT_SECRET.get_secret_value()
)
```

Pass `ack_signer=signer` to the SSE and push channels and `ack_signer=signer, delivery_log=get_delivery_log` to
`make_notifications_router` (instance or provider — in tests, use `app.dependency_overrides[get_delivery_log]`).
On the client, one `ack.js` for both sides:

```javascript
async function acknowledge(url) {
  for (const delay of [0, 1000, 5000]) {
    await new Promise((resolve) => setTimeout(resolve, delay));
    const answer = await fetch(url, { method: "POST" }).catch(() => null);
    if (answer?.ok || answer?.status === 403) return;
  }
}
```

=== "Page"

    ```javascript
    events.addEventListener("notification", (event) => {
      const { data } = JSON.parse(event.data);
      if (data.ack_url) acknowledge(data.ack_url);
    });
    ```

=== "Service worker"

    ```javascript
    importScripts("/ack.js");
    self.addEventListener("push", (event) => {
      const { data } = event.data.json();
      if (data?.ack_url) event.waitUntil(acknowledge(data.ack_url));
    });
    ```

The first call stores `received_at`, which `log.page` shows; the next ones also answer
`204` and do not move the time. A URL that was altered, expired (7 days, `ttl=`) or issued for another
channel answers `403`. The route takes no login: a service worker has no token.

- **`404` may mean too early.** The record is written after the channel finishes, and
  the client can be faster. That is why `acknowledge` tries again.
- **Every device gets the same URL.** `received_at` says at least one of them got it,
  and shows on every `delivered` row of the channel.
- **API on another origin:** pass `url_prefix="https://api.example.com/api/notifications"`.
- **`CSRFMiddleware`** refuses the call. `exclude_paths` matches by prefix: letting
  `/api/notifications/` through lets `read` through too.
- **Logs:** the SDK's hides `sig`; [uvicorn's does not](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/websocket.md#uvicorns-log).

## Delivering in a worker

Delivering in the same process has a limit: if it dies half-way, what was in
flight is lost (`drain()` on shutdown covers a normal deploy). When the service
already has a broker, change only the dispatch. The `notify` calls stay the same.

First, the queue. It needs a **retry**: without one, a database that is down for a
second costs the notification. The example uses RabbitMQ, in
`src/queue/topology.py`:

```python
from tempest_fastapi_sdk.queue import (
    ConsumerRetryPolicy,
    RetryTopology,
    retry_queues,
)

TOPOLOGY: RetryTopology = retry_queues(
    "notifications",
    ConsumerRetryPolicy(max_attempts=5, delay_ms=30_000),
    retry_exchange="notifications.retry",
    main_exchange="notifications",
    dead_exchange="notifications.dead",
)
```

The API publishes, the worker consumes:

=== "API"

    ```python
    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    from fastapi import FastAPI

    from tempest_fastapi_sdk.notifications import (
        BrokerNotificationDispatcher,
        UserNotifier,
    )

    from src.api.dependencies.resources import broker
    from src.notifications.texts import texts
    from src.queue.topology import TOPOLOGY

    notifier: UserNotifier = UserNotifier(
        dispatcher=BrokerNotificationDispatcher(broker, channel=TOPOLOGY.channel),
        texts=texts,
    )


    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Connect the broker and make sure the queues exist."""
        await broker.connect()
        await broker.declare_retry_topology(TOPOLOGY)
        yield
        await broker.disconnect()
    ```

=== "Worker"

    ```python
    from tempest_fastapi_sdk.notifications import NotificationJobSchema
    from tempest_fastapi_sdk.tasks import DbDeadLetterSink

    from src.api.dependencies.resources import broker, db
    from src.db.models import DeadLetterModel
    from src.notifications.processor import processor
    from src.queue.topology import TOPOLOGY

    broker.dead_letter(DbDeadLetterSink(db, DeadLetterModel), max_attempts=5)


    @broker.on(TOPOLOGY)
    async def deliver(job: NotificationJobSchema) -> None:
        """Store and deliver one notification."""
        await processor.process(job)
    ```

If the inbox write fails, `process` raises, the message waits 30 seconds in the
retry queue and comes back. After five attempts it goes to the
[dead letter](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/queue-tasks/events-reliability.md), from where it can be sent again. It
keeps the whole message, with the text meant for the person. If that is sensitive
data in your service, pass `store_arguments=False` to `DbDeadLetterSink`: only the
error stays, and sending again is no longer possible.

!!! warning "Subscribe to `TOPOLOGY`, not to the queue's name"
    With `@broker.on("notifications")` a message that fails is rejected without
    going back to the queue, and RabbitMQ discards it. The notification is gone.

### The same message twice

No broker promises to deliver only once. The inbox item is not duplicated: the id
is born at the sender. On the channels, it depends on the delivery log:

- **with it**, a worker claims the notification while it delivers. Another one with
  the same message waits, and then only completes the channels that were missing;
- **without it**, the second run sends nothing. A signal, which is not stored, goes
  out again.

The claim expires, so a worker that dies half-way does not block the next attempt.
That is why each channel has a maximum time per notification, 60 seconds by
default (`delivery_timeout=`): what goes past it is cut and recorded as `failed`.

!!! warning "A duplicate is still possible"
    If the worker dies after sending the push and before recording it, the retry
    sends again. No external channel allows avoiding that.

### The open tabs are in the API

An `SSEBroker()` without Redis only reaches the tabs connected to **that process**,
and the one delivering now is the worker, which has none. The channel records
`delivered` and the screen gets nothing. Use `SSEBroker(redis=...)` on both sides,
with the same `channel_prefix`:

```python
from tempest_fastapi_sdk.cache import AsyncRedisManager
from tempest_fastapi_sdk.notifications import SSENotificationChannel
from tempest_fastapi_sdk.sse import SSEBroker

from src.core.settings import settings

cache: AsyncRedisManager = AsyncRedisManager(**settings.redis_kwargs())


async def build_stream_channel() -> SSENotificationChannel:
    """Publish on Redis, which the API's broker listens to."""
    await cache.connect()
    return SSENotificationChannel(
        SSEBroker(redis=cache.client, channel_prefix="orders-api:sse")
    )
```

The API builds the broker the same way and also runs the task that listens to
Redis, as in [Multi-worker: Redis bridge](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/sse.md#multi-worker-redis-bridge-ready-no-extra-code).

### The same catalog on both sides

The API checks the text before sending and the worker writes the text on delivery.
In a gradual deploy, the old worker may not know the event yet. Then `process`
raises and the message goes back to the queue, until it reaches a worker that has
the text. Pass `texts=` to the API's `UserNotifier` too: without it, the API cannot
tell whether the event had text, and the worker takes the event for a signal.

## The migration

There are two tables. `tempest db revision -m "notifications"` generates the
equivalent of this from your models:

```python
from typing import Any

import sqlalchemy as sa
from alembic import op

from tempest_fastapi_sdk.db import UtcDateTime


def _base_columns() -> list[sa.Column[Any]]:
    """Return the columns every BaseModel table has."""
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        *(
            sa.Column(
                name,
                UtcDateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            )
            for name in ("created_at", "updated_at")
        ),
    ]


def upgrade() -> None:
    """Create the inbox and the delivery log."""
    op.create_table(
        "notifications",
        *_base_columns(),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("read_at", UtcDateTime(timezone=True), nullable=True),
        sa.Column("claimed_until", UtcDateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "notification_deliveries",
        *_base_columns(),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("notification_id", sa.Uuid(), nullable=True),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("target", sa.String(length=64), nullable=True),
        sa.Column("message_id", sa.String(length=255), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("source", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["notification_id"], ["notifications.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for table, columns in (
        ("notifications", ["user_id", "created_at"]),
        ("notifications", ["user_id", "read_at"]),
        ("notification_deliveries", ["user_id", "created_at"]),
        ("notification_deliveries", ["created_at"]),
        ("notification_deliveries", ["notification_id"]),
    ):
        op.create_index(f"ix_{table}_{'_'.join(columns)}", table, columns)


def downgrade() -> None:
    """Drop both tables."""
    op.drop_table("notification_deliveries")
    op.drop_table("notifications")
```

With `track_receipts=True`, the delivery table gets one more column. On an existing
one, that is `op.add_column("notification_deliveries", sa.Column("received_at",
UtcDateTime(timezone=True), nullable=True))`.

!!! tip "Integer keys, and a class written by hand"
    If your user's `id` is an integer, pass `user_id_type=int` to both factories: the column comes out as `BigInteger` and the rest of the module takes both.
    In a class of yours, subclass `BaseUUIDNotificationModel` or `BaseIntNotificationModel` (and `BaseUUIDNotificationDeliveryModel` or `BaseIntNotificationDeliveryModel`): with the base that takes both, pyright and Pyrefly report `user_id: Mapped[UUID]`.

## Recap

- `notifier.notify(user_id, title, message)` stores in the inbox and delivers on
  every channel, without waiting and without raising.
- Send an `event` instead of the text, and each person reads it in their own
  language.
- `kind` is the unit of opt-out; the delivery log answers why it did not arrive and,
  with `ack_signer=`, whether it really did.
- It works without a broker; with one, change the dispatch and nothing else.

Full reference at
[`tempest_fastapi_sdk.notifications`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/realtime-messaging/notifications/).

---
description: "Use to receive WhatsApp messages and status updates from the zap-api gateway; covers the ready route with `401`, enum dispatch, the service layer with `ZapInbox` and tests without the gateway."
---

# Receiving WhatsApp messages (zap-api)

The [WhatsApp (zap-api)](zap.md) recipe covers the **outbound** side:
sending and getting a `202` back. This one covers the other side — the
gateway POSTing to your service when a message **arrives** and when one you
sent changes status.

You will build the receiver in four steps, each one a complete program that
runs:

1. **The ready route** — a route that receives the message and answers `401`
   to whatever did not come from the gateway, built by one line.
2. **The enums** — dispatching on event, media and address type without
   comparing against a loose string.
3. **The service layer** — `model` → `repository` → `service` →
   `controller` → `router` over the SDK's `ZapInbox`, which stores each
   message **once**, never regresses a status and records each send once;
   you only write the reply.
4. **The test** — deliveries signed the way the gateway signs, with no
   gateway running.

## Register the webhook on the gateway

Registration is a gateway admin operation, not something your service
does. One URL receives both kinds of event:

```bash
npm run webhook:set -- my-bot https://my-bot.test/webhooks/zap \
  --secret my-secret --events status,inbound
```

`--events` takes `status` (the delivery lifecycle of what **this** consumer
sent), `inbound` (every message that arrives) or both. Without the flag the
default is `status` only.

!!! danger "Without `--secret`, the gateway delivers unsigned"
    The gateway signs only when the webhook has a `secret` — without one it
    POSTs with no `x-zap-signature` header. That is why
    `make_zap_webhook_dependency` **refuses to be built** without a
    non-empty secret: with it, an unsigned delivery is always `401`.

## Step 1 — The ready-made route

The ready route: one `POST`, the signature checked, the body validated into the
right model, dispatch by event, and a `200` answer.

```python title="zap_minimal.py" hl_lines="5 15"
from fastapi import FastAPI

from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZapInboundMessage,
    make_zap_webhook_router,
)

app: FastAPI = FastAPI()


async def on_message(message: ZapInboundMessage) -> None:
    """Print the messages that arrive.

    Args:
        message (ZapInboundMessage): The delivery, signature already checked
            and body already validated.
    """
    print(f"{message.push_name}: {message.text}")


app.include_router(
    make_zap_webhook_router(secret="my-secret", on_inbound=on_message)
)
```

Three pieces:

- **`make_zap_webhook_router(secret=..., on_inbound=...)`** builds the whole
  route and returns an `APIRouter` like any other.
- **`on_message`** receives the delivery already validated: a
  `ZapInboundMessage` for `message.received`, a `ZapStatusCallback` for the
  four status events. The latter goes in `on_status`.
- **The answer** is `200` once the handler returns, with the event name echoed back —
  `{"ok": true, "event": "message.received"}`, a
  [`ZapWebhookAckSchema`](../../../reference/integrations-payments/integrations-messaging-zap-router/#tempest_fastapi_sdk.integrations.messaging.zap.router.ZapWebhookAckSchema).

The parameters the route takes:

| Parameter | Default | What it does |
| --- | --- | --- |
| `secret` | — | The secret registered on the gateway. Required without `verify`, and never empty. |
| `verify` | — | A dependency of your own, for when the secret is not enough: rotation, two secrets, a secret coming from your settings. |
| `on_inbound` | `None` | Called with the `ZapInboundMessage` of `message.received`. |
| `on_status` | `None` | Called with the `ZapStatusCallback` of `message.sent`, `.delivered`, `.read` and `.failed`. |
| `path` | `"/webhooks/zap"` | Where the route lands. |
| `tags` | `["zap"]` | The tags in the OpenAPI document. |
| `include_in_schema` | `True` | `False` hides the route from OpenAPI without unmounting it. |

!!! danger "Without `secret` and without `verify`, the route is not built"
    The gateway signs only when the webhook was registered with `--secret` —
    without one it POSTs with no `x-zap-signature` header. The factory
    **raises `ValueError`** in that case, instead of building a route that
    would accept any `POST`. And an unsigned delivery is `401`, always.

!!! warning "A handler that raises becomes a `500`, and the gateway redelivers"
    The ready route does **not** swallow your handler's exception: it
    propagates, the answer becomes `500`, and the gateway re-POSTs the same
    bytes with backoff (3 attempts by default). That is what you want for a
    transient failure — database down, lock held — and what you **do not** want
    for a body that will never get through: handle that inside the handler and
    answer `200`. An event with no handler, or an event the gateway invents
    later, is already a `200` with a `debug` log.

### Under the hood: the route the factory builds

???+ "The same route, written by hand"

    When you need the envelope — or when the route lives inside your service,
    with its own controller and dependencies (step 3) — the manual route is
    exactly this:

    ```python title="zap_manual.py" hl_lines="9 14"
    from fastapi import Depends, FastAPI

    from tempest_fastapi_sdk.integrations.messaging.zap import (
        ZapWebhookDelivery,
        make_zap_webhook_dependency,
    )

    app: FastAPI = FastAPI()
    verify_zap = make_zap_webhook_dependency(secret="my-secret")


    @app.post("/webhooks/zap", include_in_schema=False)
    async def receive_zap(
        delivery: ZapWebhookDelivery = Depends(verify_zap),
    ) -> dict[str, str]:
        """Receive every gateway delivery and print the incoming messages.

        Args:
            delivery (ZapWebhookDelivery): The delivery, signature already
                checked and body already validated.

        Returns:
            dict[str, str]: Always ``200``, so the gateway does not redeliver.
        """
        if delivery.inbound is not None:
            print(f"{delivery.inbound.push_name}: {delivery.inbound.text}")
        return {"status": "ok"}
    ```

    The difference is in the body: the factory dispatches on `event` and
    answers on its own, with the event name echoed. Yours does whatever you
    want after receiving the `ZapWebhookDelivery` — and it can still use
    `Depends(verify_zap)`, which is the same dependency the factory builds for
    you.

### What the dependency handles for you

The signature travels in the `x-zap-signature` header, HMAC-SHA256 in hex
with a `sha256=` prefix, computed over the **raw** body before any parsing
and compared with `hmac.compare_digest`. The two classic mistakes become
impossible: verifying over re-serialized JSON (which changes whitespace and
key order) and comparing with `==`. A header without the `sha256=` prefix is
also `401`, even with the right hex.

!!! tip "Answer 2xx to everything that passed the signature"
    The gateway treats any non-2xx answer as a failure and redelivers with
    backoff, up to `CALLBACK_MAX_ATTEMPTS` attempts (3 by default). A `422`
    for a new event protects nothing: it only produces attempts, and the
    gateway gives up on the delivery in the end. That is why the route does
    **not** fail on a body it does not recognize — it answers `200` with the
    event name and logs at `debug` (see step 2).

To see it work without the gateway, sign the body with `sign_zap_webhook`
(HMAC-SHA256 of the raw body, hex, `sha256=` prefix) and send it through the
`TestClient`. The body is the inbound example from the gateway's README:

```python title="simulate.py"
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZAP_WEBHOOK_SIGNATURE_HEADER,
)
from tempest_fastapi_sdk.testing.fakes import sign_zap_webhook
from zap_minimal import app

SECRET: str = "my-secret"
BODY: bytes = (
    '{"event":"message.received","messageId":"ABCD1234",'
    '"from":"5511999999999@s.whatsapp.net","chatKey":"5511999999999",'
    '"pushName":"Fulano","text":"Hello!","mediaType":null,"mediaUrl":null,'
    '"timestamp":"2026-04-21T18:30:00.000Z"}'
).encode()

client: TestClient = TestClient(app)
signed = client.post(
    "/webhooks/zap",
    content=BODY,
    headers={ZAP_WEBHOOK_SIGNATURE_HEADER: sign_zap_webhook(BODY, SECRET)},
)
print(signed.status_code, signed.json())
unsigned = client.post("/webhooks/zap", content=BODY)
print(unsigned.status_code, unsigned.json())
```

```console
$ python simulate.py
Fulano: Hello!
200 {'ok': True, 'event': 'message.received'}
401 {'detail': 'Invalid zap-api webhook signature'}
```

## Step 2 — Dispatch by type with the enums

Every value the gateway sends as a string has an enum in the SDK. They are
all `StrEnum`: a member **equals** its wire string, so code that already
compares against `"audio"` keeps working — the enum adds autocompletion, type
checking and one place to read what exists.

| Enum | Where it shows up | Values |
| --- | --- | --- |
| `ZapWebhookEventEnum` | `delivery.event` | `MESSAGE_RECEIVED`, `MESSAGE_SENT`, `MESSAGE_DELIVERED`, `MESSAGE_READ`, `MESSAGE_FAILED` |
| `ZapInboundMediaTypeEnum` | `message.media_type` | `IMAGE`, `VIDEO`, `AUDIO`, `DOCUMENT`, `STICKER` (`None` is plain text) |
| `ZapJidServerEnum` | `message.from_server` | `USER`, `LID`, `GROUP`, `BROADCAST`, `NEWSLETTER` and five more from Baileys |
| `ZapOutboundKindEnum` | `callback.kind` | `TEXT`, `IMAGE`, `VIDEO`, `AUDIO`, `DOCUMENT`, `REACTION` |
| `AcceptedResponseStatus` | `callback.status` | `SENT`, `DELIVERED`, `READ`, `FAILED` (plus `QUEUED` and `SENDING`, which never reach the webhook) |

Step 1 dispatched for you; here the route is yours again, because `event` is
what picks the path and it lives on `ZapWebhookDelivery` — the factory hands
the handler only the body (`ZapInboundMessage` or `ZapStatusCallback`), already
opened on the right model. To use the factory with these functions, wrap each
in an `async def ... -> None` handler and pass it as `on_inbound` /
`on_status`: they are synchronous and return `str`, and the factory awaits the
handler.

```python title="zap_dispatch.py" hl_lines="27 29 31 34 36 51 53"
from fastapi import Depends, FastAPI

from tempest_fastapi_sdk.integrations.messaging.zap import (
    AcceptedResponseStatus,
    ZapInboundMediaTypeEnum,
    ZapInboundMessage,
    ZapJidServerEnum,
    ZapOutboundKindEnum,
    ZapStatusCallback,
    ZapWebhookDelivery,
    make_zap_webhook_dependency,
)

app: FastAPI = FastAPI()
verify_zap = make_zap_webhook_dependency(secret="my-secret")


def describe_inbound(message: ZapInboundMessage) -> str:
    """Decide what to do with an incoming message, looking only at enums.

    Args:
        message (ZapInboundMessage): The validated message.

    Returns:
        str: A label for the chosen path.
    """
    if message.from_server is ZapJidServerEnum.BROADCAST:
        return "ignore: status story"
    if message.from_server is ZapJidServerEnum.GROUP:
        return f"group: {message.text}"
    match message.media_type:
        case None:
            return f"text: {message.text}"
        case ZapInboundMediaTypeEnum.AUDIO:
            return "audio: transcribe"
        case ZapInboundMediaTypeEnum.IMAGE | ZapInboundMediaTypeEnum.VIDEO:
            return f"visual, caption: {message.text}"
        case _:
            return f"file: {message.media_type}"


def describe_status(callback: ZapStatusCallback) -> str:
    """Decide what to do with a send status, looking only at enums.

    Args:
        callback (ZapStatusCallback): The validated status.

    Returns:
        str: A label for the chosen path.
    """
    if callback.status == AcceptedResponseStatus.FAILED:
        return f"failed: {callback.error}"
    if callback.kind == ZapOutboundKindEnum.REACTION:
        return "reaction delivered: nothing to show"
    return f"{callback.kind} is now {callback.status}"


@app.post("/webhooks/zap", include_in_schema=False)
async def receive_zap(
    delivery: ZapWebhookDelivery = Depends(verify_zap),
) -> dict[str, str]:
    """Dispatch each delivery to the handler for its kind.

    Args:
        delivery (ZapWebhookDelivery): The verified delivery.

    Returns:
        dict[str, str]: The chosen path, or ``ignored`` for an event the
        SDK does not model.
    """
    if delivery.inbound is not None:
        return {"handled": describe_inbound(delivery.inbound)}
    if delivery.status is not None:
        return {"handled": describe_status(delivery.status)}
    return {"handled": "ignored", "event": delivery.event_name}
```

Sending one delivery of each kind, signed as in step 1:

```python title="simulate_dispatch.py"
import json
from typing import Any

from fastapi.testclient import TestClient

from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZAP_WEBHOOK_SIGNATURE_HEADER,
)
from tempest_fastapi_sdk.testing.fakes import sign_zap_webhook
from zap_dispatch import app

SECRET: str = "my-secret"
WHEN: str = "2026-04-21T18:30:00.000Z"
DELIVERIES: list[dict[str, Any]] = [
    {
        "event": "message.received",
        "messageId": "M1",
        "text": "Hello!",
        "from": "5511999999999@s.whatsapp.net",
        "timestamp": WHEN,
    },
    {
        "event": "message.received",
        "messageId": "M2",
        "mediaType": "audio",
        "from": "123456789012345@lid",
        "timestamp": WHEN,
    },
    {
        "event": "message.received",
        "messageId": "M3",
        "text": "good morning",
        "from": "120363000000000000@g.us",
        "timestamp": WHEN,
    },
    {
        "event": "message.received",
        "messageId": "M4",
        "mediaType": "image",
        "from": "status@broadcast",
        "timestamp": WHEN,
    },
    {
        "event": "message.read",
        "id": "out-1",
        "consumer": "bot",
        "kind": "text",
        "to": "5511999999999",
        "status": "read",
        "timestamp": WHEN,
    },
    {
        "event": "message.failed",
        "id": "out-2",
        "consumer": "bot",
        "kind": "image",
        "to": "5511999999999",
        "status": "failed",
        "error": "number not on WhatsApp",
        "timestamp": WHEN,
    },
    {"event": "message.edited", "messageId": "M1", "timestamp": WHEN},
]

client: TestClient = TestClient(app)
for delivery in DELIVERIES:
    body: bytes = json.dumps(delivery).encode()
    response = client.post(
        "/webhooks/zap",
        content=body,
        headers={ZAP_WEBHOOK_SIGNATURE_HEADER: sign_zap_webhook(body, SECRET)},
    )
    print(f"{delivery['event']:<17} {response.status_code} {response.json()}")
```

```console
$ python simulate_dispatch.py
message.received  200 {'handled': 'text: Hello!'}
message.received  200 {'handled': 'audio: transcribe'}
message.received  200 {'handled': 'group: good morning'}
message.received  200 {'handled': 'ignore: status story'}
message.read      200 {'handled': 'text is now read'}
message.failed    200 {'handled': 'failed: number not on WhatsApp'}
message.edited    200 {'handled': 'ignored', 'event': 'message.edited'}
```

Let's go piece by piece.

### Which body arrived: `inbound`, `status` or neither

The same URL receives `message.received` and
`message.{sent,delivered,read,failed}`, with different shapes. The dependency
already returns the validated body in the right field:

| `delivery.event` | Body in |
| --- | --- |
| `ZapWebhookEventEnum.MESSAGE_RECEIVED` | `delivery.inbound` (`ZapInboundMessage`) |
| `MESSAGE_SENT`, `MESSAGE_DELIVERED`, `MESSAGE_READ`, `MESSAGE_FAILED` | `delivery.status` (`ZapStatusCallback`) |
| `None` | neither — log `event_name` and `payload` and answer `200` |

`event` is set only when the matching body validated, so asking
`delivery.inbound is not None` and `delivery.status is not None` is the
complete dispatch — and it is the form the type checker understands, because
it narrows the `Optional` for you. `None` covers an event this SDK version
does not know (the `message.edited` above) and a known event whose body does
not match the model.

### `from_server`: what kind of address wrote

`from_` is the raw JID, `<user>@<server>`, and the server says whether it is
a person (`s.whatsapp.net` or `lid`), a group (`g.us`), a status story
(`status@broadcast`) or a channel (`newsletter`). `message.from_server` reads
that part and returns the `ZapJidServerEnum` member — `None` when there is no
`@` or the server is unknown.

!!! warning "The gateway does not filter on the JID's server"
    The gateway's `publishMessage` (`src/services/whatsapp.service.ts`,
    commit `d0477d8`) forwards every `notify` message with content, without
    looking at the `remoteJid`'s server — read in the code, not measured on a
    live session. So a status story (`status@broadcast`) or a channel post
    can arrive as `message.received`, and replying to it, or storing it as a
    conversation, is almost never what you want. Filter on `from_server`.

### `is` for the envelope, `==` for the body

`ZapWebhookDelivery` is a dataclass, so `delivery.event` holds the member
itself and `delivery.event is ZapWebhookEventEnum.MESSAGE_RECEIVED` works.
`from_server` returns the member too. Inside `ZapInboundMessage` and
`ZapStatusCallback`, as in every `BaseSchema`, enum fields hold the
**value** — compare with `==` (or use `match`, which compares with `==`).

`callback.kind` is `str` on purpose, not `ZapOutboundKindEnum`: the gateway
declares it as `string`, and a send kind it gains later must not turn a
message's status into an `event=None` delivery. Compare it with the enum
anyway — `callback.kind == ZapOutboundKindEnum.REACTION`.

## Step 3 — The service layer

So far the rules live in the route. In a real service they go into layers,
and most of them **come ready-made**: storing each message once, never
regressing a status and recording each send once per key are the same for
every consumer of the gateway, so the SDK ships them as `ZapInbox`. What is
left for you is the rule that is yours alone — whom to answer, and with what.

| Layer | Job here |
| --- | --- |
| **model** | two tables, each with a mixin: `ZapInboundMessageMixin` (`UNIQUE` on `message_id`) and `ZapDeliveryMixin` (`UNIQUE` on `outbound_id`) |
| **repository** | the SDK's `BaseRepository`, one per table |
| **service** | `ZapInbox` does `claim`, `track` and `send_text`; your service decides the reply |
| **controller** | pick the method by the body the delivery carries |
| **router** | receive the `POST`, verify through the dependency and delegate — one line |

The file below holds all of them, in order, so the example runs. The
`fake_gateway` stands in for the gateway through an `httpx.MockTransport`:
it accepts the `send-text` with one outbox row per `idempotency-key`
(answering `deduped=True` when the key repeats, like the real gateway).

```python title="zap_service.py"
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import APIRouter, Depends, FastAPI, Request
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    BaseRepository,
)
from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZapClient,
    ZapDeliveryMixin,
    ZapInboundMessage,
    ZapInboundMessageMixin,
    ZapInboundOutcomeEnum,
    ZapInbox,
    ZapWebhookDelivery,
    ZapWebhookOutcome,
    ZapWebhookResponseSchema,
    is_replyable,
    make_zap_webhook_dependency,
    zap_http_client,
)

OUTBOX: dict[str, str] = {}


def fake_gateway(request: httpx.Request) -> httpx.Response:
    """Stand in for the gateway: one outbox row per ``idempotency-key``.

    Args:
        request (httpx.Request): The call the ``ZapClient`` made.

    Returns:
        httpx.Response: The ``202`` the gateway would answer —
        ``deduped=True`` when the key was already used.
    """
    key: str = request.headers["idempotency-key"]
    deduped: bool = key in OUTBOX
    if not deduped:
        OUTBOX[key] = f"out-{len(OUTBOX) + 1}"
    print(f"  gateway: send-text key={key} id={OUTBOX[key]} deduped={deduped}")
    return httpx.Response(
        202, json={"id": OUTBOX[key], "status": "queued", "deduped": deduped}
    )


db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
verify_zap = make_zap_webhook_dependency(secret="my-secret")


class ZapMessageModel(ZapInboundMessageMixin, BaseModel):
    """An incoming message, stored only once."""

    __tablename__ = "zap_messages"


class ZapDeliveryModel(ZapDeliveryMixin, BaseModel):
    """The last known status of a sent message."""

    __tablename__ = "zap_deliveries"


class ZapBotService:
    """The rule that is yours alone: whom to answer, and with what."""

    def __init__(self, inbox: ZapInbox[ZapMessageModel, ZapDeliveryModel]) -> None:
        """Keep the inbox.

        Args:
            inbox (ZapInbox[ZapMessageModel, ZapDeliveryModel]): Storage,
                status and sending.
        """
        self.inbox: ZapInbox[ZapMessageModel, ZapDeliveryModel] = inbox

    async def receive(self, message: ZapInboundMessage) -> ZapInboundOutcomeEnum:
        """Store the message and reply to the sender.

        ``is_replyable`` filters to freshly stored messages (``stored`` or
        ``media-lost``) with a resolved ``chat_key``; ``require_text=False``
        includes captionless media. ``send_reply`` quotes ``message_id`` and
        builds ``idempotency_key="reply_<message_id>"`` automatically,
        rejecting a raw JID containing ``@`` before hitting the gateway.

        Args:
            message (ZapInboundMessage): The already validated message.

        Returns:
            ZapInboundOutcomeEnum: What the inbox did with it.
        """
        outcome: ZapInboundOutcomeEnum = await self.inbox.claim(message)
        if (
            is_replyable(outcome, message, require_text=False)
            and message.chat_key is not None
        ):
            await self.inbox.send_reply(
                message.chat_key,
                message.message_id,
                "Got it, thanks!",
            )
        return outcome


class ZapWebhookController:
    """Connect the gateway's delivery to the right method."""

    def __init__(self, service: ZapBotService) -> None:
        """Keep the service.

        Args:
            service (ZapBotService): The business rules.
        """
        self.service: ZapBotService = service

    async def handle(self, delivery: ZapWebhookDelivery) -> ZapWebhookResponseSchema:
        """Dispatch on the body the delivery carried.

        Args:
            delivery (ZapWebhookDelivery): The verified delivery.

        Returns:
            ZapWebhookResponseSchema: What happened, always with ``200``.
        """
        status: ZapWebhookOutcome = "ignored"
        if delivery.inbound is not None:
            status = await self.service.receive(delivery.inbound)
        elif delivery.status is not None:
            status = await self.service.inbox.track(delivery.status)
        return ZapWebhookResponseSchema(status=status, event=delivery.event_name)


def get_zap_client(request: Request) -> ZapClient:
    """Return the gateway client the lifespan opened.

    Args:
        request (Request): The current request.

    Returns:
        ZapClient: The client shared by the application.
    """
    client: ZapClient = request.app.state.zap
    return client


def get_zap_bot_service(
    session: AsyncSession = Depends(db.session_dependency),
    client: ZapClient = Depends(get_zap_client),
) -> ZapBotService:
    """Build the service over the request's session.

    Args:
        session (AsyncSession): The request's session.
        client (ZapClient): The gateway client.

    Returns:
        ZapBotService: The ready service.
    """
    return ZapBotService(
        ZapInbox(
            BaseRepository(session, model=ZapMessageModel),
            BaseRepository(session, model=ZapDeliveryModel),
            client,
        )
    )


def get_zap_webhook_controller(
    service: ZapBotService = Depends(get_zap_bot_service),
) -> ZapWebhookController:
    """Build the controller over the service.

    Args:
        service (ZapBotService): The request's service.

    Returns:
        ZapWebhookController: The ready controller.
    """
    return ZapWebhookController(service)


router: APIRouter = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/zap", include_in_schema=False)
async def receive_zap(
    delivery: ZapWebhookDelivery = Depends(verify_zap),
    controller: ZapWebhookController = Depends(get_zap_webhook_controller),
) -> ZapWebhookResponseSchema:
    """Receive the gateway's deliveries, inbound and status.

    Args:
        delivery (ZapWebhookDelivery): The verified delivery.
        controller (ZapWebhookController): The request's controller.

    Returns:
        ZapWebhookResponseSchema: What happened to the delivery.
    """
    return await controller.handle(delivery)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create the tables and open the gateway client with the service.

    Args:
        app (FastAPI): The application.

    Yields:
        None: While the service is up.
    """
    await db.create_tables()
    async with zap_http_client(
        "http://127.0.0.1:3000",
        "<your key>",
        transport=httpx.MockTransport(fake_gateway),
    ) as http:
        app.state.zap = ZapClient(http)
        yield
    await db.disconnect()


app: FastAPI = FastAPI(lifespan=lifespan)
app.include_router(router)
```

!!! note "`create_tables()` here is a demo shortcut"
    The example fits in a single file, so it creates the tables straight
    in the lifespan. In a service, the lifespan calls `sync_schema_async()`
    over the Alembic migrations: `create_tables()` adds no column to a
    table that already exists. See
    [Migrations »](migrations.md#3-sync-the-schema-in-the-lifespan).

Running a sequence of deliveries against it:

```python title="run_service.py"
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.integrations.messaging.zap import (
    AcceptedResponseStatus,
    ZapInboundMediaTypeEnum,
)
from tempest_fastapi_sdk.testing.fakes import make_zap_inbound, make_zap_status
from test_zap_service import post
from zap_service import app

with TestClient(app) as client:
    for label, payload in [
        ("text", make_zap_inbound(message_id="A1", text="Hi")),
        ("same delivery", make_zap_inbound(message_id="A1", text="Hi")),
        (
            "audio",
            make_zap_inbound(
                message_id="A2",
                text=None,
                media_type=ZapInboundMediaTypeEnum.AUDIO,
                media_url="/message/A2/media",
            ),
        ),
        (
            "lost audio",
            make_zap_inbound(
                message_id="A3",
                chat_key=None,
                text=None,
                media_type=ZapInboundMediaTypeEnum.AUDIO,
            ),
        ),
        (
            "group",
            make_zap_inbound(
                message_id="A4",
                from_="120363000000000000@g.us",
                chat_key=None,
                text="good morning",
            ),
        ),
        ("delivered", make_zap_status(id="out-1", status=AcceptedResponseStatus.DELIVERED)),
        ("late sent", make_zap_status(id="out-1", status=AcceptedResponseStatus.SENT)),
        ("read", make_zap_status(id="out-1", status=AcceptedResponseStatus.READ)),
        ("new event", {"event": "message.edited", "messageId": "A1"}),
    ]:
        response = post(client, payload)
        print(f"{label:<14} {response.status_code} {response.json()}")
```

```console
$ python run_service.py
  gateway: send-text key=reply_A1 id=out-1 deduped=False
text           200 {'status': 'stored', 'event': 'message.received'}
same delivery  200 {'status': 'duplicate', 'event': 'message.received'}
  gateway: send-text key=reply_A2 id=out-2 deduped=False
audio          200 {'status': 'stored', 'event': 'message.received'}
lost audio     200 {'status': 'media-lost', 'event': 'message.received'}
group          200 {'status': 'skipped', 'event': 'message.received'}
delivered      200 {'status': 'applied', 'event': 'message.delivered'}
late sent      200 {'status': 'stale', 'event': 'message.sent'}
read           200 {'status': 'applied', 'event': 'message.read'}
new event      200 {'status': 'ignored', 'event': 'message.edited'}
```

`run_service.py` uses the SDK's `make_zap_inbound` and `make_zap_status`
together with `post` from step 4. The second delivery also shows up in the log, as a `WARNING`
from `BaseRepository` (`IntegrityError on ZapMessageModel.add: unique
violation; table=zap_messages; columns=message_id; ...`) — that is the claim
working, not an error.

Now each piece.

### What `ZapInbox` does for you

**`claim`: idempotency by `messageId`.** Deliveries go through the gateway's
`callback_deliveries` queue, with retries: the same message arrives more than
once when your answer is lost, or when the gateway restarts mid-`POST`. The
`UNIQUE` on `message_id` is the claim — the insert of whoever arrives second
hits it and `claim` returns `duplicate`. There is no `exists` before the
insert: two replicas checking at the same time would both see "not there"
and both store. A conflict whose `message_id` is **not** stored is not a
duplicate (another constraint on your table refused the row) and is raised.
See [Idempotency](idempotency.md) for the same reasoning on your own routes.

**`claim`: only a person's conversation.** `accepted_servers` defaults to
`ZapJidServerEnum.USER` and `ZapJidServerEnum.LID`; groups, broadcasts and channels
come back `skipped` without being stored. Pass another `frozenset` to accept
more.

**`claim` and `get_message_media`: media only through the gateway.** The
gateway downloads the media when the message arrives, and WhatsApp does not
serve it again afterwards. `claim` downloads nothing: it stores the
`media_type`, and whoever needs the bytes calls
`inbox.get_message_media(message_id)` (a facade over
`client.get_message_media(message_id)`). When `media_type` is set and
`media_url` is `None`, the download failed or went over `MEDIA_MAX_BYTES`: the
row is stored and `claim` returns `media-lost`.

**`track`: status out of order, and before the send.** Each delivery has its
own retry and backoff, so a `sent` whose first `POST` failed can land after
the `delivered`. And the gateway guards its **own** row against regression,
but sends the callback anyway. `track` applies the status only when
`is_forward_transition(current, new)` says it moves forward:

- the ladder is `queued < sending < sent < delivered < read`;
- repeating the current status, or stepping down the ladder, is not forward;
- `failed` is terminal — nothing overwrites it —, and it only overwrites
  `queued`, `sending` and `sent`, because `delivered` and `read` already prove
  the message arrived; the callback's `error` goes to the `error` column.

The row is keyed by the callback's `id` — the outbox row the send's `202`
returned — and is **created** when it does not exist: the gateway can call
back before the send was committed, and answering `404` would only spend its
retries.

**`send_text`: one record per key.** The send stores the delivery row with
the `202`'s `id` and the `idempotency_key`. On a re-delivery, the same key
makes the gateway answer `deduped=True`, and `send_text` finds the row by the
key instead of creating another. If `track` already created the row from a
callback, `send_text` only attaches the key — and never steps the status
down. A `202` that is already `failed` raises `ZapSendFailedException`
(`502`, `code="ZAP_SEND_FAILED"`) and records nothing.

!!! note "The commit belongs to `BaseRepository`, not to the session"
    `db.session_dependency` does **not** commit at the end of the request.
    Every `ZapInbox` write goes through `BaseRepository.add` or `update`,
    which commit. Changing a row's attribute without calling `update` looks
    like it works in a test and stores nothing.

!!! tip "Why `text` is `Text` and nullable"
    A media message without a caption arrives without `text`, and a WhatsApp
    message has no 255-character ceiling. `ZapInboundMessageMixin` declares
    `text` as a nullable `Text`. A required `String(255)` column refuses the
    captionless media on any database, and the long text on PostgreSQL —
    SQLite ignores the declared length and stores it all, so an in-memory
    test does not show it.

### Your service: the reply and standard schemas

`is_replyable(outcome, message, *, require_text=True)` decides whether a
claimed message can be answered: it requires `outcome` in `REPLYABLE_OUTCOMES`
(`stored` or `media-lost`), a resolved `message.chat_key` and, by default,
non-empty `message.text`. Pass `require_text=False` to also reply to
captionless media (audio, images). `send_reply(chat_key, message_id, text, *,
key_prefix="reply_")` quotes `reply_to=message_id`, computes
`idempotency_key=f"{key_prefix}{message_id}"` and rejects raw JIDs containing
`"@"` (`@lid`, `@s.whatsapp.net`) with `ValueError` before touching the
gateway.

**`chatKey`, not `from`.** `from_` is the raw address, and the same person
can arrive through a number and later through a LID — grouping by `from_`
splits one conversation in two. `chat_key` is the number's digits, already
resolved by the gateway from the LID; it is also the `to` that `send_text` and
`send_reply` accept. It is `None` for a LID the gateway could not map —
`claim` stores it and `is_replyable` returns `False`.

**Standard response schemas.** Alongside `ZapWebhookResponseSchema` (`status:
ZapWebhookOutcome`, `event: str | None = None`), the package ships
`ZapInboundMessageResponseSchema` (mirroring `ZapInboundMessageMixin`) and
`ZapDeliveryResponseSchema` (mirroring `ZapDeliveryMixin`), ready for
`model_validate(row)` in query or listing routes.

### The controller: pick the path, nothing else

`ZapWebhookController.handle` looks at which body the delivery carries and
calls `receive` or `inbox.track`. It opens no session, decides no rule, knows
nothing about the gateway. If tomorrow the same event must trigger two things
(store and notify another service), this is where both calls meet.

### The dependencies and the router

`get_zap_bot_service` builds the `ZapInbox` over the request's session
(`db.session_dependency`) and over the `ZapClient` the `lifespan` opened and
kept in `app.state`; `get_zap_webhook_controller` builds the controller over
the service. The router receives both through `Depends` and keeps a single
line, `return await controller.handle(delivery)`.

!!! note "Why the `ZapClient` is born in the `lifespan`"
    A closed `HTTPClient` does not reopen. Created at module level, it
    survives a single `lifespan`: the suite's second `TestClient(app)` finds
    the client closed and fails with `RuntimeError: Cannot send a request, as
    the client has been closed`. Created inside the `lifespan` with
    `zap_http_client(**settings.zap_http_kwargs())` over `ZapSettings`, every
    start-up of the application gets its own.

### Where each piece lives in your service

The single file is there so the example runs. In the Tempest service layout,
each class goes to its layer:

```text
src/
├── api/
│   ├── dependencies/
│   │   ├── controllers.py   # get_zap_webhook_controller
│   │   └── services.py      # get_zap_client, get_zap_bot_service
│   └── routers/
│       └── webhooks.py      # router + receive_zap
├── controllers/
│   └── zap_webhook.py       # ZapWebhookController
├── services/
│   └── zap_bot.py           # ZapBotService (over the SDK's ZapInbox)
└── db/
    └── models/
        └── zap.py           # ZapMessageModel, ZapDeliveryModel
```

`verify_zap` sits next to the other authentication dependencies
(`api/dependencies/auth.py`), reading the secret from settings.

## Step 4 — Testing without the gateway

Use `FakeZapClient`, `sign_zap_webhook`, `make_zap_inbound` and
`make_zap_status` from `tempest_fastapi_sdk.testing.fakes` (also re-exported
from `tempest_fastapi_sdk.testing`) instead of hand-writing
`httpx.MockTransport`, HMAC headers and raw dicts. `FakeZapClient` subclasses
`ZapClient`, deduplicates on `idempotency_key`, records accepted sends in
`sent` and serves media from `media`. The fixture opens `TestClient` as a
context manager so the `lifespan` runs and overrides `get_zap_client` per test.

```python title="test_zap_service.py"
import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZAP_WEBHOOK_SIGNATURE_HEADER,
    AcceptedResponseStatus,
    ZapInboundMediaTypeEnum,
    ZapInboundMessage,
    ZapStatusCallback,
)
from tempest_fastapi_sdk.testing.fakes import (
    FakeZapClient,
    make_zap_inbound,
    make_zap_status,
    sign_zap_webhook,
)
from zap_service import app, get_zap_client

SECRET: str = "my-secret"


def post(
    client: TestClient,
    payload: ZapInboundMessage | ZapStatusCallback | dict[str, Any],
    secret: str = SECRET,
) -> httpx.Response:
    """Sign and deliver a body, like the gateway's callback worker.

    Args:
        client (TestClient): The application's client.
        payload (ZapInboundMessage | ZapStatusCallback | dict[str, Any]): The body.
        secret (str): The secret to sign with.

    Returns:
        httpx.Response: The route's response.
    """
    body: bytes = (
        payload.model_dump_json(by_alias=True).encode()
        if isinstance(payload, (ZapInboundMessage, ZapStatusCallback))
        else json.dumps(payload).encode()
    )
    return client.post(
        "/webhooks/zap",
        content=body,
        headers={ZAP_WEBHOOK_SIGNATURE_HEADER: sign_zap_webhook(body, secret)},
    )


@pytest.fixture
def fake_zap() -> FakeZapClient:
    """Provide a clean in-memory client per test.

    Returns:
        FakeZapClient: The fake gateway client.
    """
    return FakeZapClient()


@pytest.fixture
def client(fake_zap: FakeZapClient) -> Iterator[TestClient]:
    """Start the application with its lifespan and inject ``FakeZapClient``.

    Args:
        fake_zap (FakeZapClient): In-memory client for this test.

    Yields:
        TestClient: The application's client.
    """
    app.dependency_overrides[get_zap_client] = lambda: fake_zap
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def test_wrong_secret_is_401(client: TestClient) -> None:
    """A delivery signed with another secret is refused."""
    response = post(client, make_zap_inbound(message_id="A1"), "other")
    assert response.status_code == 401


def test_message_is_stored_once(
    client: TestClient, fake_zap: FakeZapClient
) -> None:
    """The gateway's redelivery becomes ``duplicate`` and sends only one reply."""
    payload = make_zap_inbound(message_id="A2", text="Hi")
    assert post(client, payload).json() == {
        "status": "stored",
        "event": "message.received",
    }
    assert post(client, payload).json() == {
        "status": "duplicate",
        "event": "message.received",
    }
    assert len(fake_zap.sent) == 1
    assert fake_zap.sent[0].idempotency_key == "reply_A2"


def test_group_is_skipped(client: TestClient, fake_zap: FakeZapClient) -> None:
    """A group message is neither stored nor answered."""
    payload = make_zap_inbound(
        message_id="A3",
        from_="120363000000000000@g.us",
        chat_key=None,
        text="good morning",
    )
    assert post(client, payload).json() == {
        "status": "skipped",
        "event": "message.received",
    }
    assert fake_zap.sent == []


def test_lost_media(client: TestClient) -> None:
    """``mediaType`` without ``mediaUrl`` is lost media."""
    payload = make_zap_inbound(
        message_id="A4",
        text=None,
        media_type=ZapInboundMediaTypeEnum.AUDIO,
    )
    assert post(client, payload).json() == {
        "status": "media-lost",
        "event": "message.received",
    }


def test_late_status_is_stale(client: TestClient) -> None:
    """A ``delivered`` after the ``read`` does not move the status back."""
    assert post(
        client, make_zap_status(id="out-9", status=AcceptedResponseStatus.READ)
    ).json() == {"status": "applied", "event": "message.read"}
    assert post(
        client, make_zap_status(id="out-9", status=AcceptedResponseStatus.DELIVERED)
    ).json() == {"status": "stale", "event": "message.delivered"}


def test_unknown_event_is_200(client: TestClient) -> None:
    """An event the SDK does not model answers ``200``, so it is not retried."""
    payload: dict[str, Any] = {"event": "message.edited", "messageId": "A2"}
    assert post(client, payload).json() == {
        "status": "ignored",
        "event": "message.edited",
    }
```

```console
$ pytest test_zap_service.py -v
test_zap_service.py::test_wrong_secret_is_401 PASSED
test_zap_service.py::test_message_is_stored_once PASSED
test_zap_service.py::test_group_is_skipped PASSED
test_zap_service.py::test_lost_media PASSED
test_zap_service.py::test_late_status_is_stale PASSED
test_zap_service.py::test_unknown_event_is_200 PASSED
```

!!! check "Signature cross-checked with the gateway"
    `sign_zap_webhook` produces the exact same header as the gateway's
    `signPayload` (`src/utils/signature.ts`): the SDK's suite pins two
    signatures produced by the gateway **itself** and checks that they pass
    (`tests/testing/test_fake_zap.py` and
    `tests/integrations/messaging/zap/test_webhooks.py`).

## Recap

- Register the webhook **with** `--secret`; without it the gateway does not
  sign.
- `make_zap_webhook_dependency(secret=...)` verifies the HMAC over the raw
  body and returns a `ZapWebhookDelivery`.
- Dispatch on `delivery.inbound` / `delivery.status`; whatever has neither
  answers `200` and goes to the log.
- Compare against the enums — `ZapWebhookEventEnum`, `ZapInboundMediaTypeEnum`,
  `ZapJidServerEnum`, `ZapOutboundKindEnum`, `AcceptedResponseStatus` — not loose
  strings; `is` on the envelope and on `from_server`, `==` on body fields.
- Filter on `from_server`: groups, status stories and channels arrive too.
- `ZapInbox` + `ZapInboundMessageMixin` / `ZapDeliveryMixin` bring
  idempotency through `UNIQUE` on `message_id` (inbound) and `outbound_id`
  (status and send); `is_replyable` filters replyable deliveries
  (`REPLYABLE_OUTCOMES`) and `send_reply` quotes `message_id` with
  `idempotency_key=f"{key_prefix}{message_id}"`, rejecting raw JIDs with `@`.
- `ZapInboundMessageResponseSchema`, `ZapDeliveryResponseSchema` and
  `ZapWebhookResponseSchema` (`ZapWebhookOutcome`) provide standard schemas
  for query and webhook routes.
- Group and reply by `chat_key`; `None` is a group or a LID with no number.
- Media only through `inbox.get_message_media`, and `media_url: None` with
  `media_type` means lost.
- `ZapInbox.track` applies `is_forward_transition` before writing any
  status, and creates the row of a callback that arrives before the send.
- In tests, use `FakeZapClient`, `sign_zap_webhook`, `make_zap_inbound` and
  `make_zap_status` from `tempest_fastapi_sdk.testing.fakes` to exercise
  `ZapInbox` and webhook routes without a gateway or `httpx.MockTransport`.
- Router → controller → service → repository: the route keeps one line, and
  the rules are testable without HTTP.


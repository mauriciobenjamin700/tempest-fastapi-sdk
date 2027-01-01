---
description: "Use to send WhatsApp messages through the zap-api gateway with the generated client; covers send versus delivery, idempotent retry, three media modes, `bytes` bodies and regeneration."
---

# WhatsApp through zap-api

`zap-api` is the in-house WhatsApp gateway. The SDK ships its whole client
— 42 schemas and 35 operations — generated from the OpenAPI specification
and checked in, so you import it and use it without running codegen in your
own service.

!!! info "The client comes from `tempest-integrations`"
    The core lives in [`tempest-integrations`](https://mauriciobenjamin700.github.io/tempest-integrations/en/), which the SDK
    installs and re-exports. Outside FastAPI, as in Django or a script, import
    from `tempest_integrations.messaging.zap`.

```python
import asyncio

from tempest_fastapi_sdk.integrations.messaging.zap import (
    SendTextRequest,
    ZapClient,
    zap_http_client,
)


async def main() -> None:
    """Send one text message."""
    async with zap_http_client("http://127.0.0.1:3000", "<your key>") as http:
        client: ZapClient = ZapClient(http)
        accepted = await client.send_text(
            body=SendTextRequest(
                to="5511999999999", text="your order is out for delivery"
            ),
            idempotency_key="4f1c9a2e-...",
        )
        print(accepted.id, accepted.status, accepted.deduped)


asyncio.run(main())
```

Authentication is the `x-api-key` header (`ZAP_API_KEY_HEADER`), and only that.
`zap_http_client` builds the `HTTPClient` with that default header and rejects
an empty `base_url` or `api_key` on construction — there is no query-string
fallback, and `idempotency_key` authenticates **nothing**.

## Configure with `ZapSettings` and open in the `lifespan`

Use `ZapSettings` when the gateway URL, API key and webhook secret come from
the environment (or `.env`). The mixin composes with `EnvironmentSettings` and
exposes a typed `zap_http_kwargs()` (`ZapHttpKwargs`) for `zap_http_client`:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvironmentSettings,
    ZapSettings,
)
from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZapClient,
    zap_http_client,
)


class Settings(EnvironmentSettings, ZapSettings, BaseAppSettings):
    """Service configuration including the zap-api integration."""


settings: Settings = Settings()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open the zap-api HTTP client alongside the application.

    Args:
        app (FastAPI): The FastAPI application instance.

    Yields:
        None: While the service is handling requests.
    """
    if not settings.ZAP_ENABLED:
        app.state.zap = None
        yield
        return
    async with zap_http_client(**settings.zap_http_kwargs()) as http:
        app.state.zap = ZapClient(http)
        yield


app: FastAPI = FastAPI(lifespan=lifespan)
```

- `ZAP_BASE_URL`, `ZAP_API_KEY`, `ZAP_WEBHOOK_SECRET`, `ZAP_TIMEOUT` (default
  `10.0`) and `ZAP_ENABLED` (default `True`) come from the mixin.
- Under `ENV=production` with `ZAP_ENABLED=true`, an empty `ZAP_BASE_URL` or
  `ZAP_API_KEY` fails boot through `production_violations()`.
- With `ZAP_ENABLED=false`, the production check is skipped and
  `settings.disabled_integrations()` includes `"zap"`.
- `settings.zap_webhook_secret` returns `str | None` (`None` when
  `ZAP_WEBHOOK_SECRET` is empty), ready to pass to the webhook receiver.

## Sending is not delivering

This is the part that changes how you write the service. A send answers
`202` with the **row that was enqueued**, not with a confirmation that
WhatsApp got it:

```python
import asyncio

from tempest_fastapi_sdk.utils import HTTPClient
from tempest_fastapi_sdk.integrations.messaging.zap import (
    AcceptedResponseStatus,
    SendTextRequest,
    ZapClient,
)


async def main() -> None:
    """Read the status the 202 carries."""
    http: HTTPClient = HTTPClient(
        base_url="http://127.0.0.1:3000",
        default_headers={"x-api-key": "<your key>"},
    )
    async with http:
        client: ZapClient = ZapClient(http)
        accepted = await client.send_text(
            body=SendTextRequest(to="5511999999999", text="hi"),
        )
        assert accepted.status == AcceptedResponseStatus.QUEUED


asyncio.run(main())
```

`status` walks `queued → sending → sent → delivered → read`, or `failed`.
Those transitions arrive on the gateway's **status webhook**.

!!! info "`id` and `status` are nullable, in exactly one case"
    A gateway running **without persistence** (`DATABASE_URL` unset) sends
    inline instead of enqueueing, and answers the same `202` with `id` and
    `status` null — there is no outbox row to name or to report a status
    for. It is the only case where they come back null.

!!! tip "The webhook is modelled by hand"
    The specification describes the webhook in prose and declares neither a
    `webhooks` block nor `callbacks`, so there is nothing to generate from
    it — measured on 2026-12-26 against the document this package generated
    from: 34 operations, zero `callbacks`, no `webhooks`. The receiver is
    ported from the gateway's code instead: see
    [Receiving WhatsApp messages (zap-api)](zap-inbound.md).

## Retry needs the idempotency key

Because sending is asynchronous, a lost `202` leaves you unsure whether the
message was enqueued. Blind resending sends two.

Pass a fresh `idempotency_key` per message, and **reuse the same one** when
you repeat that message:

```python
import asyncio
from uuid import uuid4

from tempest_fastapi_sdk.utils import HTTPClient
from tempest_fastapi_sdk.integrations.messaging.zap import (
    SendTextRequest,
    ZapClient,
)


async def main() -> None:
    """Repeat a send without sending the message twice."""
    http: HTTPClient = HTTPClient(
        base_url="http://127.0.0.1:3000",
        default_headers={"x-api-key": "<your key>"},
    )
    async with http:
        client: ZapClient = ZapClient(http)
        key: str = str(uuid4())

        accepted = await client.send_text(
            body=SendTextRequest(to="5511999999999", text="hi"),
            idempotency_key=key,
        )

        again = await client.send_text(
            body=SendTextRequest(to="5511999999999", text="hi"),
            idempotency_key=key,
        )
        assert again.deduped is True
        assert again.id == accepted.id


asyncio.run(main())
```

The second call is the retry: the network dropped and you never saw the
response. Repeating with the **same** key returns the original row
(`deduped: true`) and sends nothing new.

!!! danger "The key belongs to the message, not to the attempt"
    It is scoped to your consumer and **stays claimed for as long as the
    row exists**. Reusing an old key for a **new** message answers
    `deduped: true` and **sends nothing** — the silence looks like success.
    Generate one key per message.

## What else you can do

| Method | What it does |
| --- | --- |
| `send_text`, `send_image`, `send_video`, `send_audio`, `send_document` | Enqueue a message. All accept `reply_to` |
| `send_location` | Enqueues a point on the map (`latitude`, `longitude`, `name`, `address`) |
| `send_status` | Publishes a text status, seen only by `recipients` |
| `list_groups`, `get_group`, `list_group_messages`, `list_group_senders`, `list_group_changes`, `request_group_history` | Reading the groups the number is in |
| `upload_image`, `upload_video`, `upload_audio`, `upload_document` | Send the file in the body, as `multipart/form-data` |
| `send_image_base64`, `send_video_base64`, `send_audio_base64`, `send_document_base64` | Send the file inline as base64, in JSON |
| `react` | Enqueues an emoji reaction to a message |
| `set_typing`, `mark_read` | Presence signals. They answer `204` |
| `check_number` | Whether the number exists on WhatsApp, and its JID |
| `get_history` | A chat's latest messages (`limit` from 1 to 200) |
| `get_message_media` | The media bytes of a stored message |
| `start_session`, `get_session_status`, `get_session_qr`, `get_session_qr_image`, `disconnect_session` | Connection lifecycle |
| `health`, `ready`, `metrics` | Probes and the Prometheus exposition |

`to` accepts two spellings, and the difference is real: the `send_*`
operations require digits (`^\d{10,15}$`), while `react`, `mark_read` and
`set_typing` also accept the full JID the inbound webhook delivers
(`^\d{10,15}(@s\.whatsapp\.net)?$`).

## Publish a link with a preview: chat, group and status

*(since 1.15.0)* With a URL in the text, the gateway fetches the first one when
it sends and builds the card from the page's Open Graph tags: `og:title`,
`og:description` and `og:image`. That page is what
[`make_share_router`](share-preview.md) serves:

```python
from tempest_fastapi_sdk.integrations.messaging.zap import (
    SendStatusRequest,
    SendTextRequest,
    ZapClient,
)


async def publish_link(
    zap: ZapClient,
    *,
    item_id: str,
    link: str,
    phone: str,
    group: str,
    contacts: list[str],
) -> None:
    """Publish the link to a chat, a group and the status.

    Args:
        zap (ZapClient): The gateway client.
        item_id (str): Shared item, used in the idempotency key.
        link (str): Public URL of the item's page.
        phone (str): Phone of the chat, digits only.
        group (str): JID of the group (`...@g.us`).
        contacts (list[str]): Phones that see the status, up to 256.
    """
    await zap.send_text(
        body=SendTextRequest(to=phone, text=link),
        idempotency_key=f"share-{item_id}-{phone}",
    )
    await zap.send_text(
        body=SendTextRequest(chat=group, text=link),
        idempotency_key=f"share-{item_id}-{group}",
    )
    await zap.send_status(
        body=SendStatusRequest(text=link, recipients=contacts),
        idempotency_key=f"share-{item_id}-status",
    )
```

- **A chat** uses `to`, digits only. **A group** uses `chat`, the JID the
  webhook delivers in `message.from_`. Send one of them: both, or neither, is a
  `400`. `chat` works for images, video, audio and documents too.
- **The status** is text only, and only those in `recipients` see it. A number
  without a WhatsApp account is skipped. On the webhook, `kind` is
  `ZapOutboundKindEnum.STATUS`.
- **The page must be on a public address.** The gateway does not fetch from
  `localhost` or a private network. If the page does not answer, the message
  goes out without the card. `link_preview=False` turns the fetch off.

To list the groups and find the JID, use `list_groups()`.

!!! info "The gateway needs those routes"
    Groups, status and previews arrived together in `zap-api`. The new client on
    an old gateway still sends to phone numbers; the rest depends on updating
    the gateway.

## Three ways to send media

The same image reaches WhatsApp by three routes, and the choice is about
where the file lives:

| Route | When to use it |
| --- | --- |
| `send_image(body=...)` | The file already has a public URL; the gateway fetches it |
| `upload_image(file=...)` | The file exists only on the caller's disk |
| `send_image_base64(body=...)` | You already hold the bytes and want a single JSON body |

The `upload_*` routes are `multipart/form-data`, so the client exposes
them with the form's fields flattened — the file on `files`, the scalars
on `data`:

```python
import asyncio
from pathlib import Path

from tempest_fastapi_sdk.utils import HTTPClient
from tempest_fastapi_sdk.integrations.messaging.zap import ZapClient


async def main() -> None:
    """Upload an image from disk."""
    http: HTTPClient = HTTPClient(
        base_url="http://127.0.0.1:3000",
        default_headers={"x-api-key": "<your key>"},
    )
    async with http:
        client: ZapClient = ZapClient(http)
        accepted = await client.upload_image(
            file=Path("invoice.png").read_bytes(),
            to="5511999999999",
            caption="your invoice",
        )
        print(accepted.id, accepted.status)


asyncio.run(main())
```

!!! warning "The file is `bytes`, and the retry is why"
    `HTTPClient` repeats the request on network errors and on `5xx`, and a
    retry re-sends the same arguments. A file object is already consumed by
    the first attempt, so the second would upload a truncated body — which
    the server cannot tell from a short file. That is why the part is
    `bytes`.

    Hand `HTTPClient` a stream directly and it **does not retry**: one
    attempt, and its response is what you get. That is the right trade
    between not retrying and retrying wrong.

!!! note "The cap is `MEDIA_MAX_BYTES`"
    16MB by default, enforced while the body streams — an oversized upload
    is cut off mid-flight rather than buffered in full and refused
    afterwards. The client sees `413`.

## A body that is not JSON arrives as `bytes`

Three operations answer a success body that is not JSON:
`get_message_media` (`application/octet-stream`), `get_session_qr_image`
(`image/png`) and `metrics` (`text/plain`). The client types them
`-> bytes` and hands the body over **undecoded** — the specification
carries no charset, and guessing one corrupts silently.

```python
import asyncio
from pathlib import Path

from tempest_fastapi_sdk.utils import HTTPClient
from tempest_fastapi_sdk.integrations.messaging.zap import ZapClient


async def main() -> None:
    """Save the media of an inbound message."""
    http: HTTPClient = HTTPClient(
        base_url="http://127.0.0.1:3000",
        default_headers={"x-api-key": "<your key>"},
    )
    async with http:
        client: ZapClient = ZapClient(http)

        media: bytes = await client.get_message_media("3EB0C767D26B8E3C1A2B")
        Path("received.bin").write_bytes(media)

        scrape: bytes = await client.metrics()
        print(scrape.decode("utf-8"))


asyncio.run(main())
```

!!! danger "The media cannot be fetched again"
    The gateway downloads media while the message is still in memory, and
    WhatsApp **will not serve it again**. A message whose download failed
    or exceeded `MEDIA_MAX_BYTES` is stored with a media type and no file,
    and answers `404` here. This endpoint is the only route to those bytes
    — fetch them when the inbound webhook tells you, not later.

!!! note "`health` and `ready` are still `-> None`"
    These two are not the case above: the specification declares both with
    **no content**, so there is no declared body to type. They do answer
    real JSON, though — measured on 2026-09-06 against a running gateway:

    ```console
    $ curl -s http://127.0.0.1:3000/health
    {"status":"ok","session":"disconnected","ready":false,
     "reconnectAttempts":0,"queue":{"queued":0,"oldestQueuedSeconds":null}}
    $ curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3000/ready
    503
    ```

    `/ready` answers the same object without `status`. **Nothing in this
    repository reproduces it**: the gateway is external, and there is no
    fixture or cassette here — the command above is the evidence, and it
    needs a gateway running. Declaring the schema on the gateway makes
    the regeneration expose it, and it becomes verifiable offline like the
    rest.

## Regenerating

The client is generated from the gateway's OpenAPI document, in the
[`tempest-integrations`](https://github.com/mauriciobenjamin700/tempest-integrations) repository:

```bash
make zap-fetch    # re-reads the document from the gateway (needs it up)
make zap-regen    # regenerates from the vendored file, offline
```

The SDK re-exports the result, so a change arrives by raising the package's
version. `zap-fetch` reads `ZAP_OPENAPI_URL`, or `http://127.0.0.1:3000` by default.
Unlike OpenPix and Mercado Pago, there is **no canonical public URL** for
this specification — it is ours, and it is served from wherever the gateway
runs. That is why the vendored file is the authority, and why
`SPEC_SHA256` records which bytes the `tempest-integrations` checkout generated
from.

## Recap

- `ZapSettings` reads `ZAP_*` from the environment, guards production boot and
  feeds `zap_http_client(**settings.zap_http_kwargs())` inside `lifespan`.
- `ZapClient` over `zap_http_client`, with `x-api-key` (`ZAP_API_KEY_HEADER`)
  as its default header.
- A send answers `202` and an enqueued row — **not** a delivery.
- One `idempotency_key` per message, reused only to retry that message.
- A non-JSON body arrives as `bytes`; media exists exactly once.
- The webhook (inbound and status) is received with `make_zap_webhook_dependency`:
  [Receiving WhatsApp messages (zap-api)](zap-inbound.md).
- The client is generated in the `tempest-integrations` repository; the SDK
  re-exports it.

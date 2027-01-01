---
description: "Serve WhatsApp through Evolution API, the Cloud API or zap with the same code: WhatsAppProvider, a FastAPI webhook route, errors and a fake."
---

# WhatsApp: one contract, many providers

Each WhatsApp provider has its own endpoints and webhooks. With
`WhatsAppProvider`, the service talks to a single contract: changing provider
means building another adapter and registering the webhook there. No extra needed.

| Provider | Adapter |
| --- | --- |
| Evolution API | `EvolutionWhatsAppProvider` |
| Meta's Cloud API | `CloudApiWhatsAppProvider` |
| zap-api | `ZapWhatsAppProvider` |

!!! info "The contract comes from `tempest-integrations`"
    How to build each adapter, media, location and the 24-hour window are in the
    [package's recipe](https://mauriciobenjamin700.github.io/tempest-integrations/en/recipes/whatsapp-providers/). This page is the FastAPI part. If you only
    use zap-api and want groups, statuses and history, use
    [`ZapClient`](zap.md).

## Receive and answer

```python
from typing import Annotated

from fastapi import BackgroundTasks, Depends, FastAPI, Request
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.integrations.messaging.whatsapp import WhatsAppProvider
from tempest_fastapi_sdk.testing.fakes import (
    FAKE_WEBHOOK_TOKEN_HEADER,
    FakeWhatsAppProvider,
    make_whatsapp_inbound,
)

app = FastAPI()
register_exception_handlers(app)
provider = FakeWhatsAppProvider()


def get_provider() -> WhatsAppProvider:
    """Return the configured provider."""
    return provider


@app.post("/webhooks/whatsapp")
async def receive(
    request: Request,
    tasks: BackgroundTasks,
    whatsapp: Annotated[WhatsAppProvider, Depends(get_provider)],
) -> dict[str, int]:
    """Check the signature, answer 200 and reply afterwards."""
    messages = whatsapp.parse_webhook(await request.body(), dict(request.headers))
    for message in messages:
        if message.account == whatsapp.account:
            tasks.add_task(whatsapp.send_text, message.sender, "Received!")
    return {"received": len(messages)}


def main() -> None:
    """Deliver a signed webhook and a forged one."""
    client = TestClient(app)
    body = make_whatsapp_inbound(text="hi")
    signed = {FAKE_WEBHOOK_TOKEN_HEADER: "fake-token"}
    assert client.post("/webhooks/whatsapp", content=body, headers=signed).json() == {
        "received": 1
    }
    assert provider.sent[0].text == "Received!"
    assert client.post("/webhooks/whatsapp", content=body).status_code == 401


if __name__ == "__main__":
    main()
```

- Pass the **raw** body (`await request.body()`): the signature covers the bytes.
- A webhook without a valid signature becomes a `401` on its own, through
  `register_exception_handlers`.
- `parse_webhook` returns `[]` for what is not a message from a contact, such as a
  delivery receipt.

!!! info "The Cloud API also needs a `GET` route"
    Meta confirms the webhook URL before using it. Answer in plain text with what
    `CloudApiWhatsAppProvider.verify_subscription(request.query_params)`
    returns, or `400` when it is `None`.

!!! warning "The provider may deliver the same message twice"
    Store `message.message_id` with a unique constraint and ignore repeats,
    otherwise the customer gets the answer twice.

## Errors

Every failure is a `WhatsAppException`, with pt-BR and en-US text in `default_message_catalog()`.

| Situation | Exception | Your API answers |
| --- | --- | --- |
| recipient is not a phone number | `WhatsAppInvalidRecipientException` | `400` |
| webhook without a valid signature | `WhatsAppWebhookSignatureException` | `401` |
| media unavailable | `WhatsAppMediaUnavailableException` | `404` |
| the provider lacks the operation | `WhatsAppUnsupportedException` | `501` |
| send refused | `WhatsAppSendException` | `502` |
| past the 24 h window (Cloud API) | `WhatsAppOutsideWindowException` | `502` |
| failure reading status or media | `WhatsAppRequestException` | `502` |

## Recap

- The service is typed with `WhatsAppProvider`; the adapter is configuration.
- The route hands the raw body and the headers to `parse_webhook`.
- `FakeWhatsAppProvider` tests it all without a network.
- [Full reference](../reference/integrations-payments/integrations-messaging-whatsapp.md).

---
description: "Atenda o WhatsApp pela Evolution API, pela Cloud API ou pelo zap com o mesmo código: WhatsAppProvider, rota de webhook no FastAPI, erros e dublê."
---

# WhatsApp: um contrato, vários provedores

Cada provedor de WhatsApp tem endpoints e webhooks próprios. Com o
`WhatsAppProvider`, o serviço fala com um contrato só: trocar de provedor é
montar outro adapter e cadastrar o webhook nele. Não precisa de extra.

| Provedor | Adapter |
| --- | --- |
| Evolution API | `EvolutionWhatsAppProvider` |
| Cloud API da Meta | `CloudApiWhatsAppProvider` |
| zap-api | `ZapWhatsAppProvider` |

!!! info "O contrato vem do `tempest-integrations`"
    Como montar cada adapter, mídia, localização e a janela de 24 horas estão na
    [receita do pacote](https://mauriciobenjamin700.github.io/tempest-integrations/recipes/whatsapp-providers/). Aqui fica a parte do FastAPI. Se você usa
    só a zap-api e quer grupos, status e histórico, use o
    [`ZapClient`](zap.md).

## Receber e responder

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
    """Devolve o provedor configurado."""
    return provider


@app.post("/webhooks/whatsapp")
async def receive(
    request: Request,
    tasks: BackgroundTasks,
    whatsapp: Annotated[WhatsAppProvider, Depends(get_provider)],
) -> dict[str, int]:
    """Confere a assinatura, responde 200 e atende depois."""
    messages = whatsapp.parse_webhook(await request.body(), dict(request.headers))
    for message in messages:
        if message.account == whatsapp.account:
            tasks.add_task(whatsapp.send_text, message.sender, "Recebido!")
    return {"received": len(messages)}


def main() -> None:
    """Entrega um webhook assinado e outro forjado."""
    client = TestClient(app)
    body = make_whatsapp_inbound(text="oi")
    signed = {FAKE_WEBHOOK_TOKEN_HEADER: "fake-token"}
    assert client.post("/webhooks/whatsapp", content=body, headers=signed).json() == {
        "received": 1
    }
    assert provider.sent[0].text == "Recebido!"
    assert client.post("/webhooks/whatsapp", content=body).status_code == 401


if __name__ == "__main__":
    main()
```

- Passe o corpo **cru** (`await request.body()`): a assinatura é sobre os bytes.
- Webhook sem assinatura válida vira `401` sozinho, pelo
  `register_exception_handlers`.
- `parse_webhook` devolve `[]` para o que não é mensagem de um contato, como
  confirmação de entrega.

!!! info "Na Cloud API, falta uma rota `GET`"
    A Meta confirma a URL do webhook antes de usá-la. Devolva em texto puro o
    que `CloudApiWhatsAppProvider.verify_subscription(request.query_params)`
    retornar, ou `400` quando for `None`.

!!! warning "O provedor pode entregar a mesma mensagem duas vezes"
    Guarde `message.message_id` com uma constraint única e ignore o repetido,
    senão o cliente recebe a resposta em dobro.

## Erros

Toda falha é uma `WhatsAppException`, com texto em pt-BR e en-US no `default_message_catalog()`.

| Situação | Exceção | Sua API responde |
| --- | --- | --- |
| destinatário não é telefone | `WhatsAppInvalidRecipientException` | `400` |
| webhook sem assinatura válida | `WhatsAppWebhookSignatureException` | `401` |
| mídia indisponível | `WhatsAppMediaUnavailableException` | `404` |
| o provedor não tem a operação | `WhatsAppUnsupportedException` | `501` |
| envio recusado | `WhatsAppSendException` | `502` |
| passou da janela de 24 h (Cloud API) | `WhatsAppOutsideWindowException` | `502` |
| falha ao ler estado ou mídia | `WhatsAppRequestException` | `502` |

## Recap

- O serviço tipa `WhatsAppProvider`; o adapter é configuração.
- A rota entrega o corpo cru e os headers a `parse_webhook`.
- `FakeWhatsAppProvider` testa tudo sem rede.
- [Referência completa](../reference/integrations-payments/integrations-messaging-whatsapp.md).

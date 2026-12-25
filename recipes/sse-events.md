# Eventos SSE com payload tipado

O `SSEBroker.publish(channel, data, event=...)` aceita qualquer nome com
qualquer dado. Isso basta para começar, mas ninguém sabe quais campos o
`NEW_ORDER` carrega, e o frontend não tem de onde gerar os tipos.

O `SSEEventCatalog` *(v1.10.0+)* é esse contrato: um mapa de evento para schema.
Ele recusa o payload errado, gera o corpo das rotas admin e documenta o stream.
Conexão, canal e autenticação continuam como na receita de
[Server-Sent Events](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/sse.md).

## Declarar e publicar

```python
# src/core/events.py
from enum import StrEnum
from uuid import UUID

from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.sse import SSEBroker, SSEEventCatalog


class EventEnum(StrEnum):
    """Eventos que o cliente recebe pelo stream."""

    NEW_ORDER = "NEW_ORDER"
    ORDER_PAID = "ORDER_PAID"


class NewOrderData(BaseSchema):
    """Dados de `NEW_ORDER`."""

    order_id: UUID
    total_cents: int


class OrderPaidData(BaseSchema):
    """Dados de `ORDER_PAID`."""

    order_id: UUID


catalog: SSEEventCatalog[EventEnum] = SSEEventCatalog(
    {
        EventEnum.NEW_ORDER: NewOrderData,
        EventEnum.ORDER_PAID: OrderPaidData,
    }
)


async def notify_new_order(broker: SSEBroker, user_id: UUID, order_id: UUID) -> None:
    """Avisa um usuário do pedido novo."""
    data = NewOrderData(order_id=order_id, total_cents=4990)
    await catalog.publish(broker, str(user_id), EventEnum.NEW_ORDER, data)
```

O cliente recebe o nome em `event:` e só o payload em `data:`:

```text
event: NEW_ORDER
data: {"order_id":"0b6f3f4e-6b0f-4d0a-9d7e-0a4b8f0f7c11","total_cents":4990}
```

`catalog.broadcast(broker, evento, dados)` faz o mesmo para todos os canais.

O que ele recusa, antes de qualquer envio (`tests/sse/test_catalog.py`):

- payload de outro evento: `TypeError`;
- evento fora do catálogo: `ValueError`.

Uma **subclasse** do schema passa, e só os campos do schema declarado saem. Um
campo que você acrescentou na subclasse não chega ao cliente.

!!! note "O catálogo é opcional"
    `SSEBroker.publish` continua aceitando nome e dado livres, e os dois podem
    conviver no mesmo canal.

## Rotas admin de envio

Servem para o suporte e para testar o cliente sem disparar o fluxo de negócio:

```python
# src/api/app.py
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import make_token_dependency
from tempest_fastapi_sdk.sse import SSEBroker, make_sse_admin_router

from src.core.events import catalog

broker: SSEBroker = SSEBroker()
app: FastAPI = FastAPI(title="Loja", version="1.0.0")
register_exception_handlers(app)
app.include_router(
    make_sse_admin_router(
        broker,
        catalog,
        admin_dependency=make_token_dependency("s3cr3t"),
    ),
    prefix="/api",
)
```

| Rota | Quem recebe |
| --- | --- |
| `POST /api/sse/admin/users/{user_id}` | O canal daquele usuário |
| `POST /api/sse/admin/broadcast` | Todos os streams abertos |

```bash
curl -i -X POST http://127.0.0.1:8000/api/sse/admin/broadcast \
    -H "X-Token: s3cr3t" -H "Content-Type: application/json" \
    -d '{"event": "ORDER_PAID", "data": {"order_id": "0b6f3f4e-6b0f-4d0a-9d7e-0a4b8f0f7c11"}}'
```

- A resposta é `204`: o evento foi **publicado**. Não diz que havia alguém
  conectado.
- Payload que não é o do evento responde `422`, apontando o campo dentro do
  evento enviado, e nada sai.
- `admin_dependency` é obrigatório. Sem ele a factory levanta `TypeError`; não há
  versão aberta. Em produção, use a dependency de papel do seu serviço no lugar
  do token compartilhado.
- O `user_id` é `UUID` ou inteiro, conforme a chave do seu usuário. Outro texto
  responde `422`.
- O canal padrão é `str(user_id)`, igual ao do `make_sse_router`: `/users/42` chega
  ao canal `"42"`, e um UUID em maiúsculas, ao mesmo canal que em minúsculas. Se
  você passou `channel_for=` lá, passe `channel_for_user=` aqui com a mesma regra;
  ele recebe o id já convertido (`UserId`, de `tempest_fastapi_sdk.db`).

## O contrato no OpenAPI e no AsyncAPI

O corpo das rotas admin é uma união discriminada por `event`, gerada do mapa. Por
isso todo evento e todo payload aparecem em `components.schemas` do
`/openapi.json`, sem uma classe de envelope escrita por você.

O OpenAPI descreve a requisição, não o que chega pelo stream aberto. Para isso
existe o AsyncAPI, e o catálogo escreve o documento:

```python
# src/api/routers/asyncapi.py
from fastapi import APIRouter
from pydantic import JsonValue

from src.core.events import catalog

router: APIRouter = APIRouter()


@router.get("/asyncapi.json", include_in_schema=False)
async def asyncapi() -> dict[str, JsonValue]:
    """Serve o contrato do stream."""
    return catalog.asyncapi(
        title="Loja",
        version="1.0.0",
        address="/api/sse/stream",
    )
```

É um documento AsyncAPI 3.0 com um canal, uma mensagem por evento (o `name` é o
nome em `event:`) e os payloads em `components.schemas`.

!!! warning "Não use `tempest asyncapi-client` nele"
    O comando gera um cliente de **WebSocket**. O documento do catálogo descreve
    um stream SSE, que o cliente lê com `EventSource`; use-o para gerar os tipos
    dos payloads.

## Recap

- `SSEEventCatalog({EventEnum.X: XData})` — um schema por evento.
- `catalog.publish(broker, canal, evento, dados)` e `catalog.broadcast(...)`
  recusam o payload errado antes de enviar.
- `make_sse_admin_router(broker, catalog, admin_dependency=...)` — duas rotas,
  nenhuma aberta.
- Os payloads saem no `/openapi.json` pelas rotas admin e em `catalog.asyncapi(...)`.

Referência: [`SSEEventCatalog`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/realtime-messaging/sse.md#tempest_fastapi_sdk.sse.catalog.SSEEventCatalog)
e [`make_sse_admin_router`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/realtime-messaging/sse.md#tempest_fastapi_sdk.sse.admin_router.make_sse_admin_router).

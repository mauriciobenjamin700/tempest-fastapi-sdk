# Receber mensagens do WhatsApp (zap-api)

A receita [WhatsApp (zap-api)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/zap.md) cobre o lado de **saída**: enviar e
receber um `202`. Esta cobre o outro lado — o gateway fazendo `POST` no seu
serviço quando uma mensagem **chega** e quando uma que você enviou muda de
status.

Você vai construir o receiver em quatro passos, cada um um programa completo
que roda:

1. **A rota pronta** — uma rota que recebe a mensagem e recusa com `401` o que
   não veio do gateway, montada por uma linha.
2. **Os enums** — despachar por tipo de evento, de mídia e de endereço sem
   comparar com string solta.
3. **O router com `ZapInbox`** — `make_zap_inbox_router` liga as duas tabelas
   (`ZapInboundMessageMixin` / `ZapDeliveryMixin`) ao `ZapInbox`, guarda cada
   mensagem **uma vez**, nunca regride um status e dispara `on_reply` em
   `BackgroundTasks` com uma **sessão própria independente**.
4. **O teste** — entregas assinadas como o gateway assina, sem gateway de pé.

## Registrar o webhook no gateway

O registro é operação de admin do gateway, não do seu serviço. Um URL só
recebe os dois tipos de evento:

```bash
npm run webhook:set -- meu-bot https://meu-bot.test/webhooks/zap \
  --secret meu-segredo --events status,inbound
```

`--events` aceita `status` (o ciclo de entrega do que **este** consumidor
enviou), `inbound` (toda mensagem que chega) ou os dois. Sem a flag, o
default é só `status`.

!!! danger "Sem `--secret`, o gateway entrega sem assinatura"
    O gateway só assina quando o webhook tem `secret` — sem ele, faz o `POST`
    sem o header `x-zap-signature`. Por isso
    `make_zap_webhook_dependency` **se recusa a ser construída** sem um
    secret não vazio: com ela, entrega sem assinatura é sempre `401`.

## Passo 1 — A rota pronta

A rota pronta: um `POST`, a assinatura conferida, o corpo validado no modelo
certo, o despacho por evento e a resposta `200`.

```python title="zap_minimo.py" hl_lines="5 15"
from fastapi import FastAPI

from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZapInboundMessage,
    make_zap_webhook_router,
)

app: FastAPI = FastAPI()


async def on_message(message: ZapInboundMessage) -> None:
    """Mostra as mensagens que chegam.

    Args:
        message (ZapInboundMessage): A entrega com a assinatura já conferida e
            o corpo já validado.
    """
    print(f"{message.push_name}: {message.text}")


app.include_router(
    make_zap_webhook_router(secret="meu-segredo", on_inbound=on_message)
)
```

Três peças:

- **`make_zap_webhook_router(secret=..., on_inbound=...)`** monta a rota
  inteira e devolve um `APIRouter` como qualquer outro.
- **`on_message`** recebe a entrega já validada: `ZapInboundMessage` para
  `message.received`, `ZapStatusCallback` para os quatro eventos de status.
  O segundo vai em `on_status`.
- **A resposta** é `200` depois que o handler retorna, com o nome do evento de volta —
  `{"ok": true, "event": "message.received"}`, um
  [`ZapWebhookAckSchema`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/integrations-messaging-zap-router.md#tempest_fastapi_sdk.integrations.messaging.zap.router.ZapWebhookAckSchema).

Os parâmetros que a rota aceita:

| Parâmetro | Padrão | O que faz |
| --- | --- | --- |
| `secret` | — | O segredo registrado no gateway. Obrigatório sem `verify`, e nunca vazio. |
| `verify` | — | Uma dependência sua, para quando o segredo não basta: rotação, dois segredos, segredo vindo do seu settings. |
| `on_inbound` | `None` | Chamado com o `ZapInboundMessage` de `message.received`. |
| `on_status` | `None` | Chamado com o `ZapStatusCallback` de `message.sent`, `.delivered`, `.read` e `.failed`. |
| `path` | `"/webhooks/zap"` | Onde a rota entra. |
| `tags` | `["zap"]` | As tags no documento OpenAPI. |
| `include_in_schema` | `True` | `False` some com a rota do OpenAPI sem desmontá-la. |

!!! danger "Sem `secret` e sem `verify`, a rota não é construída"
    O gateway só assina quando o webhook foi registrado com `--secret` — sem
    ele, faz o `POST` sem o header `x-zap-signature`. A fábrica **levanta
    `ValueError`** nesse caso, em vez de montar uma rota que aceitaria
    qualquer `POST`. E entrega sem assinatura vira `401`, sempre.

!!! warning "Handler que levanta vira `500`, e o gateway reentrega"
    A rota pronta **não** engole a exceção do seu handler: ela sobe, a resposta
    vira `500`, e o gateway re-POSTa os mesmos bytes com backoff (3 tentativas
    por default). É o que você quer para uma falha passageira — banco fora,
    lock — e o que você **não** quer para um corpo que nunca vai passar:
    nesse caso trate dentro do handler e responda `200`. Evento sem handler, ou
    um evento que o gateway inventar depois, já é `200` com log em `debug`.

### Por baixo dos panos: a rota que a fábrica monta

???+ "A mesma rota, escrita à mão"

    Quando você precisa do envelope — ou quando a rota mora dentro do seu
    serviço, com controller e dependências próprias —, a rota manual
    é exatamente esta:

    ```python title="zap_manual.py" hl_lines="9 14"
    from fastapi import Depends, FastAPI

    from tempest_fastapi_sdk.integrations.messaging.zap import (
        ZapWebhookDelivery,
        make_zap_webhook_dependency,
    )

    app: FastAPI = FastAPI()
    verify_zap = make_zap_webhook_dependency(secret="meu-segredo")


    @app.post("/webhooks/zap", include_in_schema=False)
    async def receive_zap(
        delivery: ZapWebhookDelivery = Depends(verify_zap),
    ) -> dict[str, str]:
        """Recebe toda entrega do gateway e mostra as mensagens que chegam.

        Args:
            delivery (ZapWebhookDelivery): A entrega com a assinatura já
                conferida e o corpo já validado.

        Returns:
            dict[str, str]: Sempre ``200``, para o gateway não reentregar.
        """
        if delivery.inbound is not None:
            print(f"{delivery.inbound.push_name}: {delivery.inbound.text}")
        return {"status": "ok"}
    ```

    A diferença está no corpo: a fábrica despacha por `event` e responde sozinha,
    com o nome do evento de volta. A sua faz o que quiser depois de receber o
    `ZapWebhookDelivery` — e continua podendo usar `Depends(verify_zap)`, que é
    a mesma dependência que a fábrica monta para você.

### O que a dependência resolve por você

A assinatura usa o header `x-zap-signature`, HMAC-SHA256 em hex, prefixo
`sha256=`, calculado sobre o corpo **cru** antes de qualquer parse e
comparado com `hmac.compare_digest`. Os dois erros clássicos ficam
impossíveis: verificar sobre o JSON re-serializado (que muda espaço e ordem
de chave) e comparar com `==`. Header sem o prefixo `sha256=` também é `401`,
mesmo com o hex certo.

!!! tip "Responda 2xx para tudo que passou pela assinatura"
    O gateway trata qualquer resposta fora de 2xx como falha e reentrega com
    backoff, até `CALLBACK_MAX_ATTEMPTS` tentativas (3 por default). Um `422`
    para um evento novo não protege nada: só gera tentativas, e o gateway
    desiste da entrega no fim. Por isso a rota **não** falha com corpo que
    ela não reconhece — responde `200` com o nome do evento e registra em
    `debug` (veja o passo 2).

Para ver funcionando sem o gateway, assine o corpo com `sign_zap_webhook`
(HMAC-SHA256 do corpo cru, em hex, com prefixo `sha256=`) e mande pelo
`TestClient`. O corpo é o exemplo de entrada do README do gateway:

```python title="simular.py"
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZAP_WEBHOOK_SIGNATURE_HEADER,
)
from tempest_fastapi_sdk.testing.fakes import sign_zap_webhook
from zap_minimo import app

SECRET: str = "meu-segredo"
BODY: bytes = (
    '{"event":"message.received","messageId":"ABCD1234",'
    '"from":"5511999999999@s.whatsapp.net","chatKey":"5511999999999",'
    '"pushName":"Fulano","text":"Olá!","mediaType":null,"mediaUrl":null,'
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
$ python simular.py
Fulano: Olá!
200 {'ok': True, 'event': 'message.received'}
401 {'detail': 'Invalid zap-api webhook signature'}
```

## Passo 2 — Despachar por tipo com os enums

Cada valor que o gateway manda como string tem um enum no SDK. Todos são
`StrEnum`: o membro **é igual** à string do fio, então código que já compara
com `"audio"` continua funcionando — o enum só dá autocomplete, checagem de
tipo e um lugar para ler o que existe.

| Enum | Onde aparece | Valores |
| --- | --- | --- |
| `ZapWebhookEventEnum` | `delivery.event` | `MESSAGE_RECEIVED`, `MESSAGE_SENT`, `MESSAGE_DELIVERED`, `MESSAGE_READ`, `MESSAGE_FAILED` |
| `ZapInboundMediaTypeEnum` | `message.media_type` | `IMAGE`, `VIDEO`, `AUDIO`, `DOCUMENT`, `STICKER` (`None` é texto puro) |
| `ZapJidServerEnum` | `message.from_server` | `USER`, `LID`, `GROUP`, `BROADCAST`, `NEWSLETTER` e mais cinco do Baileys |
| `ZapOutboundKindEnum` | `callback.kind` | `TEXT`, `IMAGE`, `VIDEO`, `AUDIO`, `DOCUMENT`, `REACTION`, `STATUS` (nele, `callback.to` é `status@broadcast`) |
| `AcceptedResponseStatus` | `callback.status` | `SENT`, `DELIVERED`, `READ`, `FAILED` (mais `QUEUED` e `SENDING`, que nunca chegam no webhook) |

O passo 1 despachou por você; aqui a rota é sua de novo, porque o `event` é o
que decide o caminho e ele mora no `ZapWebhookDelivery` — a fábrica entrega ao
handler só o corpo (`ZapInboundMessage` ou `ZapStatusCallback`), já aberto no
modelo certo. Para usar a fábrica com estas funções, embrulhe cada uma num
handler `async def ... -> None` e passe-o em `on_inbound` / `on_status`: elas
são síncronas e devolvem `str`, e a fábrica faz `await` no handler.

```python title="zap_despacho.py" hl_lines="27 29 31 34 36 51 53"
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
verify_zap = make_zap_webhook_dependency(secret="meu-segredo")


def describe_inbound(message: ZapInboundMessage) -> str:
    """Decide o que fazer com uma mensagem recebida, só olhando enums.

    Args:
        message (ZapInboundMessage): A mensagem já validada.

    Returns:
        str: Um rótulo do caminho escolhido.
    """
    if message.from_server is ZapJidServerEnum.BROADCAST:
        return "ignorar: story de status"
    if message.from_server is ZapJidServerEnum.GROUP:
        return f"grupo: {message.text}"
    match message.media_type:
        case None:
            return f"texto: {message.text}"
        case ZapInboundMediaTypeEnum.AUDIO:
            return "áudio: transcrever"
        case ZapInboundMediaTypeEnum.IMAGE | ZapInboundMediaTypeEnum.VIDEO:
            return f"visual, legenda: {message.text}"
        case _:
            return f"arquivo: {message.media_type}"


def describe_status(callback: ZapStatusCallback) -> str:
    """Decide o que fazer com um status de envio, só olhando enums.

    Args:
        callback (ZapStatusCallback): O status já validado.

    Returns:
        str: Um rótulo do caminho escolhido.
    """
    if callback.status == AcceptedResponseStatus.FAILED:
        return f"falhou: {callback.error}"
    if callback.kind == ZapOutboundKindEnum.REACTION:
        return "reação entregue: nada a mostrar"
    return f"{callback.kind} agora está {callback.status}"


@app.post("/webhooks/zap", include_in_schema=False)
async def receive_zap(
    delivery: ZapWebhookDelivery = Depends(verify_zap),
) -> dict[str, str]:
    """Despacha cada entrega para o tratador do tipo dela.

    Args:
        delivery (ZapWebhookDelivery): A entrega verificada.

    Returns:
        dict[str, str]: O caminho escolhido, ou ``ignored`` para evento que
        o SDK não modela.
    """
    if delivery.inbound is not None:
        return {"handled": describe_inbound(delivery.inbound)}
    if delivery.status is not None:
        return {"handled": describe_status(delivery.status)}
    return {"handled": "ignored", "event": delivery.event_name}
```

Mandando uma entrega de cada tipo, assinadas como no passo 1:

```python title="simular_despacho.py"
import json
from typing import Any

from fastapi.testclient import TestClient

from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZAP_WEBHOOK_SIGNATURE_HEADER,
)
from tempest_fastapi_sdk.testing.fakes import sign_zap_webhook
from zap_despacho import app

SECRET: str = "meu-segredo"
WHEN: str = "2026-04-21T18:30:00.000Z"
DELIVERIES: list[dict[str, Any]] = [
    {
        "event": "message.received",
        "messageId": "M1",
        "text": "Olá!",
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
        "text": "bom dia",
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
$ python simular_despacho.py
message.received  200 {'handled': 'texto: Olá!'}
message.received  200 {'handled': 'áudio: transcrever'}
message.received  200 {'handled': 'grupo: bom dia'}
message.received  200 {'handled': 'ignorar: story de status'}
message.read      200 {'handled': 'text agora está read'}
message.failed    200 {'handled': 'falhou: number not on WhatsApp'}
message.edited    200 {'handled': 'ignored', 'event': 'message.edited'}
```

Vamos por partes.

### Qual corpo veio: `inbound`, `status` ou nenhum

O mesmo URL recebe `message.received` e `message.{sent,delivered,read,failed}`,
com formatos diferentes. A dependência já devolve o corpo validado no campo
certo:

| `delivery.event` | Corpo em |
| --- | --- |
| `ZapWebhookEventEnum.MESSAGE_RECEIVED` | `delivery.inbound` (`ZapInboundMessage`) |
| `MESSAGE_SENT`, `MESSAGE_DELIVERED`, `MESSAGE_READ`, `MESSAGE_FAILED` | `delivery.status` (`ZapStatusCallback`) |
| `None` | nenhum — logue `event_name` e `payload` e responda `200` |

`event` só vem preenchido quando o corpo correspondente validou, então
perguntar `delivery.inbound is not None` e `delivery.status is not None` é o
despacho completo — e é a forma que o type-checker entende, porque estreita o
`Optional` para você. `None` cobre um evento que esta versão do SDK não
conhece (o `message.edited` acima) e um evento conhecido cujo corpo não bate
com o modelo.

### `from_server`: que tipo de endereço escreveu

`from_` é o JID cru, `<usuário>@<servidor>`, e o servidor diz se é uma
pessoa (`s.whatsapp.net` ou `lid`), um grupo (`g.us`), uma story de status
(`status@broadcast`) ou um canal (`newsletter`). `message.from_server` lê
esse pedaço e devolve o membro de `ZapJidServerEnum` — `None` quando não há `@`
ou o servidor é desconhecido.

!!! warning "Filtre grupo, e não conte com o filtro do gateway"
    Por default o gateway só entrega conversa particular e grupo. Story de
    status, canal e lista de transmissão ficam de fora, a menos que o
    `PUBLISHED_CHAT_TYPES` dele os inclua (lido no código da `zap-api`). Um
    gateway anterior a esse filtro repassa tudo, e responder a uma story, ou
    guardá-la como conversa, quase nunca é o que você quer. Filtre por
    `from_server`.

### `is` para o envelope, `==` para o corpo

`ZapWebhookDelivery` é um dataclass, então `delivery.event` guarda o próprio
membro e `delivery.event is ZapWebhookEventEnum.MESSAGE_RECEIVED` funciona.
`from_server` também devolve o membro. Já dentro de `ZapInboundMessage` e
`ZapStatusCallback`, como em todo `BaseSchema`, os campos de enum guardam o
**valor** — compare com `==` (ou use `match`, que compara com `==`).

`callback.kind` é `str` de propósito, não `ZapOutboundKindEnum`: o gateway o
declara como `string`, e um tipo de envio que ele ganhar depois não pode
transformar o status de uma mensagem numa entrega `event=None`. Compare com
o enum mesmo assim — `callback.kind == ZapOutboundKindEnum.REACTION`.

## Passo 3 — `ZapInbox` pronto com `make_zap_inbox_router`

Até aqui a regra mora na rota. Num serviço de verdade, guardar cada mensagem uma
vez, nunca regredir um status e registrar cada envio uma vez por chave são as
mesmas regras para todo consumidor do gateway — o SDK entrega tudo isso em
`ZapInbox` e conecta o fluxo inteiro numa fábrica só:
[`make_zap_inbox_router`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/integrations-messaging-zap-router.md#tempest_fastapi_sdk.integrations.messaging.zap.router.make_zap_inbox_router).

| Peça | Trabalho aqui |
| --- | --- |
| **models** | duas tabelas, cada uma com um mixin: `ZapInboundMessageMixin` (`UNIQUE` em `message_id`) e `ZapDeliveryMixin` (`UNIQUE` em `outbound_id`) |
| **`make_zap_inbox_router`** | verifica o HMAC, chama `inbox.claim` em `message.received` e `inbox.track` em `message.{sent,delivered,read,failed}`, responde `200` com `ZapWebhookResponseSchema` e agenda `on_reply` em `BackgroundTasks` com uma **sessão nova independente** |
| **`on_reply` / `should_reply`** | a regra que é só sua — quando responder (default `is_replyable`) e qual mensagem enviar via `inbox.send_reply` |

O arquivo abaixo é completo e tipado. A rota responde `200` assim que o `claim`
commita na sessão do request (que fecha em `scope="function"` antes da resposta
sair), e o `on_reply` roda em seguida sobre um `ZapInbox` ligado a uma sessão
recém-aberta e fechada ao fim da task:

```python title="zap_servico.py"
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZapClient,
    ZapDeliveryMixin,
    ZapInboundMessage,
    ZapInboundMessageMixin,
    ZapInboundOutcomeEnum,
    ZapInbox,
    is_replyable,
    make_zap_inbox_router,
    zap_http_client,
)

db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")


class ZapMessageModel(ZapInboundMessageMixin, BaseModel):
    """Uma mensagem recebida, guardada uma vez só."""

    __tablename__ = "zap_messages"


class ZapDeliveryModel(ZapDeliveryMixin, BaseModel):
    """O último status conhecido de uma mensagem enviada."""

    __tablename__ = "zap_deliveries"


def get_zap_client(request: Request) -> ZapClient:
    """Devolve o cliente do gateway que o lifespan abriu.

    Args:
        request (Request): O request corrente.

    Returns:
        ZapClient: O cliente compartilhado pela aplicação.
    """
    client: ZapClient = request.app.state.zap
    return client


def allow_captionless(
    outcome: ZapInboundOutcomeEnum, message: ZapInboundMessage
) -> bool:
    """Aceita mensagens recém-guardadas, incluindo mídia sem legenda.

    Args:
        outcome (ZapInboundOutcomeEnum): Desfecho do ``claim``.
        message (ZapInboundMessage): A mensagem já validada.

    Returns:
        bool: ``True`` quando pode agendar ``on_reply``.
    """
    return is_replyable(outcome, message, require_text=False)


async def on_reply(
    message: ZapInboundMessage,
    inbox: ZapInbox[ZapMessageModel, ZapDeliveryModel],
) -> None:
    """Responde em background sobre a sessão independente aberta pelo router.

    Args:
        message (ZapInboundMessage): A mensagem recém-guardada.
        inbox (ZapInbox[ZapMessageModel, ZapDeliveryModel]): Inbox ligada à
            sessão de background.
    """
    if message.chat_key is not None:
        await inbox.send_reply(
            message.chat_key,
            message.message_id,
            "Recebemos, obrigado!",
        )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Cria as tabelas e abre o cliente do gateway junto com o serviço.

    Args:
        app (FastAPI): A aplicação.

    Yields:
        None: Enquanto o serviço está de pé.
    """
    await db.create_tables()
    async with zap_http_client(
        "http://127.0.0.1:3000",
        "<sua chave>",
    ) as http:
        app.state.zap = ZapClient(http)
        yield
    await db.disconnect()


app: FastAPI = FastAPI(lifespan=lifespan)
app.include_router(
    make_zap_inbox_router(
        session_factory=db.session_dependency,
        message_model=ZapMessageModel,
        delivery_model=ZapDeliveryModel,
        client_dependency=get_zap_client,
        secret="meu-segredo",
        on_reply=on_reply,
        should_reply=allow_captionless,
    )
)
```

!!! note "`create_tables()` aqui é atalho de demonstração"
    O exemplo cabe num arquivo só, então cria as tabelas direto no
    lifespan. Num serviço, o lifespan chama `sync_schema_async()` sobre as
    migrations do Alembic: `create_tables()` não acrescenta coluna em
    tabela que já existe. Veja
    [Migrations »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/migrations.md#3-sincronize-o-schema-no-lifespan).

Rodando uma sequência de entregas contra ele com `FakeZapClient`:

```python title="rodar_servico.py"
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.integrations.messaging.zap import (
    AcceptedResponseStatus,
    ZapInboundMediaTypeEnum,
)
from tempest_fastapi_sdk.testing.fakes import (
    FakeZapClient,
    make_zap_inbound,
    make_zap_status,
)
from test_zap_servico import post
from zap_servico import app, get_zap_client

fake_zap: FakeZapClient = FakeZapClient()
app.dependency_overrides[get_zap_client] = lambda: fake_zap

with TestClient(app) as client:
    for label, payload in [
        ("texto", make_zap_inbound(message_id="A1", text="Oi")),
        ("mesma entrega", make_zap_inbound(message_id="A1", text="Oi")),
        (
            "áudio",
            make_zap_inbound(
                message_id="A2",
                text=None,
                media_type=ZapInboundMediaTypeEnum.AUDIO,
                media_url="/message/A2/media",
            ),
        ),
        (
            "áudio perdido",
            make_zap_inbound(
                message_id="A3",
                chat_key=None,
                text=None,
                media_type=ZapInboundMediaTypeEnum.AUDIO,
            ),
        ),
        (
            "grupo",
            make_zap_inbound(
                message_id="A4",
                from_="120363000000000000@g.us",
                chat_key=None,
                text="bom dia",
            ),
        ),
        ("delivered", make_zap_status(id="out-1", status=AcceptedResponseStatus.DELIVERED)),
        ("sent atrasado", make_zap_status(id="out-1", status=AcceptedResponseStatus.SENT)),
        ("read", make_zap_status(id="out-1", status=AcceptedResponseStatus.READ)),
        ("evento novo", {"event": "message.edited", "messageId": "A1"}),
    ]:
        response = post(client, payload)
        print(f"{label:<14} {response.status_code} {response.json()}")
print("enviadas:", [item.idempotency_key for item in fake_zap.sent])
```

```console
$ python rodar_servico.py
texto          200 {'status': 'stored', 'event': 'message.received'}
mesma entrega  200 {'status': 'duplicate', 'event': 'message.received'}
áudio          200 {'status': 'stored', 'event': 'message.received'}
áudio perdido  200 {'status': 'media-lost', 'event': 'message.received'}
grupo          200 {'status': 'skipped', 'event': 'message.received'}
delivered      200 {'status': 'applied', 'event': 'message.delivered'}
sent atrasado  200 {'status': 'stale', 'event': 'message.sent'}
read           200 {'status': 'applied', 'event': 'message.read'}
evento novo    200 {'status': 'ignored', 'event': 'message.edited'}
enviadas: ['reply_A1', 'reply_A2']
```

`rodar_servico.py` usa `FakeZapClient`, `make_zap_inbound` e `make_zap_status`
do SDK junto com o `post` do passo 4. A segunda entrega também sai no log, como
`WARNING` do `BaseRepository` (`IntegrityError on ZapMessageModel.add: unique
violation; table=zap_messages; columns=message_id; ...`) — é o claim
funcionando, não um erro.

Agora cada peça.

### O que o `make_zap_inbox_router` garante em background

- **Sessão independente para `on_reply`.** A dependência de sessão do request é
  registrada via `session_provider_for(session_factory)` com `scope="function"`,
  então fecha assim que `receive_zap_inbox` devolve o `200`. A task em
  `BackgroundTasks` invoca o mesmo provider (respeitando `dependency_overrides`
  nos testes) para abrir uma sessão nova, cria um `ZapInbox` novo sobre ela e
  fecha a sessão no `finally`.
- **Exceção isolada com `message_id`.** O `200` já foi enviado ao gateway quando
  `on_reply` executa; qualquer exceção levantada ali é capturada e registrada
  com `logger.exception(..., extra={"message_id": message.message_id})` sem
  derrubar o servidor ASGI.
- **`session_factory` sem parâmetro obrigatório.** A sessão de background é
  aberta fora do resolvedor do FastAPI, com `session_factory()` sem
  argumentos. Por isso `make_zap_inbox_router` **recusa na construção**, com
  `ValueError` nomeando o parâmetro, uma fábrica como
  `get_session(request: Request)` (a mensagem diz `requires 'request'` e sugere
  `db.session_dependency`). Parâmetro com default e
  `*args`/`**kwargs` passam.
- **Fora do OpenAPI por padrão.** `include_in_schema` vem `False` para manter o
  webhook fora da documentação pública (passe `include_in_schema=True` e
  `docs_locale="pt-BR"` para expor). Use `make_zap_webhook_router` quando não
  precisar de banco nem `ZapInbox`, ou monte uma rota manual com
  `Depends(make_zap_webhook_dependency(...))` quando quiser um controller
  próprio no meio.

### O que o `ZapInbox` faz por você

**`claim`: idempotência por `messageId`.** As entregas passam pela fila
`callback_deliveries` do gateway, com retry: a mesma mensagem chega mais de
uma vez quando a sua resposta se perde, ou quando o gateway reinicia no meio
de um `POST`. O `UNIQUE` em `message_id` é o claim — o insert de quem chega
segundo bate nele e `claim` devolve `duplicate`. Não há `exists` antes do
insert: duas réplicas checando ao mesmo tempo veriam as duas "não existe" e
gravariam as duas. Um conflito cujo `message_id` **não** está guardado não é
duplicata (outra constraint da sua tabela recusou a linha) e sobe como
exceção. Veja [Idempotência](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/idempotency.md) para o mesmo raciocínio em
rotas suas.

**`claim`: só conversa de pessoa.** O padrão de `accepted_servers` é
`ZapJidServerEnum.USER` e `ZapJidServerEnum.LID`; grupo, broadcast e canal voltam
`skipped` sem gravar. Passe outro `frozenset` para aceitar mais.

**`claim` e `get_message_media`: mídia só pelo gateway.** O gateway baixa a
mídia quando a mensagem chega, e o WhatsApp não a serve de novo depois.
`claim` não baixa nada: grava o `media_type`, e quem precisar dos bytes chama
`inbox.get_message_media(message_id)` (atalho sobre
`client.get_message_media(message_id)`). Quando `media_type` vem preenchido e
`media_url` vem `None`, o download falhou ou passou de `MEDIA_MAX_BYTES`: a
linha é gravada e `claim` devolve `media-lost`.

**`track`: status fora de ordem, e antes do envio.** Cada entrega tem retry e
backoff próprios, então um `sent` cujo primeiro `POST` falhou pode chegar
depois do `delivered`. E o gateway protege a **própria** linha contra
regressão, mas manda o callback mesmo assim. `track` aplica o status só
quando `is_forward_transition(current, new)` diz que ele avança:

- a escada é `queued < sending < sent < delivered < read`;
- repetir o status atual, ou descer a escada, não avança;
- `failed` é terminal — nada o sobrescreve —, e só sobrescreve `queued`,
  `sending` e `sent`, porque `delivered` e `read` já provam que a mensagem
  chegou; o `error` do callback fica na coluna `error`.

A linha é chaveada pelo `id` do callback — a linha do outbox que o `202` do
envio devolveu — e é **criada** quando não existe: o gateway pode chamar de
volta antes do commit do envio, e responder `404` só gastaria as tentativas
dele.

**`send_text`: um registro por chave.** O envio grava a linha de entrega com
o `id` do `202` e a `idempotency_key`. Na reentrega, a mesma chave faz o
gateway responder `deduped=True`, e `send_text` acha a linha pela chave em
vez de criar outra. Se `track` já criou a linha a partir de um callback,
`send_text` só anexa a chave — e nunca desce o status. Um `202` que já vem
`failed` levanta `ZapSendFailedException` (`502`, `code="ZAP_SEND_FAILED"`)
sem gravar nada.

!!! note "O commit é do `BaseRepository`, não da sessão"
    `db.session_dependency` **não** commita no fim do request. Toda escrita
    do `ZapInbox` passa por `add` ou `update` do `BaseRepository`, que
    commitam. Mudar o atributo de uma linha e não chamar `update` parece
    funcionar no teste e não grava nada.

!!! tip "Por que `text` é `Text` e nulo"
    Mídia sem legenda chega sem `text`, e mensagem de WhatsApp não tem teto
    de 255 caracteres. O `ZapInboundMessageMixin` declara `text` como `Text`
    nulável. Uma coluna `String(255)` obrigatória recusa a mídia sem legenda
    em qualquer banco, e o texto longo no PostgreSQL — o SQLite ignora o
    tamanho declarado e guarda tudo, então o teste em memória não mostra.

### O seu serviço: a resposta e os schemas padrão

`is_replyable(outcome, message, *, require_text=True)` decide se a mensagem
pode receber resposta: exige `outcome` em `REPLYABLE_OUTCOMES` (`stored` ou
`media-lost`), `message.chat_key` preenchido e, por padrão, `message.text` não
vazio. Passe `require_text=False` para responder também a mídia sem legenda
(áudio, imagem). `send_reply(chat_key, message_id, text, *, key_prefix="reply_")`
cita o `message_id` (`reply_to=message_id`), monta
`idempotency_key=f"{key_prefix}{message_id}"` e recusa JID cru contendo `"@"`
(`@lid`, `@s.whatsapp.net`) com `ValueError` antes de chamar o gateway.

**`chatKey`, não `from`.** `from_` é o endereço cru, e a mesma pessoa pode
chegar por um número e depois por um LID — agrupar por `from_` parte uma
conversa em duas. `chat_key` são os dígitos do número, já resolvidos pelo
gateway a partir do LID; é também o `to` que `send_text` e `send_reply`
aceitam. Vem `None` para LID que o gateway não conseguiu mapear — aí `claim`
guarda e `is_replyable` devolve `False`.

**Schemas de resposta prontos.** Além de `ZapWebhookResponseSchema` (`status:
ZapWebhookOutcome`, `event: str | None = None`), o pacote entrega
`ZapInboundMessageResponseSchema` (espelho de `ZapInboundMessageMixin`) e
`ZapDeliveryResponseSchema` (espelho de `ZapDeliveryMixin`), prontos para
`model_validate(row)` em rotas de listagem ou consulta.

### Onde cada pedaço mora no seu serviço

O arquivo único é para o exemplo rodar. No layout de serviço Tempest, os
models vão para `src/db/models/zap.py`, `get_zap_client` para
`src/api/dependencies/services.py`, o handler `on_reply` para
`src/services/zap_bot.py` e o `make_zap_inbox_router(...)` é montado direto no
`src/server.py` (ou em `src/api/routers/webhooks.py`). Quando a rota precisar de
um controller próprio com mais passos síncronos, continue usando
`Depends(make_zap_webhook_dependency(...))` sobre o mesmo `ZapInbox`.

!!! note "Por que o `ZapClient` nasce no `lifespan`"
    Um `HTTPClient` fechado não reabre. Criado no nível do módulo, ele
    sobrevive a um `lifespan` só: o segundo `TestClient(app)` da suíte acha o
    cliente fechado e falha com `RuntimeError: Cannot send a request, as the
    client has been closed`. Criado dentro do `lifespan` com
    `zap_http_client(**settings.zap_http_kwargs())` sobre `ZapSettings`, cada
    subida da aplicação ganha o seu.

## Passo 4 — Testando sem o gateway

Use `FakeZapClient`, `sign_zap_webhook`, `make_zap_inbound` e `make_zap_status`
de `tempest_fastapi_sdk.testing.fakes` (re-exportados também em
`tempest_fastapi_sdk.testing`) no lugar de montar `httpx.MockTransport`, HMAC e
dicionários na mão. `FakeZapClient` é subclasse de `ZapClient`, deduplica por
`idempotency_key`, registra cada envio em `sent` e serve mídia de `media`. A
fixture abre o `TestClient` como context manager para o `lifespan` rodar e
sobrescreve `get_zap_client` por teste.

```python title="test_zap_servico.py"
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
from zap_servico import app, get_zap_client

SECRET: str = "meu-segredo"


def post(
    client: TestClient,
    payload: ZapInboundMessage | ZapStatusCallback | dict[str, Any],
    secret: str = SECRET,
) -> httpx.Response:
    """Assina e entrega um corpo, como o worker de callbacks do gateway.

    Args:
        client (TestClient): O cliente da aplicação.
        payload (ZapInboundMessage | ZapStatusCallback | dict[str, Any]): O corpo.
        secret (str): O secret usado na assinatura.

    Returns:
        httpx.Response: A resposta da rota.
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
    """Fornece um cliente falso limpo por teste.

    Returns:
        FakeZapClient: O cliente em memória.
    """
    return FakeZapClient()


@pytest.fixture
def client(fake_zap: FakeZapClient) -> Iterator[TestClient]:
    """Sobe a aplicação com o lifespan e injeta o ``FakeZapClient``.

    Args:
        fake_zap (FakeZapClient): Cliente em memória para este teste.

    Yields:
        TestClient: O cliente da aplicação.
    """
    app.dependency_overrides[get_zap_client] = lambda: fake_zap
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def test_wrong_secret_is_401(client: TestClient) -> None:
    """Entrega assinada com outro secret não entra."""
    response = post(client, make_zap_inbound(message_id="A1"), "outro")
    assert response.status_code == 401


def test_message_is_stored_once(
    client: TestClient, fake_zap: FakeZapClient
) -> None:
    """A reentrega vira ``duplicate`` e só envia uma resposta."""
    payload = make_zap_inbound(message_id="A2", text="Oi")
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
    """Mensagem de grupo não é guardada nem respondida."""
    payload = make_zap_inbound(
        message_id="A3",
        from_="120363000000000000@g.us",
        chat_key=None,
        text="bom dia",
    )
    assert post(client, payload).json() == {
        "status": "skipped",
        "event": "message.received",
    }
    assert fake_zap.sent == []


def test_lost_media(client: TestClient) -> None:
    """``mediaType`` sem ``mediaUrl`` é mídia perdida."""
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
    """Um ``delivered`` depois do ``read`` não regride o status."""
    assert post(
        client, make_zap_status(id="out-9", status=AcceptedResponseStatus.READ)
    ).json() == {"status": "applied", "event": "message.read"}
    assert post(
        client, make_zap_status(id="out-9", status=AcceptedResponseStatus.DELIVERED)
    ).json() == {"status": "stale", "event": "message.delivered"}


def test_unknown_event_is_200(client: TestClient) -> None:
    """Evento que o SDK não modela responde ``200``, para não gerar retry."""
    payload: dict[str, Any] = {"event": "message.edited", "messageId": "A2"}
    assert post(client, payload).json() == {
        "status": "ignored",
        "event": "message.edited",
    }
```

```console
$ pytest test_zap_servico.py -v
test_zap_servico.py::test_wrong_secret_is_401 PASSED
test_zap_servico.py::test_message_is_stored_once PASSED
test_zap_servico.py::test_group_is_skipped PASSED
test_zap_servico.py::test_lost_media PASSED
test_zap_servico.py::test_late_status_is_stale PASSED
test_zap_servico.py::test_unknown_event_is_200 PASSED
```

!!! check "Assinatura cruzada com o gateway"
    `sign_zap_webhook` produz exatamente o mesmo header que o `signPayload`
    do gateway (`src/utils/signature.ts`): a suíte do SDK fixa duas
    assinaturas geradas pelo **próprio** gateway e confere que elas passam
    (`tests/testing/test_fake_zap.py` e
    `tests/integrations/messaging/zap/test_webhooks.py`).

## Recapitulando

- Registre o webhook **com** `--secret`; sem ele o gateway não assina.
- `make_zap_webhook_dependency(secret=...)` verifica o HMAC sobre o corpo cru
  e devolve um `ZapWebhookDelivery`.
- Despache por `delivery.inbound` / `delivery.status`; o que não tem nenhum
  dos dois responde `200` e vai para o log.
- Compare com os enums — `ZapWebhookEventEnum`, `ZapInboundMediaTypeEnum`,
  `ZapJidServerEnum`, `ZapOutboundKindEnum`, `AcceptedResponseStatus` —, não com
  string solta; `is` no envelope e no `from_server`, `==` nos campos do corpo.
- Filtre por `from_server`: grupo chega sempre; story de status e canal, conforme o gateway.
- `ZapInbox` + `ZapInboundMessageMixin` / `ZapDeliveryMixin` trazem a
  idempotência por `UNIQUE` em `message_id` (entrada) e `outbound_id`
  (status e envio); `is_replyable` filtra respondíveis (`REPLYABLE_OUTCOMES`)
  e `send_reply` cita `message_id` com `idempotency_key=f"{key_prefix}{message_id}"`
  recusando JID cru com `@`.
- `ZapInboundMessageResponseSchema`, `ZapDeliveryResponseSchema` e
  `ZapWebhookResponseSchema` (`ZapWebhookOutcome`) entregam os schemas padrão
  para rotas de consulta e webhook.
- Agrupe e responda por `chat_key`; `None` é grupo ou LID sem número.
- Mídia só por `inbox.get_message_media`, e `media_url: None` com `media_type`
  significa perdida.
- `ZapInbox.track` aplica `is_forward_transition` antes de gravar qualquer
  status, e cria a linha do callback que chega antes do envio.
- `make_zap_inbox_router` junta `make_zap_webhook_dependency`, `ZapInbox.claim`,
  `ZapInbox.track` e `on_reply` em `BackgroundTasks` sobre uma sessão própria
  independente da sessão do request (fechada em `scope="function"`), logando
  falhas em background com `message_id` sem retornar `500`.
- Em testes, use `FakeZapClient`, `sign_zap_webhook`, `make_zap_inbound` e
  `make_zap_status` de `tempest_fastapi_sdk.testing.fakes` para exercitar
  `ZapInbox` e rotas de webhook sem gateway nem `httpx.MockTransport`.


# Central de notificações

O pedido foi enviado e o cliente precisa saber. Dizer isso uma vez deveria
bastar, mas o aviso tem vários destinos: a caixa de entrada do app, a aba que
está aberta agora, o celular, o e-mail. E quando alguém reclama que não
recebeu, você precisa descobrir o motivo.

O módulo `tempest_fastapi_sdk.notifications` cuida das duas pontas:

- você chama `notifier.notify(user_id, ...)` e ele guarda e entrega em todos os
  canais;
- cada tentativa vira uma linha no **registro de entrega**, inclusive a que
  nunca saiu.

!!! info "Sem extra"
    O módulo usa só o núcleo do SDK. Cada canal pede o extra do que ele
    embrulha: push precisa de `[webpush]` ou `[firebase]`, e-mail precisa de
    `[email]`.

## O exemplo inteiro

Copie para `main.py`. Ele usa SQLite, cria as tabelas sozinho e aceita o
usuário por header, para você ver funcionando antes de ligar na sua
autenticação.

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
        "Pedido enviado",
        f"O pedido {number} saiu para entrega.",
        kind="order",
        url=f"/orders/{number}",
    )
    return {"notification": sent}
```

Rode e experimente:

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
      "title": "Pedido enviado",
      "message": "O pedido 1024 saiu para entrega.",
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

Três peças fizeram isso:

- **`UserNotifier`** é o que o seu código chama. Ele não espera a entrega: ela
  roda em segundo plano, no mesmo processo.
- **`NotificationProcessor`** grava na caixa de entrada, **confirma** e só então
  entrega em cada canal. Um canal que quebra não derruba os outros nem apaga a
  notificação.
- **`make_notifications_router`** dá ao usuário a caixa dele: a página, o número
  de não lidas, marcar uma como lida e marcar todas.

!!! warning "Chame depois do commit"
    A entrega lê o banco em outra conexão. Se você notificar antes de confirmar
    o pedido e a transação falhar, o cliente recebe o aviso de um pedido que não
    existe.

!!! note "`notify` não levanta exceção"
    A notificação é consequência de algo que já aconteceu, e o pedido não pode
    falhar por causa dela. O erro vai para o log e `notify` devolve `None`. Para
    uma pessoa enviando à mão, use `strict=True`: aí o erro volta para ela.

## Mais canais

Aba, celular e e-mail usam o que o serviço já tem. Cada canal recebe a peça
pronta:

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

| Canal | O que chega | Detalhe |
| --- | --- | --- |
| `SSENotificationChannel` | evento `notification` na stream do usuário | publica no canal que o [`make_sse_router`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/sse.md) usa por padrão: o id do usuário |
| `PushNotificationChannel` | push em cada aparelho registrado | `data.url` nunca vai vazio: sem `url`, o clique abre `/` |
| `EmailNotificationChannel` | e-mail em texto puro | `url` relativa só vira link com `base_url`. `UserEmailNotificationChannel` é a versão que [só envia para e-mail confirmado](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow/verified-email.md) |

Para avisar só por alguns, passe `channels=["push"]`. Pedir um canal que o
serviço não tem não é erro: fica registrado como pulado.

### Seu próprio canal

Um canal é um nome, uma escolha e um método:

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

Pode deixar a exceção subir: a central registra a falha e segue com os outros
canais. O `name` tem no máximo 32 caracteres, o tamanho da coluna no registro.

## No idioma de quem lê

Quem envia não sabe o idioma de quem recebe, e um worker não tem
`Accept-Language`. Por isso, em vez do texto pronto, mande um **evento**. O
texto fica num catálogo, com as chaves `<evento>.title` e `<evento>.body`:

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

Faltou `number`? A notificação não sai e o log diz qual parâmetro falta. O
`{number}` cru nunca chega ao usuário. A conferência passa por **todos** os
idiomas antes de enviar, então um texto quebrado só em inglês aparece no seu
teste em português. Um evento com texto em algum idioma e sem texto no
`default_locale` também é recusado: quase sempre é o `default_locale` esquecido.

!!! tip "Evento sem texto é um sinal"
    `notify(user_id, event="cart.changed")`, sem texto no catálogo, não é algo
    para ler: é um aviso para a tela aberta se atualizar. Só os canais com
    `delivers_signals = True` recebem (o SSE), e ele não entra na caixa de
    entrada.

## Quem não quer receber

O usuário desliga promoções no celular e continua recebendo o pedido. A chave
é o `kind`, e quem responde é o seu serviço:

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

A caixa de entrada continua recebendo tudo; o opt-out vale para os canais. Se a
consulta falhar, o canal **não** envia e a falha fica registrada: mandar para
quem pode ter recusado é o erro pior.

## Por que não chegou?

Esta é a pergunta do suporte, e o registro de entrega responde. Cada linha tem
o canal, o resultado, o motivo e o que disparou:

| `outcome` | Significa | Onde olhar |
| --- | --- | --- |
| `delivered` | o canal aceitou | `message_id`, quando o provedor dá um |
| `failed` | o provedor recusou ou o canal quebrou | `error_code`, `status_code` |
| `pruned` | o provedor renegou o aparelho, que foi apagado | `status_code` |
| `skipped` | nada foi enviado | `error_code`: `NO_DEVICE`, `OPTED_OUT`, `NO_ADDRESS`, `EMAIL_UNVERIFIED`, `NO_TRANSPORT`, `CHANNEL_NOT_CONFIGURED`, `INTEGRATION_DISABLED` |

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

!!! note "O registro nunca atrapalha"
    Ele grava em conexão própria e não levanta exceção. Se a gravação falhar, o
    push sai mesmo assim e o erro vai para o log, sem o texto da notificação. O
    token do aparelho nunca é gravado: `target` traz só o aparelho mascarado.

### Só push, sem a central

Um serviço que já envia pelo [`DeviceService`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/push.md) ganha o registro sem
adotar o resto. Passe `delivery_log=` e diga de onde veio cada envio:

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
        PushPayloadSchema(title="Sua fatura vence amanhã", data={"url": "/bills"}),
        kind="billing",
        source={"job": "bill-reminder"},
    )
```

Sem `delivery_log`, o `DeviceService` se comporta como antes. O registro abre
uma segunda conexão enquanto a sessão da requisição ainda segura a dela: conte
com isso ao dimensionar o pool.

!!! warning "Envie depois do commit"
    O registro aponta para o usuário. Se a sua transação ainda segura a linha
    dele (`for_update=True`, ou a troca do e-mail), a gravação espera por ela, e
    ela espera pela gravação. O registro solta quem chamou depois de 5 segundos
    (`write_timeout=`) e grava assim que a linha for liberada, mas a requisição
    já perdeu esse tempo.

No desligamento, chame `await log.drain()` antes de desconectar o banco, para as
gravações que ainda esperam. O `notifier.drain()` já faz isso pela central.

### Chegou mesmo?

`delivered` diz que o canal aceitou, não que o cliente recebeu. Para saber, ligue a
**confirmação de recebimento**: a notificação leva uma URL assinada em
`data.ack_url`, e o app ou o service worker a chama ao receber.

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

Passe `ack_signer=signer` aos canais SSE e push e `ack_signer=signer, delivery_log=get_delivery_log` ao
`make_notifications_router` (instância ou provider — em testes, use `app.dependency_overrides[get_delivery_log]`).
No cliente, um `ack.js` para os dois lados:

```javascript
async function acknowledge(url) {
  for (const delay of [0, 1000, 5000]) {
    await new Promise((resolve) => setTimeout(resolve, delay));
    const answer = await fetch(url, { method: "POST" }).catch(() => null);
    if (answer?.ok || answer?.status === 403) return;
  }
}
```

=== "Página"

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

A primeira chamada grava `received_at`, que o `log.page` mostra; as seguintes também
dão `204` e não mudam o horário. URL alterada, vencida (7 dias, `ttl=`) ou de outro canal responde
`403`. A rota não pede login, porque o service worker não tem o token.

- **`404` pode ser cedo demais.** O registro é gravado depois que o canal termina, e
  o cliente pode ser mais rápido. Por isso o `acknowledge` tenta de novo.
- **Vários aparelhos recebem a mesma URL.** `received_at` diz que pelo menos um
  recebeu, e aparece em todas as linhas `delivered` do canal.
- **API em outra origem:** passe `url_prefix="https://api.example.com/api/notifications"`.
- **`CSRFMiddleware`** recusa a chamada. O `exclude_paths` casa por prefixo: liberar
  `/api/notifications/` libera também o `read`.
- **Log:** o do SDK esconde o `sig`; o [do uvicorn, não](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/websocket.md#log-do-uvicorn).

## Entregar em um worker

A entrega no próprio processo tem um limite: se ele morrer no meio, o que estava
em andamento se perde (o `drain()` no desligamento cobre o deploy normal). Quando
o serviço já tem um broker, troque só o despacho. As chamadas de `notify` não
mudam.

Primeiro, a fila. Ela precisa de **nova tentativa**: sem isso, o banco fora do ar
por um segundo custa a notificação. O exemplo é com RabbitMQ, em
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

A API publica, o worker consome:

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

Se a gravação na caixa falhar, `process` levanta, a mensagem espera 30 segundos
na fila de retry e volta. Depois de cinco tentativas ela vai para a
[dead letter](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/queue-tasks/events-reliability.md), onde dá para reenviar. Ela
guarda a mensagem inteira, com o texto que ia para a pessoa. Se isso é dado
sensível no seu serviço, passe `store_arguments=False` ao `DbDeadLetterSink`: fica
só o erro, e o reenvio deixa de ser possível.

!!! warning "Assine a `TOPOLOGY`, não o nome da fila"
    Com `@broker.on("notifications")` a mensagem que falha é rejeitada sem voltar
    para a fila, e o RabbitMQ a descarta. A notificação some.

### A mesma mensagem duas vezes

Broker nenhum promete entregar só uma vez. O item na caixa não duplica: o id
nasce em quem envia. Nos canais, depende do registro de entrega:

- **com ele**, um worker reserva a notificação enquanto entrega. Outro com a mesma
  mensagem espera, e no fim só completa os canais que faltaram;
- **sem ele**, a segunda passada não envia nada. Um sinal, que não é gravado, sai
  de novo.

A reserva expira, então um worker que morre no meio não trava a próxima
tentativa. Por isso cada canal tem um tempo máximo por notificação, 60 segundos
por padrão (`delivery_timeout=`): o que passa dele é cortado e registrado como
`failed`.

!!! warning "Duplicata ainda é possível"
    Se o worker morrer depois de enviar o push e antes de registrar, a nova
    tentativa envia de novo. Nenhum canal externo permite evitar isso.

### As abas abertas estão na API

O `SSEBroker()` sem Redis só alcança as abas presas **naquele processo**, e quem
entrega agora é o worker, que não tem nenhuma. O canal registra `delivered` e a
tela não recebe nada. Use o `SSEBroker(redis=...)` dos dois lados, com o mesmo
`channel_prefix`:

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

A API monta o broker do mesmo jeito e ainda roda a task que escuta o Redis, como
em [Multi-worker: bridge Redis](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/sse.md#multi-worker-bridge-redis-pronto-sem-codigo-extra).

### O mesmo catálogo dos dois lados

A API confere o texto antes de enviar e o worker escreve o texto na hora de
entregar. Num deploy gradual, o worker antigo pode ainda não conhecer o evento.
Nesse caso `process` levanta e a mensagem volta para a fila, até chegar num worker
que já tem o texto. Passe `texts=` também ao `UserNotifier` da API: sem ele, a API
não sabe dizer se o evento tinha texto, e o worker trata o evento como sinal.

## A migração

São duas tabelas. `tempest db revision -m "notifications"` gera a partir dos seus
models o equivalente a isto:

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

Com `track_receipts=True`, a tabela de entregas ganha mais uma coluna. Numa que já
existe, é `op.add_column("notification_deliveries", sa.Column("received_at",
UtcDateTime(timezone=True), nullable=True))`.

!!! tip "Chave inteira, e classe escrita à mão"
    Com `id` inteiro, passe `user_id_type=int` nas duas fábricas: a coluna sai `BigInteger` e o resto do módulo aceita os dois.
    Numa classe sua, herde de `BaseUUIDNotificationModel` ou `BaseIntNotificationModel` (e de `BaseUUIDNotificationDeliveryModel` ou `BaseIntNotificationDeliveryModel`): com a base que aceita os dois, o pyright e o Pyrefly acusam `user_id: Mapped[UUID]`.

## Recap

- `notifier.notify(user_id, título, texto)` guarda na caixa e entrega em todos os
  canais, sem esperar e sem levantar exceção.
- Mande um `event` em vez do texto, e cada pessoa lê no idioma dela.
- `kind` é a unidade do opt-out; o registro de entrega responde por que não
  chegou e, com `ack_signer=`, se chegou mesmo.
- Sem broker funciona; com broker, troque o despacho e nada mais.

Referência completa em
[`tempest_fastapi_sdk.notifications`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/realtime-messaging/notifications.md).

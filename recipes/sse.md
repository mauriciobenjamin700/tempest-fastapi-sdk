# Server-Sent Events (SSE)

SSE empurra dados do servidor pro navegador por **uma conexão HTTP de
longa duração**, sem polling. É o caminho mais simples pra "tempo real
unidirecional": feed de notificações, barra de progresso, ticker de
preço, logs ao vivo.

!!! info "SSE vs WebSocket vs Web Push"
    - **SSE** — servidor → cliente, só texto, reconecta sozinho, roda
      sobre HTTP comum. Use quando o cliente só **recebe**.
    - **WebSocket** — bidirecional, binário, mais complexo. Use quando o
      cliente também **envia** com frequência. Veja [WebSocket](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/websocket.md).
    - **Web Push** — chega com a **página fechada** (Service Worker). Veja
      [Web Push](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/webpush.md).

O SDK traz três peças: `EventStream` (fila async em memória que alimenta
uma conexão), `ServerSentEvent` (codifica um frame no formato do spec) e
`sse_response` (embrulha o stream num `StreamingResponse` com os headers
certos — `Cache-Control: no-cache`, `Connection: keep-alive`,
`X-Accel-Buffering: no` pra desligar o buffer do nginx; header seu com o mesmo nome, em qualquer caixa, é substituído, não sai junto).
No dia a dia você chama os atalhos `EventStream.response(...)` / `SSEBroker.response(channel)`,
que já embrulham com o `sse_response` por baixo; use o `sse_response` cru só quando quiser controlar o gerador na mão.

!!! info "Precisa instalar algo? SSE é nativo"
    `EventStream`, `ServerSentEvent`, `sse_response` e o `SSEBroker` em memória
    fazem parte do **core** — não têm extra próprio, já vêm com
    `tempest-fastapi-sdk` (dependem só de `starlette`, que o FastAPI já traz).
    Não existe extra `[sse]`. Só o **bridge Redis** (multi-worker) pede o extra
    `[cache]` — `uv add "tempest-fastapi-sdk[cache]"`, que traz o `redis`. A
    auth por cookie/query usa `JWTUtils`, do extra `[auth]`.

!!! tip "Novidades da v0.91"
    - **Backpressure** — a fila do `EventStream` agora é **limitada**
      (`max_queue`, default `1000`): cliente lento não faz a memória
      crescer sem limite. A política `overflow` decide o que cai. Veja
      [Backpressure](#backpressure-fila-limitada).
    - **Lifecycle sem boilerplate** — `sse_response(..., on_disconnect=)`,
      `EventStream.response(...)` e `SSEBroker.response(channel)` fecham o
      produtor / desregistram o canal sozinhos quando o cliente cai.
    - **Auth pra `EventSource`** — o `EventSource` não manda header; o
      `sse_router` resolve com um ticket de stream. Veja
      [Autenticação](#autenticacao).

## Um endpoint SSE

Crie um `EventStream` por requisição, publique de um produtor, e ligue o
ciclo de vida do produtor à conexão do cliente — se o cliente cai, o
produtor para.

```python
# src/api/routers/events.py
import asyncio

from fastapi import APIRouter
from starlette.responses import StreamingResponse

from tempest_fastapi_sdk.sse import EventStream

router = APIRouter()


@router.get("/events")
async def events() -> StreamingResponse:
    """Emite 3 frames SSE e fecha o stream."""
    stream = EventStream(heartbeat_seconds=15.0)

    async def producer() -> None:
        try:
            for n in range(1, 4):
                await stream.publish({"n": n}, event="counter", id=str(n))
                await asyncio.sleep(1)
        finally:
            await stream.close()

    task = asyncio.create_task(producer())

    # on_disconnect roda quando o cliente cai OU o stream termina:
    # é onde você cancela o produtor pra não vazar.
    return stream.response(on_disconnect=task.cancel)
```

!!! warning "Sempre amarre o produtor à conexão"
    Stream SSE é longo. Se o cliente desconecta no meio, você não quer o
    produtor rodando pra sempre. Passe `on_disconnect=` pro
    `EventStream.response` (ou pro `sse_response`) — ele roda uma vez, quando a resposta termina,
    mesmo sem frame lido, caso que um `finally` no seu gerador não cobre.

Suba a API e veja os frames crus no terminal — `curl -N` desliga o buffer
e imprime cada frame assim que chega:

```bash
curl -N http://127.0.0.1:8000/events
```

```text
event: counter
id: 1
data: {"n": 1}

event: counter
id: 2
data: {"n": 2}

event: counter
id: 3
data: {"n": 3}
```

Repare no formato do spec: cada frame é um bloco de linhas `campo: valor`
(`event`, `id`, depois `data`), e a **linha em branco** (`\n\n`) separa um
frame do próximo. Como você passou um dict, o `data` saiu JSON-serializado
sozinho.

??? note "Antes da v0.91: `try/finally` na mão"
    Até a v0.90 você embrulhava o `stream()` num gerador externo só pra
    ter o `finally`. `on_disconnect=` substitui esse boilerplate:

    ```python
    from collections.abc import AsyncIterator
    from tempest_fastapi_sdk.sse import sse_response

    async def lifecycle_aware() -> AsyncIterator[bytes]:
        try:
            async for chunk in stream.stream():
                yield chunk
        finally:
            task.cancel()

    return sse_response(lifecycle_aware())
    ```

## Anatomia de um evento

`publish()` aceita os quatro campos do spec:

```python
import asyncio

from tempest_fastapi_sdk.sse import EventStream

stream = EventStream()


async def main() -> None:
    """Run this example."""
    await stream.publish(
        {"orderId": "abc", "status": "paid"},  # data: vira JSON automático
        event="order_update",                  # event: nome do listener no front
        id="42",                               # id: vira Last-Event-ID (resume)
        retry=3000,                            # retry: dica de reconexão (ms)
    )


asyncio.run(main())
```

| Campo | Pro quê serve |
| --- | --- |
| `data` | Payload. String/bytes vão crus; qualquer objeto vira JSON. Multilinha sai uma linha `data:` por linha (quebra só em CRLF, CR e LF). |
| `event` | Nome do evento — o front escuta com `addEventListener(name)`. Sem isso, cai no `"message"`. **CR ou LF levanta `ValueError`** no `publish()`: injetaria campos no frame (um `data:` forjado, o frame roteado pra outro listener). Até a 0.386.0 não havia checagem — limpe entrada do usuário ([#1051](https://github.com/mauriciobenjamin700/tempest-fastapi-sdk/issues/1051)). |
| `id` | Vira `Last-Event-ID`; o navegador reenvia no reconnect pra você retomar. CR, LF ou NUL levanta `ValueError`, pelo mesmo motivo. |
| `retry` | Atraso de reconexão sugerido (ms). `int` não negativo; outro valor levanta `ValueError`. |

O tipo do `data` é o alias exportado **`SSEData`**
(`str | bytes | Mapping | Sequence | int | float | bool | None`) — as formas de
valor JSON, mais `str`/`bytes` crus. Pra mandar um objeto que só serializa via
`str()` (ex.: um `UUID` solto), embrulhe em `str(...)` ou num dict antes.

`heartbeat_seconds` emite um batimento quando o stream fica ocioso, pra
load-balancers não cortarem a conexão. Por default o batimento é um
**comentário** SSE (`: keepalive`), **invisível** ao `EventSource`: não
dispara listener nenhum, só mantém o socket vivo. `None` desliga o heartbeat.

!!! note "Frame de controle não leva linha `data:`"
    Frame sem payload e sem `event` — só `comment`, `id` ou `retry` — sai do
    encoder **sem** linha `data:`. Isso importa porque `data:` vazio não é
    inerte: o parser do navegador guarda o valor vazio mais um line feed, o
    passo de despacho tira o feed e entrega `""` como um evento `message`.
    Medido no Chromium: três frames `: keepalive\ndata: \n\n` disparam
    `onmessage` três vezes com `data === ""`; três frames `: keepalive\n\n`
    disparam zero. Frame que **nomeia** um `event` mantém a linha mesmo com
    corpo vazio, porque aí o despacho é a intenção.

    Corrigido na **0.288.0** ([#270](https://github.com/mauriciobenjamin700/tempest-fastapi-sdk/issues/270)).
    Em versão anterior, o workaround do lado do cliente é escutar por nome
    (`addEventListener`) e descartar o nome default `message`.

### Batimento visível: `heartbeat_event`

Comentário mantém o TCP vivo, que é o propósito — mas um cliente que usa o
batimento como **prova de conexão viva** (pra reconectar, acender indicador
de status, armar watchdog) não tem o que escutar. `heartbeat_event` troca o
frame:

```python
from tempest_fastapi_sdk.sse import EventStream, ServerSentEvent

stream: EventStream = EventStream(
    heartbeat_seconds=15.0,
    heartbeat_event=ServerSentEvent(
        data={"id": None, "type": "PING", "message": "ping"},
        event="ping",
    ),
)
```

Agora cada 15s de ociosidade põe no fio um evento `ping` que o
`addEventListener("ping", ...)` recebe como qualquer outro.

Precisa carimbar algo que muda a cada batida — timestamp, contador, tamanho
de fila? Passe um callable, resolvido **por batimento**:

```python
from datetime import UTC, datetime

from tempest_fastapi_sdk.sse import EventStream, ServerSentEvent


def ping() -> ServerSentEvent:
    """Build a fresh heartbeat frame carrying the current time.

    Returns:
        ServerSentEvent: The frame this beat puts on the wire.
    """
    return ServerSentEvent(
        data={"type": "PING", "at": datetime.now(UTC).isoformat()},
        event="ping",
    )


stream: EventStream = EventStream(heartbeat_seconds=15.0, heartbeat_event=ping)
```

!!! note "As duas escolhas são separadas, e era esse o problema"
    Antes, `heartbeat_seconds` decidia **as duas coisas**: ligar o batimento e
    o que ele põe no fio. Quem queria um `ping` visível tinha que desligar o
    heartbeat e reimplementá-lo por fora — um loop periódico publicando em
    cada canal aberto, ou seja, infraestrutura genérica de volta pra dentro do
    serviço. Agora `heartbeat_seconds` decide **quando** e `heartbeat_event`
    decide **o quê**.

    `SSEBroker(heartbeat_event=...)` repassa para todo stream que abrir, que é
    o único jeito de configurar isso num serviço que usa broker: `register`
    constrói o `EventStream` por dentro, então nem subclasse entra no caminho.

## Backpressure (fila limitada)

Se um cliente **para de ler** (aba em segundo plano, rede ruim) mas o
produtor continua publicando, a fila do `EventStream` cresceria pra
sempre — vazamento de memória clássico. Por isso a fila é **limitada**:
`max_queue` (default `1000`) e uma política `overflow` que decide o que
fazer quando enche.

```python
from tempest_fastapi_sdk.sse import EventStream

# Ticker ao vivo: frame velho não vale nada -> descarta o mais antigo.
stream = EventStream(max_queue=500, overflow="drop_oldest")
```

| `overflow` | Quando a fila enche | Use quando |
| --- | --- | --- |
| `"drop_oldest"` (default) | Evicta o evento mais **antigo** | Dados vivos: ticker, progresso, telemetria — só o estado recente importa. |
| `"drop_newest"` | Descarta o evento que **chegou** | O começo do fluxo importa mais que o fim. |
| `"block"` | Segura o `publish()` até abrir vaga | Produtor dedicado a **uma** conexão e perder evento é inaceitável. |

!!! warning "`block` num `EventStream` seu segura o produtor"
    Com `overflow="block"`, um cliente lento **segura** o `publish()`. No
    `SSEBroker` isso tem teto: `publish_timeout` (default `5.0` s) derruba o
    stream que não drena, sem travar os outros (veja abaixo).

`close()` **nunca** espera a fila, em política nenhuma, e não descarta nada já enfileirado: quem lê recebe tudo e o stream termina
(até a 0.386.0, em `block` com fila cheia e cliente parado, ele travava pra sempre). `stream.dropped_events` conta quantos eventos caíram por
overflow, pra você jogar em métrica/log:

```python
import logging

from tempest_fastapi_sdk.sse import EventStream

logger = logging.getLogger(__name__)

stream = EventStream()


if stream.dropped_events:
    logger.warning("SSE lento: %d eventos descartados", stream.dropped_events)
```

!!! tip "Voltar ao comportamento antigo"
    `max_queue=0` desliga o limite (fila ilimitada, igual pré-0.91). Só
    faça isso se você tiver certeza de que o produtor para junto com a
    conexão.

## Broadcast pra vários clientes (`SSEBroker`)

`EventStream` é **uma** conexão. Pra mandar o mesmo evento pra todos os
clientes de um canal (ex.: os devices de um usuário, ou um tópico), o SDK
traz o `SSEBroker` — registro de streams por canal + fan-out. O canal é
uma string qualquer (id de usuário, slug de sala...).

São **três passos**: criar o broker uma vez, guardar essa instância no app
(pra todo mundo usar a mesma), e injetar nos endpoints.

#### Passo 1 — criar o broker e a fiação

O `SSEBroker()` é um **singleton do processo**: todos os canais e streams
abertos vivem dentro dele. Por isso precisa ser **um só**, compartilhado pela
app inteira — se cada requisição criasse o seu, um `publish` num broker não
alcançaria os streams presos em outro.

```python
# src/api/dependencies/resources.py
from fastapi import FastAPI, Request

from tempest_fastapi_sdk.sse import SSEBroker

broker = SSEBroker()


def register_broker(app: FastAPI) -> None:
    """Store the singleton broker on app.state (call it in create_app)."""
    app.state.broker = broker


def get_broker(request: Request) -> SSEBroker:
    """Return the shared broker from app.state for use in Depends()."""
    return request.app.state.broker
```

O que cada parte faz:

- `broker = SSEBroker()` — cria o broker no **import** do módulo. Como o módulo
  é importado uma vez, esse é o mesmo objeto pra qualquer um que o use.
- `register_broker(app)` — pendura o broker em `app.state.broker`. Você chama
  isso **uma vez** ao montar a app (dentro do `create_app` ou do lifespan):
  `register_broker(app)`.
- `get_broker(request)` — devolve `request.app.state.broker`. É o que os
  endpoints recebem via `Depends(get_broker)`, garantindo que todos falam com
  a **mesma** instância.

#### Passo 2 — o endpoint de inscrição

O cliente abre `GET /feed`; o endpoint o inscreve no canal do próprio usuário
e devolve o stream. Uma linha resolve tudo: `broker.response(canal)`.

```python
# src/api/routers/feed.py
from uuid import UUID

from fastapi import APIRouter, Depends
from starlette.responses import StreamingResponse

from tempest_fastapi_sdk.sse import SSEBroker

from src.api.dependencies.auth import get_current_user_id
from src.api.dependencies.resources import get_broker

router = APIRouter()


@router.get("/feed")
async def feed(
    user_id: UUID = Depends(get_current_user_id),
    broker: SSEBroker = Depends(get_broker),
) -> StreamingResponse:
    """Subscribe the caller to their own user channel and stream it."""
    return broker.response(str(user_id))
```

Passo a passo do que acontece a cada `GET /feed`:

1. `Depends(get_current_user_id)` resolve **quem** é o cliente. O id dele vira o
   nome do canal — cada usuário tem o seu, isolado dos outros.
2. `Depends(get_broker)` entrega o broker compartilhado (o do Passo 1).
3. `broker.response(str(user_id))` faz **três coisas numa chamada só**:
     - **register** — cria um `EventStream` novo e o inscreve no canal `user_id`;
     - **stream** — devolve um `StreamingResponse` com os headers de SSE já
       prontos (o cliente começa a receber);
     - **unregister** — liga um `on_disconnect` que remove esse stream do canal
       quando o cliente cai.

!!! tip "Por que `broker.response()` não vaza stream"
    Os três passos (register → stream → unregister) ficam amarrados numa chamada. O `unregister` roda uma vez, quando a resposta
    termina, mesmo sem frame lido, então não tem `try/finally` pra você esquecer: cada cliente que sai limpa o próprio registro.
    E `SSEBroker(max_queue=..., overflow=...)` aplica a mesma política de backpressure (veja acima) a todo stream que o broker abre. Em
    `block`, o broker enche os streams em paralelo e, se um não abre vaga em `publish_timeout` segundos (default `5.0`; `None` desliga), ele
    sai do canal e é encerrado: a fila dele é descartada (conta em `dropped_events`) e o stream termina, o que pela spec faz um
    `EventSource` reconectar (mandando `Last-Event-ID` quando os eventos têm `id`), em vez de perder evento calado ou travar o `publish()`
    de todo mundo.

### Aviso global: `broadcast()`

`publish(canal, ...)` resolve um canal para N conexões. O eixo ortogonal —
**um evento para N canais** — é `broadcast()`:

```python
from tempest_fastapi_sdk.sse import SSEBroker


async def avisar_manutencao(broker: SSEBroker) -> None:
    """Warn every connected client, whichever channel they are on.

    Args:
        broker (SSEBroker): The process-wide broker.
    """
    await broker.broadcast(
        {"type": "MAINTENANCE", "message": "Manutenção em 5 minutos."},
        event="notice",
    )
```

Mesmos parâmetros do `publish`, sem o canal. Em processo único, ele varre os
canais locais e entrega em cada um. Com Redis, publica no canal reservado
`__broadcast__` — que o `PSUBSCRIBE {prefixo}:*` de todo worker **já
alcança**, sem subscrição nova — e o `run()` de cada worker refana para todos
os streams locais dele.

Um stream inscrito em mais de um canal recebe o evento **uma vez**: o fan-out
é sobre o conjunto de streams, não sobre a lista de canais.

!!! warning "`__broadcast__` é nome reservado"
    `register("__broadcast__")` e `publish("__broadcast__", ...)` levantam
    `ValueError`. O nome é como o lado receptor decide entre entregar a um
    canal ou a todos; um stream inscrito nele deixaria essa decisão ambígua.
    A constante é `BROADCAST_CHANNEL`, em `tempest_fastapi_sdk.sse`.

E para métrica de "quantos estão conectados agora", `local_channels()` lista
os canais com pelo menos um stream aberto **neste** worker — a contraparte do
`local_subscribers(canal)`, sem precisar tocar em `_channels`:

```python
from tempest_fastapi_sdk.sse import SSEBroker


def conectados(broker: SSEBroker) -> dict[str, int]:
    """Count the live streams per channel on this worker.

    Args:
        broker (SSEBroker): The process-wide broker.

    Returns:
        dict[str, int]: Channel name to local subscriber count.
    """
    return {
        canal: broker.local_subscribers(canal) for canal in broker.local_channels()
    }
```

### Disparando do domínio (controller)

O Passo 2 mostrou o lado da **inscrição** (o cliente entra num canal). Falta o
lado da **publicação** — o *broadcast* propriamente dito.

**O que "broadcast" quer dizer aqui:** o broker guarda, por canal, a lista de
streams inscritos. Quando você chama `broker.publish("<canal>", ...)`, ele
percorre **todos** os streams daquele canal e entrega o mesmo evento a cada um.
Um `publish` → N clientes. Se o canal é o id de um usuário e ele está com duas
abas abertas, as duas recebem; se não há ninguém inscrito, o `publish` não faz
nada (não dá erro).

Quem dispara o `publish` é o **controller**, quando um evento de negócio
acontece (pedido criado, pagamento confirmado, mensagem nova). Ele orquestra o
service (regra de negócio) e o broker (notificação ao vivo), e usa como canal o
id do usuário que deve ser avisado.

```python
# src/controllers/order.py
from tempest_fastapi_sdk.sse import SSEBroker

from src.schemas import OrderCreateSchema, OrderResponseSchema
from src.services import OrderService


class OrderController:
    """Orchestrates order creation and the live seller notification."""

    def __init__(self, order_service: OrderService, broker: SSEBroker) -> None:
        """Wire the order service and the SSE broker.

        Args:
            order_service (OrderService): Order business logic.
            broker (SSEBroker): Fan-out broker for live notifications.
        """
        self.order_service = order_service
        self.broker = broker

    async def create_order(self, data: OrderCreateSchema) -> OrderResponseSchema:
        """Create an order and notify the seller in real time.

        Args:
            data (OrderCreateSchema): The order creation payload.

        Returns:
            The created order.
        """
        order = await self.order_service.create(data)
        await self.broker.publish(
            str(order.seller_id),   # canal = id de quem recebe a notificação
            {"order_id": str(order.id), "total": str(order.total)},
            event="order_created",
            id=str(order.id),
        )
        return order
```

O coração é a chamada `broker.publish(...)`, campo por campo:

- **1º argumento (`str(order.seller_id)`)** — o **canal**. Manda o evento pra
  todos os streams inscritos nesse id (aqui, os devices do vendedor). É por isso
  que o endpoint de inscrição usa o id do usuário como canal: os dois lados
  precisam combinar na mesma string.
- **2º argumento (o dict)** — o **payload** (`data` do SSE). Objeto não-string
  vira JSON automático (viu em [Anatomia](#anatomia-de-um-evento)).
- **`event="order_created"`** — o **nome** do evento; o front escuta com
  `addEventListener("order_created", ...)`.
- **`id=str(order.id)`** — vira `Last-Event-ID`, pro cliente retomar do ponto
  certo se reconectar.

Repare que o controller **não** toca em `EventStream` nem em resposta HTTP: ele
só entrega o evento ao broker, que cuida do fan-out. Publicar é fire-and-forget.

O provider monta o controller com o service e o broker injetados — o mesmo
`get_broker` do Passo 1:

```python
# src/api/dependencies/controllers.py
from fastapi import Depends

from tempest_fastapi_sdk.sse import SSEBroker

from src.api.dependencies.resources import get_broker
from src.api.dependencies.services import get_order_service
from src.controllers import OrderController
from src.services import OrderService


def get_order_controller(
    order_service: OrderService = Depends(get_order_service),
    broker: SSEBroker = Depends(get_broker),
) -> OrderController:
    """Build an OrderController with its service and the SSE broker."""
    return OrderController(order_service, broker)
```

O router só recebe o controller por `Depends` e delega — nada de regra de
negócio nem `publish` solto na rota:

```python
# src/api/routers/orders.py
from fastapi import APIRouter, Depends

from src.api.dependencies.controllers import get_order_controller
from src.controllers import OrderController
from src.schemas import OrderCreateSchema, OrderResponseSchema

router = APIRouter()


@router.post("/orders")
async def create_order(
    data: OrderCreateSchema,
    controller: OrderController = Depends(get_order_controller),
) -> OrderResponseSchema:
    """Create an order; the seller gets a live SSE notification."""
    return await controller.create_order(data)
```

O vendedor que estiver com o `GET /feed` aberto recebe na hora:

```text
event: order_created
id: 9f3a...
data: {"order_id": "9f3a...", "total": "149.90"}
```

!!! tip "Publicar de fora do request (fila, task, webhook)"
    `broker.publish` é só uma coroutine — chame de qualquer lugar que tenha o
    broker: um consumer FastStream, uma task TaskIQ, um webhook. Ele só alcança
    quem está **conectado no momento** (o registro do canal some na desconexão);
    pra notificação **durável**, persista no banco e trate o SSE como a camada
    ao vivo por cima. Em multi-worker (Redis), o `publish` chega ao worker onde
    o cliente está preso — veja abaixo.

### Multi-worker: bridge Redis (pronto, sem código extra)

O `SSEBroker` em memória vive em **um** worker — com `--workers N`, um
`publish` só alcança os clientes presos naquele processo. Dê um client Redis ao
broker e o **mesmo `broker`** passa a publicar via Redis `PUBLISH`; uma task de
fundo (`run()`) faz `PSUBSCRIBE` e repassa pros streams locais de **cada**
worker. Mesmo call site, agora horizontal.

Use o **`AsyncRedisManager`** do SDK (extra `[cache]`) pra abrir a conexão — é o
mesmo client gerenciado (connect/disconnect/health-check) que cache, sessões e
feature flags usam; nada de `redis.asyncio` cru:

```python
# src/api/app.py
import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.sse import SSEBroker
from tempest_fastapi_sdk.cache import AsyncRedisManager

from src.core.settings import settings

cache = AsyncRedisManager(**settings.redis_kwargs())


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Connect Redis, wire the cross-worker broker, run its fan-out loop."""
    await cache.connect()
    broker = SSEBroker(redis=cache.client, channel_prefix="orders-api:sse")
    app.state.broker = broker
    task = asyncio.create_task(broker.run())
    try:
        yield
    finally:
        task.cancel()
        await broker.aclose()
        await cache.disconnect()


app = FastAPI(lifespan=lifespan)
# broker.publish(...) em qualquer worker -> chega em TODOS os workers
```

O que cada parte faz:

- `AsyncRedisManager(**settings.redis_kwargs())` — o client Redis gerenciado do
  SDK. O `redis_kwargs()` vem do mixin `RedisSettings` (URL + `decode_responses`).
- `await cache.connect()` **primeiro** — antes disso, `cache.client` levanta
  `RuntimeError`. Por isso o broker é montado **dentro do lifespan**, não no
  import do módulo.
- `SSEBroker(redis=cache.client, ...)` — `cache.client` é o `redis.asyncio.Redis`
  cru por baixo; o broker usa ele pra `PUBLISH`/`PSUBSCRIBE`.
- `channel_prefix="orders-api:sse"` — o namespace do serviço no Redis. Pub/sub
  é **global na instância**: ignora o índice de DB (`SELECT`), então dois
  serviços no mesmo Redis, mesmo em DBs diferentes, com o mesmo prefixo assinam
  o mesmo padrão `<prefixo>:*` e recebem os `publish`/`broadcast` um do outro.
  Dê a cada serviço um prefixo próprio. Prefixo aninhado (`app` ao lado de
  `app:chat`) é seguro desde a 0.340.0: o padrão `app:*` ainda recebe as
  mensagens de `app:chat`, mas cada envelope leva o prefixo de quem publicou e
  o broker descarta o que não é seu. Um publicador anterior à 0.340.0 (envelope
  sem o campo), num deploy gradual, ainda é entregue. Com Redis e o prefixo default `"sse"`, o broker registra um
  `WARNING` no boot dizendo isso.
- O `run()` aceita só o envelope que o `publish` escreve: mensagem que não
  decodifica (não é JSON, não é objeto, campo com tipo errado) vira um
  `WARNING` com o canal e o tipo do erro — sem o conteúdo — e é pulada. O loop
  continua entregando o resto.
- `app.state.broker = broker` — mesma fiação do **Passo 1**, então o `get_broker`
  dos endpoints continua idêntico.
- `asyncio.create_task(broker.run())` — task de fundo que assina o Redis e
  repassa cada evento pros streams locais do worker. No teardown: cancela a
  task, fecha o broker, desconecta o Redis.

!!! tip "Comece simples, escale depois"
    Sem Redis, `SSEBroker()` já resolve um processo. Quando precisar de
    múltiplos workers/hosts, só passe o `cache.client` do `AsyncRedisManager` e
    suba o `run()` no lifespan — nenhum endpoint muda, o `publish` vira
    cross-process de graça. O `AsyncRedisManager` vem do extra `[cache]`
    (`uv add "tempest-fastapi-sdk[cache]"`).

### Multi-worker sem Redis: bridge via RabbitMQ

O bridge embutido (`SSEBroker.run()`) é **Redis-only** — o param `redis=` não
aceita outro transporte. Se você **já roda RabbitMQ** e não quer Redis só pra
isso, dá pra montar o fan-out entre workers à mão: cada worker mantém um
`SSEBroker()` **em memória** (sem `redis=`), e um subscriber RabbitMQ em cada
worker repassa o evento pro `broker.publish` **local**.

A peça que faz o broadcast funcionar é o **exchange fanout**: toda mensagem
publicada nele é copiada pra **todas** as filas ligadas. Cada worker declara uma
fila **exclusiva** (some quando o worker cai), então todos recebem cada evento —
diferente do default do RabbitMQ (work-queue), em que só **um** consumidor
pegaria a mensagem.

```python
# src/api/app.py
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from faststream.rabbit import ExchangeType, RabbitExchange, RabbitQueue

from tempest_fastapi_sdk.sse import SSEBroker
from tempest_fastapi_sdk.queue import MessageBroker

from src.core.settings import settings

broker = SSEBroker()                                 # em memória, um por worker
mq = MessageBroker.rabbitmq(settings.RABBITMQ_URL)   # extra [queue]

sse_exchange = RabbitExchange("sse.fanout", type=ExchangeType.FANOUT)
worker_queue = RabbitQueue("", exclusive=True, auto_delete=True)


@mq.broker.subscriber(worker_queue, sse_exchange)    # mq.broker = RabbitBroker do FastStream
async def _fan(evt: dict) -> None:
    """Relay one fanned-out event to this worker's local SSE streams."""
    await broker.publish(evt["channel"], evt.get("data", ""), event=evt.get("event"))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    await mq.connect()          # abre a conexão e sobe o subscriber
    app.state.broker = broker   # o mesmo get_broker dos endpoints resolve isso
    try:
        yield
    finally:
        await mq.disconnect()


app = FastAPI(lifespan=lifespan)
```

O que cada parte faz:

- `SSEBroker()` sem `redis=` — fan-out **local** ao worker (só os streams presos nele).
- `RabbitExchange(..., type=FANOUT)` + `RabbitQueue("", exclusive=True, auto_delete=True)`
  — o exchange copia pra toda fila ligada; cada worker declara a sua, então
  todos recebem cada evento.
- `@mq.broker.subscriber(worker_queue, sse_exchange)` — o `mq.broker` é o
  `RabbitBroker` do FastStream (escape hatch). A fachada `MessageBroker.on(...)`
  não expõe fanout, por isso descemos pro broker cru aqui.
- `await mq.connect()` no lifespan sobe o consumidor; `mq.disconnect()` fecha.

O domínio publica **no exchange** (não no `broker.publish` direto) — aí chega em
todos os workers:

```python
import asyncio
from uuid import UUID

from src.queue import mq

sse_exchange = "sse.fanout"

user_id = UUID("2b1d0c2e-7f3a-4c56-9d18-2f9a4c5b6d70")
order_id = UUID("9f3a6e1c-2d4b-4f8a-b1c7-5e0d9a3b2c41")


async def main() -> None:
    """Run this example."""
    # de qualquer worker/handler:
    await mq.broker.publish(
        {
            "channel": str(user_id),
            "event": "order_created",
            "data": {"order_id": str(order_id)},
        },
        exchange=sse_exchange,
    )


asyncio.run(main())
```

!!! tip "Redis continua o caminho mais simples"
    O RabbitMQ precisa desse exchange fanout + fila exclusiva por worker pra
    replicar o que o Redis pub/sub (`SSEBroker.run()`) faz numa linha. Prefira
    RabbitMQ quando ele **já é** sua infra; senão, o Redis (`[cache]`) é menos
    peça móvel.

## Autenticação

Aqui mora a pegadinha do SSE: o `EventSource` nativo do navegador **não
deixa** você mandar header. Nada de `Authorization: Bearer` no handshake.
Uma rota de stream guardada pelo `current_user_dependency()` de sempre
responde `401` para **todo** cliente de browser, mesmo logo depois de um
login que deu certo.

A saída antiga era pôr o access token na URL (`?access_token=...`). Funciona,
mas o access token vale para a **API inteira**, e URL vai parar em log de
acesso, histórico e header `Referer`. O SDK entrega o caminho certo pronto:
um **ticket de stream**.

### O router pronto: `auth_service.sse_router(...)`

```python
# src/api/app.py
from fastapi import FastAPI

from tempest_fastapi_sdk.sse import SSEBroker

from src.services import auth_service   # sua instância de UserAuthService

broker = SSEBroker()


def create_app() -> FastAPI:
    """Monta a app com o stream autenticado em /api/sse."""
    app = FastAPI()
    app.include_router(auth_service.sse_router(broker), prefix="/api")
    return app
```

Isso monta duas rotas:

| Rota | Autentica com | Responde |
| --- | --- | --- |
| `POST /api/sse/ticket` | `Authorization: Bearer` ou o cookie do login | `{"ticket": "...", "expires_in": 60}` |
| `GET /api/sse/stream?ticket=...` | o ticket | o stream SSE no canal `str(user.id)` |

O seu código publica no canal do usuário como sempre —
`await broker.publish(str(user.id), {...}, event="notice")` — e o evento chega
no stream que aquele usuário abriu.

No front, peça o ticket com o seu cliente HTTP normal e abra o
`EventSource` com ele:

```javascript
async function openEvents(accessToken) {
  const response = await fetch("/api/sse/ticket", {
    method: "POST",
    headers: { Authorization: `Bearer ${accessToken}` },
  });
  const { ticket } = await response.json();
  const events = new EventSource(
    `/api/sse/stream?ticket=${encodeURIComponent(ticket)}`,
  );
  events.onerror = () => {
    events.close();
    setTimeout(() => openEvents(accessToken), 1000);
  };
  return events;
}
```

!!! info "Por que um ticket e não o access token"
    O ticket é um JWT com `typ="stream"`, assinado com o mesmo segredo do
    access token, que carrega o canal no claim `ch` e vive **60 segundos**.
    Toda dependency bearer do SDK (`current_user_dependency`,
    `make_bearer_token_dependency`) recusa esse `typ`, então um ticket
    copiado de um log (o do SDK o esconde; o [do uvicorn, não](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/websocket.md#log-do-uvicorn)) abre **aquele** stream por um minuto e não chama mais
    nada — nem compra outro ticket. Não é de uso único: dentro desse minuto
    ele abre o stream quantas vezes for apresentado. Medido em `tests/sse/test_router.py`
    (`TestTicketIsNotASession`, `TestTicketIssuance`,
    `test_a_ticket_opens_the_stream_more_than_once`).

    O canal vem **de dentro** do ticket assinado: o cliente não escolhe em
    que canal entra, e a rota de stream não abre sessão de banco.

!!! warning "Reconexão precisa de ticket novo"
    O ticket só é conferido quando o stream **abre**: um stream aberto não
    cai quando o ticket expira (medido: ticket de 1 s, evento publicado 2 s
    depois chega). Já a reconexão automática do `EventSource` reusa a mesma
    URL, e depois de 60 s recebe `401` (medido no servidor). Pela
    especificação HTML — não medido em browser —, o navegador faz *fail the
    connection*, sem nova tentativa, quando a resposta não é `200`; por isso o `onerror` acima fecha, pede um ticket novo e
    reabre.

!!! check "Conta desativada para na hora"
    O `POST /ticket` passa pela mesma checagem de conta ativa do
    `current_user_dependency`: conta desativada recebe `403`
    `ACCOUNT_INACTIVE` e não consegue ticket novo. O stream que ela já tinha
    aberto segue até a próxima reconexão — ou até as sessões dela serem revogadas: com instância de `SSEBroker` e o `channel_for` padrão, o `sse_router` registra o `broker.disconnect_user` no `add_session_revoker`, então reset e troca de senha, troca de e-mail e logout-everywhere encerram na hora os streams deste worker, descartando a fila (`tests/sse/test_broker_revocation.py`). Com factory de broker ou `channel_for` próprio, registre uma função que chama `broker.close_channel(<canal>)`. O encerramento é local ao worker, e o `EventSource` reconecta com o ticket que tem: dentro dos 60 s dele, o stream reabre.

### Cliente que manda header

Cliente que **consegue** mandar header (app mobile, `fetch` com leitura de
stream) não precisa do ticket: o `GET /stream` também aceita
`Authorization: Bearer <access token>`, e o cookie do login quando
`AUTH_TOKEN_DELIVERY` é `"cookie"` ou `"both"`. Header e cookie não vazam
na URL, então ficam ligados sempre.

### Migrando um cliente que já manda `?access_token=`

Se você já tem um front em produção abrindo
`/stream?access_token=...`, ligue a compatibilidade enquanto ele migra:

```python
# src/api/app.py
from fastapi import FastAPI

from tempest_fastapi_sdk.sse import SSEBroker

from src.services import auth_service   # sua instância de UserAuthService

broker = SSEBroker()


def create_app() -> FastAPI:
    """Aceita o cliente antigo enquanto o front passa para o ticket."""
    app = FastAPI()
    app.include_router(
        auth_service.sse_router(broker, allow_access_token_query=True),
        prefix="/api",
    )
    return app
```

O caminho antigo continua conferindo assinatura, `typ="access"` e conta
ativa — o refresh token não entra. Mas é o access token na URL, valendo para
a API inteira até expirar: **desligue** quando nenhum cliente mandar mais.

!!! tip "Nenhuma sessão de banco fica presa no stream"
    Uma sessão por request fecha quando a resposta termina, e uma resposta
    SSE só termina quando o cliente sai. Guardar o stream com
    `current_user_dependency(session_dependency=...)` deixava **uma sessão
    aberta por cliente conectado**, até o disconnect (medido no fastapi
    0.141.1). O
    `sse_router` carrega o usuário numa sessão própria que fecha antes do
    stream começar, e o caminho do ticket nem abre sessão. Medido em
    `TestStreamHoldsNoSession`.

### Canal, prefixo e validade

```python
# src/api/app.py
from datetime import timedelta

from fastapi import FastAPI

from tempest_fastapi_sdk.sse import SSEBroker

from src.db.models import UserModel
from src.services import auth_service   # sua instância de UserAuthService

broker = SSEBroker()


def tenant_channel(user: UserModel) -> str:
    """Um stream por empresa, não por usuário."""
    return f"tenant:{user.tenant_id}"


def create_app() -> FastAPI:
    """Stream por tenant em /api/events, com ticket de 30 s."""
    app = FastAPI()
    app.include_router(
        auth_service.sse_router(
            broker,
            channel_for=tenant_channel,
            prefix="/events",
            ticket_ttl=timedelta(seconds=30),
        ),
        prefix="/api",
    )
    return app
```

- `channel_for` — usuário → canal. Default `str(user.id)`.
- `prefix` / `tag` — onde as rotas montam e a tag no OpenAPI. Default
  `"/sse"` / `"SSE"`.
- `ticket_ttl` — validade do ticket. Default `DEFAULT_SSE_TICKET_TTL`
  (60 s); menos de 1 s levanta `ValueError`.
- `ticket_param` — nome do parâmetro de query. Default `"ticket"`.
- `session_dependency`, `strict`, `legacy_claims` — os mesmos do
  `current_user_dependency`, aplicados ao `POST /ticket`.

O broker pode ser uma factory (`lambda request: request.app.state.broker`)
quando ele nasce no `create_app`.

### Sem `UserAuthService`: `make_sse_router`

O `sse_router` é o `make_sse_router` com as peças do service já ligadas.
Com outra auth, passe as peças você mesmo:

```python
# src/api/app.py
from fastapi import FastAPI

from tempest_fastapi_sdk.sse import SSEBroker, make_sse_router

from src.api.dependencies.auth import get_current_user, jwt

broker = SSEBroker()


def create_app() -> FastAPI:
    """Stream autenticado só por ticket."""
    app = FastAPI()
    app.include_router(
        make_sse_router(broker, tokens=jwt, current_user=get_current_user),
        prefix="/api",
    )
    return app
```

`tokens` é o `JWTUtils` que assina o seu access token, e `current_user` a
dependency que guarda o `POST /ticket`. Sem `fallback_user`, **só** o ticket
abre o stream; passe uma dependency *soft* (que devolve `None` em vez de
levantar) para aceitar também header ou cookie.

!!! info "Sob o capô: `query_param`"
    O `current_user_dependency`, o `make_jwt_user_dependency` e o
    `make_bearer_token_dependency` continuam aceitando `query_param=` (busca
    header → cookie → query string). É a peça que o
    `allow_access_token_query` usa. Para SSE, prefira o `sse_router`.

## Alinhado com o tempest-react-sdk

O `createEventStream` / `useEventStream` do
[`tempest-react-sdk`](https://github.com/mauriciobenjamin700/tempest-react-sdk)
consome esses endpoints com reconnect (backoff exponencial) embutido:

```typescript
import { createEventStream } from "tempest-react-sdk";

const stream = createEventStream<{ text: string }>("/feed", {
    withCredentials: true,        // manda cookie de auth no handshake
    namedEvents: ["notice"],      // <- bate com publish(event="notice")
    onMessage: (m) => console.log(m.event, m.data),  // data já vem JSON-parseado
});
// stream.close() pra encerrar; stream.reconnect() pra forçar reconexão
```

!!! tip "Heartbeat: comentário vs evento `ping`"
    Por default o heartbeat do `EventStream` é um **comentário** — o
    `EventSource` ignora, então o react-sdk nem precisa de `heartbeatEvents`.
    Pra um heartbeat **nomeado** visível, passe
    `heartbeat_event=ServerSentEvent(data="ping", event="ping")` no
    `EventStream` (ou no `SSEBroker`, que repassa a todo stream) e configure
    `heartbeatEvents: ["ping"]` no front (default dele). Publicar o `ping` na
    mão vira desnecessário.

Pontos de alinhamento:

- `publish(event="x")` ↔ `namedEvents: ["x"]` + `onMessage`.
- `data` não-string vira JSON ↔ o parser default do react decodifica JSON.
- `id=` ↔ `Last-Event-ID` reenviado no reconnect (retome de onde parou).
- Auth por cookie ↔ `withCredentials: true`.

## Recap

- `EventStream` (1 por conexão) + `.response()` — endpoint SSE com headers prontos (`sse_response` é a versão low-level por baixo).
- Amarre o produtor à conexão com `on_disconnect=` (em `EventStream.response`, `sse_response` ou `broker.response`) — sem `try/finally` na mão.
- Fila **limitada** (`max_queue`, default `1000`) + `overflow` (`drop_oldest`/`drop_newest`/`block`) evita vazamento por cliente lento; `dropped_events` conta o descarte.
- `publish(data, event=, id=, retry=)` cobre os 4 campos do spec; `data` não-string vira JSON.
- Heartbeat: `heartbeat_seconds` decide **quando**, `heartbeat_event` decide **o quê**. Default é comentário (invisível ao EventSource); passe um `ServerSentEvent` (ou callable, resolvido por batimento) pra um `ping` que o cliente escuta; `None` em `heartbeat_seconds` desliga.
- Broadcast = `SSEBroker`; `broker.response(channel)` faz register + response + unregister; publique de controllers/tasks/filas com `broker.publish(channel, ...)`; multi-worker = passe um client Redis + suba `broker.run()` no lifespan.
- Contrato por evento (schema, rotas admin, OpenAPI e AsyncAPI) = [`SSEEventCatalog`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/sse-events.md).
- Aviso global = `broker.broadcast(...)`: um evento para todos os canais, inclusive nos outros workers (canal reservado `__broadcast__`, já alcançado pelo `PSUBSCRIBE` existente). `local_channels()` lista os canais vivos deste worker.
- Auth: `auth_service.sse_router(broker)` — `POST /sse/ticket` com a sessão, `GET /sse/stream?ticket=` com o ticket (`typ="stream"`, 60 s, não vale em nenhuma outra rota). Header e cookie também abrem o stream; `?access_token=` só com `allow_access_token_query=True`, para migrar.
- `tempest-react-sdk` `createEventStream`/`useEventStream` consome com reconnect; `namedEvents` ↔ `publish(event=)`.

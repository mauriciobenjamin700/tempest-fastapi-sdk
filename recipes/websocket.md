# WebSocket router

Desde v0.33.0 o SDK fornece `make_websocket_router` + `WebSocketHub` — abstração equivalente a SSE mas **bidirecional**, com bearer auth no handshake, heartbeat ping/pong automático e registro centralizado pra broadcast / per-user / por tópico.

```bash
uv add "tempest-fastapi-sdk[websocket]"
```

!!! danger "Sem o extra o handshake devolve 404 — e a sua suíte passa mesmo assim"
    O código do router é core (`starlette` / `fastapi`, que você já tem),
    mas o **protocolo** não: o `uvicorn` puro não fala WebSocket. Sem uma
    implementação instalada o handshake responde **404**, e o motivo real
    (`No supported WebSocket library detected`) só aparece no log do
    servidor — nunca na resposta.

    A armadilha: o `TestClient` do Starlette implementa WS por conta
    própria, então **a suíte inteira passa** enquanto o servidor real
    recusa toda conexão. O extra `[websocket]` traz o `websockets`, que o
    uvicorn detecta sozinho.

    O exemplo de **bearer auth** com `JWTUtils` pede também o `[auth]` —
    `uv add "tempest-fastapi-sdk[auth,websocket]"`.

## O que o router resolve

WebSocket bare do FastAPI te dá `await ws.receive_json()` / `await ws.send_json()` — só isso. Tudo o que vem depois é boilerplate que **todo** projeto reimplementa:

1. **Auth no handshake** — browser não pode setar header `Authorization` no construtor `new WebSocket(...)`. Sobram dois caminhos: query param (`?token=`) ou subprotocol (`Sec-WebSocket-Protocol: bearer,<jwt>`). O SDK aceita os dois.
2. **Heartbeat** — load balancers (Nginx, AWS ALB) fecham conexões "ociosas" depois de 60s. Sem ping/pong, o cliente vê a conexão "viva" enquanto o servidor já a perdeu.
3. **Registry compartilhado** — pra fazer `broadcast("orders", payload)` ou `send_to(user_id, payload)` de qualquer handler HTTP, você precisa de uma estrutura global indexada por user_id + tópicos.
4. **Cleanup determinístico** — quando o cliente cai (refresh, fechou aba, perdeu wifi), as estruturas precisam ser limpas senão vazam memória.

O `make_websocket_router` resolve os 4 itens; seu handler só vê a conexão pronta + o hub pra fan-out.

## Conteúdo da receita

1. **[Setup mínimo](#setup-minimo)** — wire de 3 objetos (`WebSocketHub`, `bearer_resolver`, `make_websocket_router`).
2. **[Bearer auth — query vs subprotocol](#bearer-auth)** — quando usar cada.
3. **[Cliente JavaScript / browser](#cliente-javascript)** — `new WebSocket(...)` com heartbeat + reconnect.
4. **[Broadcast / send_to / topics](#broadcast)** — fan-out via `WebSocketHub`.
5. **[Heartbeat e codes de fechamento](#heartbeat)** — códigos 1009/4401/4408/4429 e como o cliente reage.
6. **[Settings (`WebSocketSettings`)](#settings)** — flags + defaults.
7. **[Trade-offs e quando NÃO usar](#trade-offs)** — single-process, fan-out multi-replica, escolha SSE vs WS.

---

## Setup mínimo

Três objetos: o **hub** (estado em memória), o **resolver** (token → user UUID) e o **handler** (loop de mensagens).

```python
# src/api/app.py
from fastapi import FastAPI, WebSocket

from tempest_fastapi_sdk.settings import WebSocketSettings
from tempest_fastapi_sdk.utils import JWTUtils
from tempest_fastapi_sdk.websockets import (
    WSEnvelope,
    WebSocketConnection,
    WebSocketHub,
    make_jwt_bearer_resolver,
    make_websocket_router,
)
from src.core.settings import settings

ws_settings = WebSocketSettings()
hub = WebSocketHub(max_per_user=ws_settings.WS_MAX_CONNECTIONS_PER_USER)
tokens = JWTUtils(secret=settings.JWT_SECRET.get_secret_value(), algorithm=settings.JWT_ALGORITHM)
bearer_resolver = make_jwt_bearer_resolver(tokens)


async def handler(
    ws: WebSocket,
    connection: WebSocketConnection,
    hub: WebSocketHub,
) -> None:
    """Bidirectional loop — every connection runs this until disconnect."""
    while True:
        message = await ws.receive_json()
        envelope = WSEnvelope.model_validate(message)
        if envelope.type == "pong":
            continue          # heartbeat reply — nothing to do, just skip it
        if envelope.type == "subscribe":
            await hub.subscribe(connection.connection_id, envelope.data["topic"])
            continue
        if envelope.type == "chat.message":
            # Broadcast pra todo mundo subscrito em `chat:<room>`
            await hub.broadcast(
                WSEnvelope(
                    type="chat.message",
                    data={
                        "from": str(connection.user_id),
                        "text": envelope.data["text"],
                    },
                ),
                topic=envelope.data["room"],
            )


app = FastAPI()
app.include_router(
    make_websocket_router(
        handler,
        hub=hub,
        bearer_resolver=bearer_resolver,
        settings=ws_settings,
        path="/ws",
    )
)
```

Pronto. Agora `ws://localhost:8000/ws?token=<jwt>` aceita conexões; `hub.broadcast(...)` e `hub.send_to(...)` ficam disponíveis em **qualquer handler HTTP** do mesmo app pra empurrar eventos pros sockets.

---

## Bearer auth

O SDK aceita o token de dois lugares — em ordem de preferência:

| Mecanismo | Browser-friendly | Aparece em logs? | Quando usar |
|---|---|---|---|
| `Sec-WebSocket-Protocol: bearer,<jwt>` | **Sim** (via 2º arg do `new WebSocket(...)`) | Não (header) | **Preferido** — funciona no browser, esconde o token de logs de proxy. |
| `?token=<jwt>` query string | Sim (URL nativa) | Sim (request log, Referer, history) | Só quando precisa de fallback ou um cliente mais limitado. |

Quando ambos vêm, **subprotocol vence**.

!!! warning "Token na query vaza em logs"
    `?token=<jwt>` aparece nos access logs de proxy/Nginx, no header `Referer` e no histórico do browser — qualquer um deles pode reter o JWT em texto plano. Prefira sempre o subprotocol (`["bearer", jwt]`) quando o cliente for seu; use o query param só como fallback pra clientes que não conseguem setar subprotocol.

### Log do uvicorn

O que o **SDK** escreve sobre o request esconde o valor: o span do handshake sai como `/ws?token=[REDACTED]`. O log do próprio uvicorn não passa pelo SDK e imprime a URL inteira. Medido no uvicorn 0.52.4 (`tests/websockets/test_router_live.py`, `test_uvicorn_logs_the_token_the_sdk_hides`):

```text
INFO:     127.0.0.1:45004 - "GET /sse/stream?ticket=HTTPSECRET HTTP/1.1" 200 OK
INFO:     127.0.0.1:45008 - "WebSocket /ws?token=WSSECRET" [accepted]
```

A primeira linha some com `access_log=False`, e o `AccessLogMiddleware` já registra o mesmo request sem a credencial:

```python
from tempest_fastapi_sdk import run_server


def run() -> None:
    """Sobe o serviço sem o access log do uvicorn."""
    run_server("src.api.app:app", access_log=False)
```

A linha do WebSocket sai pelo logger `uvicorn.error`, que o `access_log=False` **não** desliga: ali, só o subprotocol tira o token do log.

Sem token, ou com o resolver retornando `None`, o SDK **aceita o handshake e logo em seguida fecha** o socket com código `4401`, antes do handler rodar. O cliente recebe o `open` e, na sequência, um `close` com `code === 4401`.

### Só o access token abre socket

`make_jwt_bearer_resolver(tokens)` confere mais que a assinatura e a expiração. O `UserAuthService` assina três tipos de token com o mesmo segredo — o access token, o refresh token e o token de MFA pendente, entregue depois da senha mas **antes** do segundo fator — e os três carregam `sub`. Um resolver que decodifica e devolve o `sub` abriria um socket completo para o token de MFA pendente (pulando o segundo fator) ou para um refresh token. O resolver do SDK recusa todo token cujo `typ` não seja `access`, com o mesmo `token_type_allowed` dos guards HTTP, e o handshake fecha com `4401`.

Ele é estrito por padrão: token sem `typ` nenhum também é recusado. Todo token que o `UserAuthService` emite carrega um; passe `strict=False` só enquanto ainda circularem access tokens que o seu projeto assinou na mão, sem `typ`.

!!! warning "Escrevendo o seu próprio resolver"
    Um resolver que não usa JWT (sessão opaca, API key) continua sendo um `async def (token: str) -> UUID | None` comum. Se ele decodifica JWT, chame `token_type_allowed(payload, [ACCESS_TOKEN_TYPE], strict=True)` antes de confiar no `sub` — essa checagem é toda a diferença entre uma sessão e um refresh token.

!!! info "Por que aceitar antes de recusar"
    Um `close` enviado antes do `accept` não é fechamento de WebSocket: é recusa do handshake. O uvicorn responde `HTTP 403`, o código `4401` nunca chega ao fio, e o browser vê só `1006`, sem motivo. O `TestClient` do Starlette reporta o `4401` nos dois casos, por isso a forma errada passava na suíte. Até a 0.302.0 o router fechava antes do `accept`; desde então ele aceita (devolvendo o subprotocolo `bearer`, quando oferecido) e fecha com `4401`. Medido com uvicorn de verdade e o cliente `websockets`: `received 4401 (private use)`.

### O socket termina junto com a credencial

O handshake é a única autenticação do socket, então duas coisas o encerram depois:

- **O `exp` do token.** Quando o bearer é um JWT, o router fecha o socket com `4401` no `exp` dele — o instante em que um handshake novo com o mesmo token seria recusado. O cliente reconecta com um access token novo, exatamente como faz depois do `4401` do handshake. O claim é lido do token que o resolver já aceitou; um bearer que não é JWT não tem `exp`, e o socket dele mantém a vida só-handshake. `close_on_token_expiry=False` volta a essa vida para todos os sockets. Coberto por `tests/websockets/test_token_lifetime.py`.
- **Uma revogação.** `WebSocketHub.disconnect_user(user_id)` fecha todos os sockets do usuário com `4401` e os tira do hub. A assinatura é a que o `UserAuthService.add_session_revoker` recebe, então uma linha faz o reset de senha, a troca de senha ou de e-mail e o logout-everywhere fecharem os sockets também:

```python
from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.websockets import WebSocketHub


def close_sockets_on_revocation(auth_service: UserAuthService, hub: WebSocketHub) -> None:
    """Fecha os sockets do usuário sempre que as sessões dele são revogadas."""
    auth_service.add_session_revoker(hub.disconnect_user)
```

O hub é in-process: com várias réplicas, cada uma só fecha os sockets que segura quando a revogação roda nela.

---

## Cliente JavaScript

```javascript
// Preferido — subprotocol bearer
const ws = new WebSocket("wss://api.example.com/ws", ["bearer", jwtToken]);

ws.addEventListener("open", () => {
  ws.send(JSON.stringify({ type: "subscribe", data: { topic: "chat:lobby" } }));
});

ws.addEventListener("message", (event) => {
  const envelope = JSON.parse(event.data);

  // Heartbeat — obrigatório: sem o pong o servidor fecha com 4408
  if (envelope.type === "ping") {
    ws.send(JSON.stringify({ type: "pong", data: {} }));
    return;
  }

  // Sua app
  if (envelope.type === "chat.message") {
    console.log("got", envelope.data);
  }
});

// Reconnect com backoff exponencial
ws.addEventListener("close", (event) => {
  const code = event.code;
  if (code === 4401) {
    // token inválido/expirado → redirect pro login
    window.location.href = "/login";
    return;
  }
  setTimeout(() => connect(), Math.min(30_000, 1_000 * 2 ** attempts++));
});
```

---

## Broadcast

`WebSocketHub` expõe quatro patterns:

```python
import asyncio
from uuid import UUID, uuid4

from tempest_fastapi_sdk.websockets import WSEnvelope, WebSocketHub

hand_a, hand_b = ["7♣"], ["A♥"]

hub = WebSocketHub(max_per_user=5)

order_id = UUID("6f1c3d84-2a55-4d0b-9d7e-0c1a2b3c4d5e")

player_a, player_b = uuid4(), uuid4()

user_id = player_a


async def main() -> None:
    """Run this example."""
    # 1. send_to — todos os sockets de um usuário (multi-tab)
    await hub.send_to(user_id, WSEnvelope(type="notification", data={"text": "..."}))

    # 2. send_many — payload DIFERENTE por usuário, em paralelo
    await hub.send_many(
        {
            player_a: WSEnvelope(type="duel.state", data={"hand": hand_a}),
            player_b: WSEnvelope(type="duel.state", data={"hand": hand_b}),
        }
    )

    # 3. broadcast com topic — só quem se inscreveu naquele tópico
    await hub.broadcast(
        WSEnvelope(type="order.paid", data={"id": str(order_id)}),
        topic=f"order:{order_id}",
    )

    # 4. broadcast sem topic — TODO mundo conectado (use raramente)
    await hub.broadcast(
        WSEnvelope(type="system.announcement", data={"text": "Servidor em manutenção"}),
    )


asyncio.run(main())
```

!!! tip "`send_many` existe por causa da informação oculta"
    Quando cada destinatário precisa ver um payload diferente — fog of
    war num jogo, feed personalizado, preço por contrato — o `broadcast`
    não serve e a alternativa era um `await hub.send_to(...)` por
    usuário, cada um esperando o socket anterior. O `send_many` despacha
    tudo com `asyncio.gather`: o custo é o socket mais lento, não a soma
    de todos, e esse socket tem teto de `send_timeout` (veja abaixo).

Subscription lifecycle controlada pelo handler:

```python
import asyncio

from tempest_fastapi_sdk.websockets import WebSocketConnection, WebSocketHub

connection: WebSocketConnection = ...  # handed to your handler

hub = WebSocketHub(max_per_user=5)


async def main() -> None:
    """Run this example."""
    await hub.subscribe(connection.connection_id, "order:01HE...")
    # ... mais tarde
    await hub.unsubscribe(connection.connection_id, "order:01HE...")


asyncio.run(main())
```

### Cliente morto e cliente que parou de ler

Sockets mortos são detectados na hora do `send_to`/`send_many`/`broadcast` (a
escrita falha) — o hub remove automaticamente do registry.

O caso traiçoeiro é o cliente **vivo que parou de ler** (aba congelada, rede
móvel ruim): o buffer TCP dele enche e a próxima escrita fica parada esperando.
Por isso o hub escreve em todos os sockets **em paralelo**, cada um com teto de
`send_timeout` segundos. Quem estoura sai do registry e recebe close `1013`
(*Try Again Later*); os outros recebem o frame normalmente.

```python
from tempest_fastapi_sdk.websockets import WebSocketHub

hub = WebSocketHub(max_per_user=5, send_timeout=5.0)
```

| `send_timeout` | Efeito |
| --- | --- |
| `5.0` (default) | Um cliente parado atrasa a entrega no máximo 5 s (mais até 1 s tentando o close). |
| `None` | Sem teto: um cliente parado segura a entrega para todo mundo enquanto não ler. |

Medido com uvicorn real, 1 cliente parado registrado primeiro + 20 saudáveis,
frames de 64 KiB: sem o teto o 15º `broadcast` ficou preso mais de 15 s e 0/20
saudáveis receberam; com o default os 80 broadcasts terminaram, 20/20 receberam
todos, e o que travou levou 6,0 s (5 s do teto + 1 s do close).

O envelope vira JSON **uma vez** por chamada (o mesmo texto que o
`send_json` do Starlette mandaria), não uma vez por socket. Por isso um `data`
que o `json.dumps` não serializa (um `UUID` cru, por exemplo) levanta
`TypeError` antes de qualquer escrita, em vez de derrubar todo destinatário.

---

## Heartbeat

O primeiro frame que o router manda anuncia a cadência:

```json
{"type": "hello", "data": {"heartbeat_seconds": 30}, "request_id": null}
```

!!! tip "Calibre o watchdog do cliente por esse número"
    O socket do browser só reporta conexão que fecha **limpo**. Um link
    que morre em voo deixa o `readyState` em `OPEN` com nada chegando
    nunca mais — silêncio é o único sintoma disponível, então o cliente
    precisa do próprio watchdog.

    Se ele hard-codar o intervalo, retunar `WS_HEARTBEAT_SECONDS` no
    servidor faz todo cliente confundir intervalo normal com queda. Ler
    do `hello` resolve isso de uma vez.

A cada `WS_HEARTBEAT_SECONDS` (default 30s) o SDK envia:

```json
{"type": "ping", "data": {}, "request_id": null}
```

Responder `{"type": "pong", "data": {}}` é a forma recomendada — é tráfego cliente → servidor que reseta o idle timer de load balancers. Mas **qualquer** frame de entrada conta como prova de vida desde a v0.261.0: um peer no meio de uma negociação está demonstravelmente presente, e exigir a resposta específica desconectava cliente ocupado que só não tinha chegado nela ainda.

!!! warning "Silêncio prolongado fecha o socket desde a v0.197.0"
    O router mede o intervalo desde o último frame recebido e **fecha
    com `4408`** quando ele passa de `WS_HEARTBEAT_TIMEOUT_SECONDS`.
    Antes disso um peer half-open — que nunca faz o `send` falhar —
    segurava o slot no hub para sempre, exatamente o que a documentação
    prometia evitar.

    Um cliente completamente calado é desconectado uma vez por timeout.
    O `tempest-react-sdk` responde `pong` sozinho (`respondToPing`,
    ligado por default); qualquer outro cliente precisa mandar **algo**
    dentro da janela — o `pong` é a forma barata de fazer isso quando
    não há tráfego de aplicação.

O pong é consumido pelo router: ele **não** chega no seu handler, porque responde ao ping que o próprio router mandou, não é dado de aplicação.

Frames maiores que `WS_MAX_MESSAGE_BYTES` também são recusados agora — o socket fecha com `1009` **antes** de o handler alocar o payload.

Códigos de fechamento que o router emite:

| Código | Quando |
|---|---|
| `1000` | Saída normal (handler retornou ou cliente desconectou limpo) |
| `1009` | Frame de entrada maior que `WS_MAX_MESSAGE_BYTES` |
| `4401` | Token inválido / expirado / faltando no handshake; o `exp` do token passou; `hub.disconnect_user` |
| `4408` | Nenhum frame de entrada dentro de `WS_HEARTBEAT_TIMEOUT_SECONDS` |
| `4429` | Limite `WS_MAX_CONNECTIONS_PER_USER` excedido — conexão **mais antiga** do user é evictada |

A conexão evictada sai dos índices do hub na hora; o fechamento com `4429`
roda **fora** do lock do hub e é abandonado depois de 1 s. Um cliente que
nunca responde o handshake de fechamento não segura o `send_to`, o
`broadcast` nem o `register` dos outros usuários enquanto isso.

### Heartbeat sem o router

O heartbeat não exige o resto do router. `heartbeat` é um context manager
async que funciona em **qualquer** endpoint WebSocket já aceito — sem
bearer no handshake, sem registro no hub:

```python
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from tempest_fastapi_sdk.settings import WebSocketSettings
from tempest_fastapi_sdk.websockets import heartbeat

app = FastAPI()
settings = WebSocketSettings()

ROOMS: dict[str, list[WebSocket]] = {}


async def fan_out(room_code: str, payload: dict[str, object]) -> None:
    """Reenvia o frame para os outros peers da sala."""
    for peer in ROOMS.get(room_code, []):
        await peer.send_json(payload)


@app.websocket("/relay/{room_code}")
async def relay(ws: WebSocket, room_code: str) -> None:
    """Sala anônima: o código é o único segredo, não há usuário para indexar."""
    await ws.accept()
    async with heartbeat(ws, settings=settings) as live:
        await ws.send_json(
            {"type": "hello", "heartbeat_seconds": live.interval_seconds}
        )
        try:
            while True:
                payload = await ws.receive_json()
                await fan_out(room_code, payload)
        except WebSocketDisconnect:
            return
```

`live.interval_seconds` é o intervalo em uso, para o seu próprio `hello`.
`live.touch()` marca o peer como vivo por evidência que o socket não
enxerga — uma mensagem que chegou por outro transporte para a mesma
sessão, por exemplo. Todo frame de entrada já faz isso sozinho.

O cap de tamanho é opcional e separado: passe
`max_message_bytes=settings.WS_MAX_MESSAGE_BYTES` para recusar frame
grande com `1009`, ou omita para não mexer em tamanho.

O `ping` sai, por padrão, no envelope do `WebSocketHub`:
`{"type": "ping", "data": {}, "request_id": null}`. Protocolo de mensagem
plana passa o seu com `ping_message=` — o router de
[salas de jogo](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/game-rooms-websocket.md) passa `{"type": "ping"}`, o mesmo
objeto que o servidor TCP dele manda. O `pong` de volta é engolido nos dois
casos.

Se montar o ping falhar (um `ping_message` que levanta ao ser lido, por
exemplo), o heartbeat daquela conexão para, e um cliente que sumir depois
disso não é desconectado. A falha sai em `ERROR`, com o traceback, no logger
`tempest_common.lifecycle`:

```text
background task websocket heartbeat failed
```

!!! info "Por que isso é público desde a v0.261.0"
    A mecânica existia, mas só dentro de `make_websocket_router`, que
    impõe bearer no handshake e registro num hub indexado por
    `user_id: UUID`. Signaling de WebRTC com salas anônimas, endereçado
    por `peer_id`, não encaixa em nenhum dos dois — e reimplementava o
    heartbeat só para não divergir da convenção.

---

## Settings

Mixe `WebSocketSettings` na sua classe `Settings`:

```python
# src/core/settings.py
from tempest_fastapi_sdk.settings import BaseAppSettings, WebSocketSettings


class Settings(WebSocketSettings, BaseAppSettings):
    pass
```

```bash
# .env
WS_HEARTBEAT_SECONDS=30                # default
WS_HEARTBEAT_TIMEOUT_SECONDS=60        # default — fecha com 4408 ao estourar
WS_MAX_CONNECTIONS_PER_USER=5          # default
WS_MAX_MESSAGE_BYTES=65536             # 64 KiB default — fecha com 1009 ao estourar
```

---

## Trade-offs

!!! warning "Broadcast é single-process — dev / single-replica only"
    `WebSocketHub` guarda o registry em memória do processo. `broadcast` / `send_to` só alcançam sockets conectados **nesta réplica** — num deploy multi-réplica cada processo tem seu próprio hub e os eventos não cruzam de um pro outro. Trate o fan-out cross-replica (sticky sessions ou pub/sub) como requisito **antes** de escalar horizontalmente.

**Single-process por design.** `WebSocketHub` guarda estado em memória do processo. Em deploy multi-réplica:

- **Opção 1 — Sticky sessions**: load balancer roteia o mesmo cliente sempre pra mesma réplica. Funciona, mas perde balanceamento.
- **Opção 2 — Fan-out via pub/sub** (ainda não implementado): handler HTTP publica num Redis pub/sub / RabbitMQ topic, e cada réplica do hub re-emite pros seus sockets locais. Surface idêntica, plumbing transparente. **Não shipped ainda**, e sem data — use a Opção 1 ou rode 1 réplica do serviço WS atrás de um balanceador HTTP separado.

**Quando preferir SSE em vez de WebSocket:**

- Só servidor → cliente (notificações, status de pedido, dashboards live).
- Cliente raramente envia (1 request/min).
- Quer reconnect automático "grátis" — `EventSource` reconecta sozinho com backoff; WebSocket exige código custom.
- Atrás de proxy/CDN que **não** suporta WebSocket bem (alguns ALBs / Cloudflare em planos baixos).

**Quando WebSocket é a escolha certa:**

- Bidirecional intenso (chat, colaboração simultânea, jogos, drawing apps).
- Latência ultra-baixa em ambas direções.
- Protocolo customizado por message-type que SSE não modela bem.
- Volume de mensagens cliente → servidor é alto.

## Recap

- WebSocket bare do FastAPI te dá `receive_json` / `send_json` e mais nada; o
  resto — auth no handshake, heartbeat, registro de conexão — é boilerplate que
  `make_websocket_router` + `WebSocketHub` já resolvem.
- Três objetos montam o fluxo: o hub (estado em memória), o resolver (token →
  usuário) e o handler (loop de mensagens).
- `make_jwt_bearer_resolver(tokens)` é o resolver para JWT: só admite access
  token, então refresh ou token de MFA pendente fecham com `4401`.
- O token entra por subprotocol (preferido) ou query string, e o handshake é
  onde a autenticação acontece — não na primeira mensagem.
- O heartbeat automático é o que distingue conexão viva de socket meio-aberto,
  que TCP sozinho não denuncia.
- O hub oferece quatro padrões de broadcast, incluindo por tópico.
- Cada entrega escreve os sockets em paralelo com teto de `send_timeout`
  (default `5.0` s): cliente que parou de ler é derrubado, não trava os outros.
- **Single-process por design**: o estado vive na memória do processo, então
  deploy multi-réplica precisa de um passo a mais — a receita diz qual.

## Próximos passos

- **[Auth flow »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow.md)** — o JWT que vai no `?token=` ou no subprotocol vem direto do `POST /auth/login` do `UserAuthService`.
- **[Tempo real (SSE) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/realtime.md)** — quando só servidor → cliente serve.
- **[Cache »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/cache.md)** — Redis pub/sub futuro pra fan-out multi-réplica.

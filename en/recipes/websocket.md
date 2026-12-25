# WebSocket router

Since v0.33.0 the SDK ships `make_websocket_router` + `WebSocketHub` — the bidirectional counterpart to SSE, with bearer auth at the handshake, automatic ping/pong heartbeats and a central registry for broadcast / per-user / topic-scoped delivery.

```bash
uv add "tempest-fastapi-sdk[websocket]"
```

!!! danger "Without the extra the handshake 404s — and your suite still passes"
    The router code is core (`starlette` / `fastapi`, which you already
    have), but the **protocol** is not: a bare `uvicorn` speaks no
    WebSocket. With no implementation installed the handshake answers
    **404**, and the real reason (`No supported WebSocket library
    detected`) only shows up in the server log — never in the response.

    The trap: Starlette's `TestClient` implements WS itself, so **the
    whole suite passes** while the real server rejects every connection.
    The `[websocket]` extra pulls `websockets`, which uvicorn detects on
    its own.

    The **bearer auth** example with `JWTUtils` also needs `[auth]` —
    `uv add "tempest-fastapi-sdk[auth,websocket]"`.

## What the router solves

FastAPI's bare WebSocket route gives you `await ws.receive_json()` / `await ws.send_json()` — and nothing else. The rest is boilerplate every project ends up writing the same way:

1. **Handshake auth** — browsers can't set an `Authorization` header on `new WebSocket(...)`. That leaves two options: a query string (`?token=`) or a subprotocol (`Sec-WebSocket-Protocol: bearer,<jwt>`). The SDK accepts both.
2. **Heartbeat** — load balancers (Nginx, AWS ALB) close "idle" connections after 60s. Without ping/pong the client sees the connection as alive while the server already lost it.
3. **Shared registry** — to call `broadcast("orders", payload)` or `send_to(user_id, payload)` from any HTTP handler, you need a global structure indexed by user id + topics.
4. **Deterministic cleanup** — when the client drops (refresh, tab close, wifi loss), the structures must be cleared or memory leaks.

`make_websocket_router` solves all four; your handler only sees an authenticated socket ready to talk + the hub for fan-out.

## Recipe contents

1. **[Minimum setup](#minimum-setup)** — wiring 3 objects (`WebSocketHub`, `bearer_resolver`, `make_websocket_router`).
2. **[Bearer auth — query vs subprotocol](#bearer-auth)** — when to use each.
3. **[JavaScript / browser client](#javascript-client)** — `new WebSocket(...)` with heartbeat + reconnect.
4. **[Broadcast / send_to / topics](#broadcast)** — fan-out via `WebSocketHub`.
5. **[Heartbeat and close codes](#heartbeat)** — `1009`/`4401`/`4408`/`4429` and how the client reacts.
6. **[Settings (`WebSocketSettings`)](#settings)** — flags + defaults.
7. **[Trade-offs and when NOT to use](#trade-offs)** — single-process, multi-replica fan-out, SSE vs WS.

---

## Minimum setup

Three objects: the **hub** (in-memory state), the **resolver** (token → user UUID), and the **handler** (message loop).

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
            # Broadcast to everyone subscribed to `chat:<room>`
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

Done. `ws://localhost:8000/ws?token=<jwt>` now accepts connections; `hub.broadcast(...)` and `hub.send_to(...)` are reachable from **any HTTP handler** in the same app to push events to the sockets.

---

## Bearer auth

The SDK reads the token from one of two places — in preference order:

| Mechanism | Browser-friendly | Logged? | When to use |
|---|---|---|---|
| `Sec-WebSocket-Protocol: bearer,<jwt>` | **Yes** (via the 2nd arg of `new WebSocket(...)`) | No (header) | **Preferred** — works in the browser, hides the token from proxy logs. |
| `?token=<jwt>` query string | Yes (native URL) | Yes (request log, Referer, history) | Fallback only or limited clients. |

When both are present, **subprotocol wins**.

!!! warning "Token in the query string leaks into logs"
    `?token=<jwt>` shows up in proxy/Nginx access logs, in the `Referer` header, and in browser history — any of them can retain the JWT in plain text. Always prefer the subprotocol (`["bearer", jwt]`) when the client is yours; use the query param only as a fallback for clients that can't set a subprotocol.

### uvicorn's log

What the **SDK** writes about the request hides the value: the handshake span reads `/ws?token=[REDACTED]`. uvicorn's own log does not go through the SDK and prints the whole URL. Measured on uvicorn 0.52.4 (`tests/websockets/test_router_live.py`, `test_uvicorn_logs_the_token_the_sdk_hides`):

```text
INFO:     127.0.0.1:45004 - "GET /sse/stream?ticket=HTTPSECRET HTTP/1.1" 200 OK
INFO:     127.0.0.1:45008 - "WebSocket /ws?token=WSSECRET" [accepted]
```

The first line goes away with `access_log=False`, and `AccessLogMiddleware` already records the same request without the credential:

```python
from tempest_fastapi_sdk import run_server


def run() -> None:
    """Start the service without uvicorn's access log."""
    run_server("src.api.app:app", access_log=False)
```

The WebSocket line comes from the `uvicorn.error` logger, which `access_log=False` does **not** turn off: there, only the subprotocol keeps the token out of the log.

With no token, or with the resolver returning `None`, the SDK **accepts the handshake and immediately closes** the socket with code `4401`, before the handler runs. The client gets `open` and then a `close` with `code === 4401`.

### Only the access token opens a socket

`make_jwt_bearer_resolver(tokens)` checks more than the signature and the expiry. `UserAuthService` signs three kinds of token with the same secret — the access token, the refresh token and the MFA-pending token handed out after the password step but **before** the second factor — and all three carry `sub`. A resolver that decodes and returns `sub` would open a full socket for the MFA-pending token (the second factor skipped) or for a refresh token. The SDK resolver refuses every token whose `typ` is not `access`, with the same `token_type_allowed` the HTTP guards use, and the handshake closes with `4401`.

It is strict by default: a token with no `typ` at all is refused too. Every token `UserAuthService` issues carries one; pass `strict=False` only while access tokens your project signed by hand, without `typ`, are still in circulation.

!!! warning "Writing your own resolver"
    A resolver that is not built on JWTs (an opaque session, an API key) is still a plain `async def (token: str) -> UUID | None`. If it does decode a JWT, call `token_type_allowed(payload, [ACCESS_TOKEN_TYPE], strict=True)` before trusting `sub` — that check is the whole difference between a session and a refresh token.

!!! info "Why accept before refusing"
    A `close` sent before `accept` is not a WebSocket close: it is a handshake rejection. uvicorn answers `HTTP 403`, the `4401` code never reaches the wire, and the browser only sees `1006`, with no reason. Starlette's `TestClient` reports `4401` in both cases, which is why the wrong form passed the suite. Up to 0.302.0 the router closed before `accept`; since then it accepts (echoing the `bearer` subprotocol when offered) and closes with `4401`. Measured with a real uvicorn and the `websockets` client: `received 4401 (private use)`.

### The socket ends with the credential

The handshake is the socket's only authentication step, so two things end it afterwards:

- **The token's `exp`.** When the bearer is a JWT, the router closes the socket with `4401` at its `exp` — the instant a fresh handshake with the same token would be refused. The client reconnects with a fresh access token, exactly as it does after the handshake `4401`. The claim is read from the token the resolver already accepted; a bearer that is not a JWT has no `exp`, and its socket keeps the handshake-only lifetime. `close_on_token_expiry=False` restores that lifetime for every socket. Covered by `tests/websockets/test_token_lifetime.py`.
- **A revocation.** `WebSocketHub.disconnect_user(user_id)` closes every socket of the user with `4401` and drops them from the hub. Its signature is the one `UserAuthService.add_session_revoker` takes, so one line makes a password reset, a password or e-mail change and a logout-everywhere close the sockets too:

```python
from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.websockets import WebSocketHub


def close_sockets_on_revocation(auth_service: UserAuthService, hub: WebSocketHub) -> None:
    """Close the user's sockets whenever their sessions are revoked."""
    auth_service.add_session_revoker(hub.disconnect_user)
```

The hub is in-process: with several replicas, each one closes the sockets it holds only when the revocation runs there.

---

## JavaScript client

```javascript
// Preferred — subprotocol bearer
const ws = new WebSocket("wss://api.example.com/ws", ["bearer", jwtToken]);

ws.addEventListener("open", () => {
  ws.send(JSON.stringify({ type: "subscribe", data: { topic: "chat:lobby" } }));
});

ws.addEventListener("message", (event) => {
  const envelope = JSON.parse(event.data);

  // Heartbeat — mandatory: without the pong the server closes with 4408
  if (envelope.type === "ping") {
    ws.send(JSON.stringify({ type: "pong", data: {} }));
    return;
  }

  // Your app
  if (envelope.type === "chat.message") {
    console.log("got", envelope.data);
  }
});

// Reconnect with exponential backoff
ws.addEventListener("close", (event) => {
  const code = event.code;
  if (code === 4401) {
    // bad/expired token → redirect to login
    window.location.href = "/login";
    return;
  }
  setTimeout(() => connect(), Math.min(30_000, 1_000 * 2 ** attempts++));
});
```

---

## Broadcast

`WebSocketHub` exposes four patterns:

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
    # 1. send_to — every socket the user has open (multi-tab)
    await hub.send_to(user_id, WSEnvelope(type="notification", data={"text": "..."}))

    # 2. send_many — a DIFFERENT payload per user, dispatched in parallel
    await hub.send_many(
        {
            player_a: WSEnvelope(type="duel.state", data={"hand": hand_a}),
            player_b: WSEnvelope(type="duel.state", data={"hand": hand_b}),
        }
    )

    # 3. broadcast with topic — only subscribers of that topic
    await hub.broadcast(
        WSEnvelope(type="order.paid", data={"id": str(order_id)}),
        topic=f"order:{order_id}",
    )

    # 4. broadcast without topic — EVERYONE connected (use sparingly)
    await hub.broadcast(
        WSEnvelope(type="system.announcement", data={"text": "Server maintenance"}),
    )


asyncio.run(main())
```

!!! tip "`send_many` exists because of hidden information"
    When each recipient must see a different payload — fog of war in a
    game, a personalized feed, per-contract pricing — `broadcast` does
    not fit, and the alternative was one `await hub.send_to(...)` per
    user, each waiting on the previous socket. `send_many` dispatches
    them all with `asyncio.gather`: the cost is the slowest socket, not
    the sum of all of them, and that socket is bounded by `send_timeout`
    (see below).

Subscription lifecycle is owned by the handler:

```python
import asyncio

from tempest_fastapi_sdk.websockets import WebSocketConnection, WebSocketHub

connection: WebSocketConnection = ...  # handed to your handler

hub = WebSocketHub(max_per_user=5)


async def main() -> None:
    """Run this example."""
    await hub.subscribe(connection.connection_id, "order:01HE...")
    # ... later
    await hub.unsubscribe(connection.connection_id, "order:01HE...")


asyncio.run(main())
```

### Dead clients and clients that stopped reading

Dead sockets are detected at `send_to`/`send_many`/`broadcast` time (the write
fails) — the hub removes them from the registry automatically.

The tricky case is a **live client that stopped reading** (frozen tab, bad
mobile network): its TCP buffer fills and the next write parks waiting. That is
why the hub writes every socket **concurrently**, each bounded by
`send_timeout` seconds. A socket that exceeds it leaves the registry and gets
close code `1013` (*Try Again Later*); everyone else gets the frame as usual.

```python
from tempest_fastapi_sdk.websockets import WebSocketHub

hub = WebSocketHub(max_per_user=5, send_timeout=5.0)
```

| `send_timeout` | Effect |
| --- | --- |
| `5.0` (default) | A stalled client delays delivery by at most 5 s (plus up to 1 s attempting the close). |
| `None` | No bound: a stalled client holds delivery for everyone for as long as it does not read. |

Measured with a real uvicorn, 1 stalled client registered first + 20 healthy,
64 KiB frames: without the bound the 15th `broadcast` was stuck for over 15 s
and 0/20 healthy clients got it; with the default all 80 broadcasts finished,
20/20 got every one, and the one that hit the stall took 6.0 s (5 s bound +
1 s close).

The envelope is encoded to JSON **once** per call (the same text Starlette's
`send_json` would send), not once per socket. So a `data` that `json.dumps`
cannot encode (a bare `UUID`, for instance) raises `TypeError` before any
write, instead of evicting every recipient.

---

## Heartbeat

The first frame the router sends announces the cadence:

```json
{"type": "hello", "data": {"heartbeat_seconds": 30}, "request_id": null}
```

!!! tip "Calibrate the client's watchdog from that number"
    A browser socket only reports a connection that closes **cleanly**. A
    link that dies in flight leaves `readyState` at `OPEN` with nothing
    ever arriving again — silence is the only symptom available, so the
    client needs a watchdog of its own.

    Hard-coding the interval means retuning `WS_HEARTBEAT_SECONDS` on the
    server turns every client's normal quiet interval into a perceived
    drop. Reading it from the `hello` settles that once.

Every `WS_HEARTBEAT_SECONDS` (default 30s) the SDK sends:

```json
{"type": "ping", "data": {}, "request_id": null}
```

Replying `{"type": "pong", "data": {}}` is the recommended answer — it is client → server traffic that resets load-balancer idle timers. But **any** inbound frame counts as proof of life as of v0.261.0: a peer mid-exchange is demonstrably present, and demanding the specific reply used to disconnect a busy client that simply had not got to it yet.

!!! warning "Prolonged silence closes the socket as of v0.197.0"
    The router measures the gap since the last inbound frame and
    **closes with `4408`** once it crosses
    `WS_HEARTBEAT_TIMEOUT_SECONDS`. Before that, a half-open peer —
    which never makes a `send` fail — pinned its hub slot forever,
    exactly what the docs claimed to prevent.

    A client that says nothing at all is dropped once per timeout.
    `tempest-react-sdk` answers `pong` on its own (`respondToPing`, on by
    default); any other client has to send **something** inside the
    window — `pong` is the cheap way to do that when there is no
    application traffic.

The pong is consumed by the router: it does **not** reach your handler, because it answers the router's own ping rather than carrying application data.

Frames larger than `WS_MAX_MESSAGE_BYTES` are rejected too — the socket closes with `1009` **before** the handler allocates the payload.

Close codes the router emits:

| Code | When |
|---|---|
| `1000` | Normal exit (handler returned, or client closed cleanly) |
| `1009` | Inbound frame larger than `WS_MAX_MESSAGE_BYTES` |
| `4401` | Invalid / expired / missing token at handshake; the token's `exp` passed; `hub.disconnect_user` |
| `4408` | No inbound frame within `WS_HEARTBEAT_TIMEOUT_SECONDS` |
| `4429` | `WS_MAX_CONNECTIONS_PER_USER` exceeded — the **oldest** connection of the user is evicted |

The evicted connection leaves the hub's indexes immediately; the `4429`
close runs **outside** the hub lock and is abandoned after 1 s. A client
that never answers the close handshake does not hold up other users'
`send_to`, `broadcast` or `register` meanwhile.

### Heartbeat without the router

The heartbeat does not require the rest of the router. `heartbeat` is an
async context manager that works on **any** already-accepted WebSocket
endpoint — no bearer at the handshake, no hub registration:

```python
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from tempest_fastapi_sdk.settings import WebSocketSettings
from tempest_fastapi_sdk.websockets import heartbeat

app = FastAPI()
settings = WebSocketSettings()

ROOMS: dict[str, list[WebSocket]] = {}


async def fan_out(room_code: str, payload: dict[str, object]) -> None:
    """Relay the frame to the other peers in the room."""
    for peer in ROOMS.get(room_code, []):
        await peer.send_json(payload)


@app.websocket("/relay/{room_code}")
async def relay(ws: WebSocket, room_code: str) -> None:
    """Anonymous room: the code is the only secret, there is no user to index."""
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

`live.interval_seconds` is the cadence in use, for your own `hello`.
`live.touch()` marks the peer alive on evidence the socket cannot see —
a message that arrived over another transport for the same session, say.
Every inbound frame already does this on its own.

The size cap is optional and separate: pass
`max_message_bytes=settings.WS_MAX_MESSAGE_BYTES` to reject an oversized
frame with `1009`, or leave it out to touch frame size not at all.

By default the `ping` goes out in the `WebSocketHub` envelope:
`{"type": "ping", "data": {}, "request_id": null}`. A protocol with flat
messages passes its own with `ping_message=` — the
[game room](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/game-rooms-websocket.md) router passes `{"type": "ping"}`, the
same object its TCP server sends. The `pong` back is swallowed either way.

If building the ping fails (a `ping_message` that raises when it is read, for
example), the heartbeat of that connection stops, and a client that vanishes
after that is not disconnected. The failure comes out at `ERROR`, with the
traceback, on the `tempest_common.lifecycle` logger:

```text
background task websocket heartbeat failed
```

!!! info "Why this is public as of v0.261.0"
    The machinery existed, but only inside `make_websocket_router`, which
    imposes a bearer at the handshake and registration in a hub keyed by
    `user_id: UUID`. WebRTC signaling with anonymous rooms, addressed by
    `peer_id`, fits neither — and reimplemented the heartbeat just to
    avoid diverging from the convention.

---

## Settings

Mix `WebSocketSettings` into your `Settings` class:

```python
# src/core/settings.py
from tempest_fastapi_sdk.settings import BaseAppSettings, WebSocketSettings


class Settings(WebSocketSettings, BaseAppSettings):
    pass
```

```bash
# .env
WS_HEARTBEAT_SECONDS=30                # default
WS_HEARTBEAT_TIMEOUT_SECONDS=60        # default — closes with 4408 when crossed
WS_MAX_CONNECTIONS_PER_USER=5          # default
WS_MAX_MESSAGE_BYTES=65536             # 64 KiB default — closes with 1009 when crossed
```

---

## Trade-offs

!!! warning "Broadcast is single-process — dev / single-replica only"
    `WebSocketHub` keeps the registry in the process's memory. `broadcast` / `send_to` only reach sockets connected **on this replica** — in a multi-replica deployment each process has its own hub and events do not cross between them. Treat cross-replica fan-out (sticky sessions or pub/sub) as a requirement **before** scaling horizontally.

**Single-process by design.** `WebSocketHub` keeps state in the process's memory. For a multi-replica deployment:

- **Option 1 — Sticky sessions**: the load balancer routes the same client to the same replica every time. Works, but you give up balancing.
- **Option 2 — Pub/sub fan-out** (not implemented yet): an HTTP handler publishes to a Redis pub/sub / RabbitMQ topic, and each hub replica re-emits to its local sockets. Identical surface, transparent plumbing. **Not shipped yet**, with no date — use Option 1, or run a single replica of the WS service behind a separate HTTP balancer.

**When to prefer SSE over WebSocket:**

- Server → client only (notifications, order status, live dashboards).
- The client rarely sends (1 request/minute).
- You want automatic reconnect for free — `EventSource` reconnects on its own with backoff; WebSocket requires custom code.
- Behind a proxy / CDN that doesn't handle WebSocket well (some ALBs / lower-tier Cloudflare).

**When WebSocket is the right call:**

- Heavy bidirectional traffic (chat, simultaneous collaboration, games, drawing apps).
- Ultra-low latency in both directions.
- Custom protocol per message-type that SSE models poorly.
- High client → server message volume.

## Recap

- FastAPI's bare WebSocket gives you `receive_json` / `send_json` and nothing
  else; the rest — handshake auth, heartbeat, connection registry — is the
  boilerplate `make_websocket_router` + `WebSocketHub` already handle.
- Three objects make the flow: the hub (in-memory state), the resolver (token →
  user) and the handler (message loop).
- `make_jwt_bearer_resolver(tokens)` is the resolver for JWTs: it admits only
  access tokens, so a refresh or MFA-pending token closes with `4401`.
- The token arrives by subprotocol (preferred) or query string, and the
  handshake is where authentication happens — not on the first message.
- The automatic heartbeat is what tells a live connection from a half-open
  socket, which TCP alone will not report.
- The hub offers four broadcast patterns, including per topic.
- Every delivery writes the sockets concurrently, bounded by `send_timeout`
  (default `5.0` s): a client that stopped reading is dropped instead of
  stalling the others.
- **Single-process by design**: the state lives in the process's memory, so a
  multi-replica deploy needs one more step — the recipe says which.

## Next steps

- **[Auth flow »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-flow.md)** — the JWT that lands in `?token=` or the subprotocol comes straight from `POST /auth/login` in `UserAuthService`.
- **[Real-time (SSE) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/realtime.md)** — when server → client only is enough.
- **[Cache »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/cache.md)** — Redis pub/sub will back the future multi-replica fan-out.

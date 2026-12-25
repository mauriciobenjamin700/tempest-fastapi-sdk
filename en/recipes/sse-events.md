# Typed SSE events

`SSEBroker.publish(channel, data, event=...)` takes any name with any data. That
is enough to start, but nobody knows which fields `NEW_ORDER` carries, and the
frontend has nothing to generate its types from.

`SSEEventCatalog` *(v1.10.0+)* is that contract: a map from event to schema. It
refuses the wrong payload, generates the body of the admin routes and documents
the stream. Connection, channel and authentication stay as in the
[Server-Sent Events](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/sse.md) recipe.

## Declaring and publishing

```python
# src/core/events.py
from enum import StrEnum
from uuid import UUID

from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.sse import SSEBroker, SSEEventCatalog


class EventEnum(StrEnum):
    """Events the client receives on the stream."""

    NEW_ORDER = "NEW_ORDER"
    ORDER_PAID = "ORDER_PAID"


class NewOrderData(BaseSchema):
    """Data of `NEW_ORDER`."""

    order_id: UUID
    total_cents: int


class OrderPaidData(BaseSchema):
    """Data of `ORDER_PAID`."""

    order_id: UUID


catalog: SSEEventCatalog[EventEnum] = SSEEventCatalog(
    {
        EventEnum.NEW_ORDER: NewOrderData,
        EventEnum.ORDER_PAID: OrderPaidData,
    }
)


async def notify_new_order(broker: SSEBroker, user_id: UUID, order_id: UUID) -> None:
    """Tell a user about the new order."""
    data = NewOrderData(order_id=order_id, total_cents=4990)
    await catalog.publish(broker, str(user_id), EventEnum.NEW_ORDER, data)
```

The client gets the name in `event:` and the payload alone in `data:`:

```text
event: NEW_ORDER
data: {"order_id":"0b6f3f4e-6b0f-4d0a-9d7e-0a4b8f0f7c11","total_cents":4990}
```

`catalog.broadcast(broker, event, data)` does the same for every channel.

What it refuses, before anything is sent (`tests/sse/test_catalog.py`):

- the payload of another event: `TypeError`;
- an event outside the catalog: `ValueError`.

A **subclass** of the schema is accepted, and only the fields of the declared
schema go out. A field you added to the subclass does not reach the client.

!!! note "The catalog is optional"
    `SSEBroker.publish` still takes a free name and free data, and both can live
    on the same channel.

## Admin routes that send an event

For support, and for testing the client without triggering the business flow:

```python
# src/api/app.py
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import make_token_dependency
from tempest_fastapi_sdk.sse import SSEBroker, make_sse_admin_router

from src.core.events import catalog

broker: SSEBroker = SSEBroker()
app: FastAPI = FastAPI(title="Shop", version="1.0.0")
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

| Route | Who receives it |
| --- | --- |
| `POST /api/sse/admin/users/{user_id}` | That user's channel |
| `POST /api/sse/admin/broadcast` | Every open stream |

```bash
curl -i -X POST http://127.0.0.1:8000/api/sse/admin/broadcast \
    -H "X-Token: s3cr3t" -H "Content-Type: application/json" \
    -d '{"event": "ORDER_PAID", "data": {"order_id": "0b6f3f4e-6b0f-4d0a-9d7e-0a4b8f0f7c11"}}'
```

- The answer is `204`: the event was **published**. It does not say somebody was
  connected.
- A payload that is not the event's answers `422`, naming the field inside the
  event that was sent, and nothing goes out.
- `admin_dependency` is required. Without it the factory raises `TypeError`; there
  is no open version. In production, use your service's role dependency instead of
  the shared token.
- `user_id` is a `UUID` or an integer, following your user's key. Any other text
  answers `422`.
- The default channel is `str(user_id)`, the same as `make_sse_router`: `/users/42`
  reaches the channel `"42"`, and an upper-case UUID the same channel as the
  lower-case one. If you passed `channel_for=` there, pass `channel_for_user=` here
  with the same rule; it receives the id already parsed (`UserId`, from
  `tempest_fastapi_sdk.db`).

## The contract in OpenAPI and AsyncAPI

The body of the admin routes is a union discriminated by `event`, generated from
the map. That is why every event and every payload appears under
`components.schemas` in `/openapi.json`, with no envelope class written by you.

OpenAPI describes the request, not what arrives on the open stream. AsyncAPI is
for that, and the catalog writes the document:

```python
# src/api/routers/asyncapi.py
from fastapi import APIRouter
from pydantic import JsonValue

from src.core.events import catalog

router: APIRouter = APIRouter()


@router.get("/asyncapi.json", include_in_schema=False)
async def asyncapi() -> dict[str, JsonValue]:
    """Serve the stream's contract."""
    return catalog.asyncapi(
        title="Shop",
        version="1.0.0",
        address="/api/sse/stream",
    )
```

It is an AsyncAPI 3.0 document with one channel, one message per event (its `name`
is the name in `event:`) and the payloads under `components.schemas`.

!!! warning "Do not run `tempest asyncapi-client` on it"
    The command generates a **WebSocket** client. The catalog's document describes
    an SSE stream, which the client reads with `EventSource`; use it to generate
    the payload types.

## Recap

- `SSEEventCatalog({EventEnum.X: XData})` — one schema per event.
- `catalog.publish(broker, channel, event, data)` and `catalog.broadcast(...)`
  refuse the wrong payload before sending.
- `make_sse_admin_router(broker, catalog, admin_dependency=...)` — two routes,
  none of them open.
- The payloads are in `/openapi.json` through the admin routes and in
  `catalog.asyncapi(...)`.

Reference: [`SSEEventCatalog`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/realtime-messaging/sse/#tempest_fastapi_sdk.sse.catalog.SSEEventCatalog)
and [`make_sse_admin_router`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/realtime-messaging/sse/#tempest_fastapi_sdk.sse.admin_router.make_sse_admin_router).

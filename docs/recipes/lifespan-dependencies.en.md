---
description: "Use to open the database, Redis, brokers and queues once per app with Depends(scope=\"lifespan\") and bound a heavy route with max_concurrency; covers order, startup failure, tests."
---

# Lifespan dependencies

Every service opens process-wide resources — database engine, Redis
client, broker, task queue — at startup and closes them at shutdown. Up to
FastAPI 0.165 that meant a hand-written `lifespan=`: one nested
`async with` per resource, `connect()`/`disconnect()` in the right order,
and a `try/finally` someone forgets. FastAPI 0.166.0 added
`Depends(dep, scope="lifespan")`: the dependency runs **once** at startup,
every request receives the same value, and the code after `yield` runs at
shutdown.

This recipe turns the SDK managers into lifespan dependencies with one
property, `lifespan_dependency`, and uses `max_concurrency` (FastAPI
0.163.0) to cap how many requests enter an expensive route at once.

!!! info "Installation"
    Base package, which requires `fastapi>=0.168.5` (lifespan dependencies
    arrived in 0.166.0; routing optimizations in 0.168.5). The example uses the `[tasks]` extra for the queue and `[sqlite]`
    for the database: `uv add "tempest-fastapi-sdk[tasks,sqlite]"`.

## The whole app

```python
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from taskiq import InMemoryBroker

from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.tasks import TaskQueue

db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
tq = TaskQueue(InMemoryBroker())

Queue = Annotated[TaskQueue, tq.lifespan_dependency]
Session = Annotated[AsyncSession, Depends(db.session_dependency)]


async def migrate_on_startup() -> None:
    """Stand-in for ``run_migrations``: runs once, before the engine opens."""
    print("startup: migrate")


app = FastAPI(
    dependencies=[
        Depends(migrate_on_startup, scope="lifespan"),
        db.lifespan_dependency,
        tq.lifespan_dependency,
    ],
)


@app.get("/status")
async def status(session: Session, queue: Queue) -> dict[str, bool | int]:
    """Read from the database and report the queue state."""
    one = (await session.execute(text("SELECT 1"))).scalar_one()
    return {"db": int(one), "queue_connected": queue.is_connected}


if __name__ == "__main__":
    print("before startup:", db.is_connected, tq.is_connected)
    with TestClient(app) as client:
        print("after startup:", db.is_connected, tq.is_connected)
        print(client.get("/status").json())
        print(client.get("/status").json())
    print("after shutdown:", db.is_connected, tq.is_connected)
```

Running it with `uv run python app.py`:

```text
before startup: False False
startup: migrate
after startup: True True
{'db': 1, 'queue_connected': True}
{'db': 1, 'queue_connected': True}
after shutdown: False False
```

No `lifespan=`, no hand-written `connect()`. The same flow is pinned in
`tests/core/test_lifespan_recipe.py`.

## Piece by piece

### `lifespan_dependency` is a ready-made `Depends`

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.db import AsyncDatabaseManager

db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
app = FastAPI(dependencies=[db.lifespan_dependency])
```

The property returns `Depends(<the manager's lifespan>, scope="lifespan")`.
FastAPI enters the manager's `lifespan()` at startup and leaves it at
shutdown. In `FastAPI(dependencies=[...])` it only opens and closes the
resource; inside an `Annotated` alias it also hands the resource to the
route (`queue: Queue` above).

You don't write `scope="lifespan"`, on purpose: without it, the same
generator would become a **per-request** dependency, opening and closing
the engine on every call.

### Declaring it in several places opens it once

Each read of the property builds a new `Depends`, but over the same bound
method, and two bound methods of the same object compare equal (`==`).
FastAPI keys the lifespan cache on the callable, so declaring
`db.lifespan_dependency` on the app and in an `Annotated` alias on three
routes opens the engine **once** — pinned in `tests/core/test_lifespan.py`
(`test_two_routes_share_one_open`,
`test_app_dependency_and_route_alias_share_one_open`).

### Order: declaration order to open, reverse to close

Lifespan dependencies open in the order they appear and close in reverse —
the same as nested `async with` blocks. In the example the migration runs
before the engine opens, and the engine closes after the queue. The test
`test_several_open_in_order_and_close_in_reverse` records
`["open db", "open redis", "close redis", "close db"]`.

### What each manager hands over

| Manager | `lifespan()` yields | Typical use |
| --- | --- | --- |
| `AsyncDatabaseManager` | the manager itself | `FastAPI(dependencies=[db.lifespan_dependency])`; sessions stay per request through `db.session_dependency` |
| `AsyncRedisManager` | the live `Redis` client | `Cache = Annotated[Redis, cache.lifespan_dependency]` |
| `MessageBroker` | the facade itself | `Annotated[MessageBroker, mq.lifespan_dependency]` |
| `AsyncQueueManager` | the FastStream broker | `Annotated[RabbitBroker, queue.lifespan_dependency]` |
| `TaskQueue` | the queue itself, **without** the scheduler | `Annotated[TaskQueue, tq.lifespan_dependency]` |
| `AsyncTaskBrokerManager` | the TaskIQ `AsyncBroker` | `Annotated[AsyncBroker, manager.lifespan_dependency]` |
| `AsyncTaskScheduler` | the `TaskiqScheduler` | `FastAPI(dependencies=[scheduler.lifespan_dependency])` |

`AsyncDatabaseManager.lifespan()` and `AsyncRedisManager.lifespan()` are new
in this version; the other five already had `lifespan()`, and the property
is built on it. `connect()`/`disconnect()`, `lifespan()` and the
per-request `*_dependency()` methods keep working the same way.

## The queue with the scheduler in-process

The property calls `tq.lifespan()` with its defaults, which do not start
the scheduler. To run periodic tasks in the same process, wrap
`tq.lifespan(scheduler=True)` in a lifespan dependency of your own:

```python
from collections.abc import AsyncIterator

from fastapi import Depends, FastAPI
from taskiq import InMemoryBroker

from tempest_fastapi_sdk.tasks import TaskQueue

tq = TaskQueue(InMemoryBroker())


async def task_queue() -> AsyncIterator[TaskQueue]:
    """Open the queue and run periodic tasks in-process."""
    async with tq.lifespan(scheduler=True) as queue:
        yield queue


app = FastAPI(dependencies=[Depends(task_queue, scope="lifespan")])
```

Keep the function under one name and reuse it: two different functions are
two dependencies, and would open the queue twice.
`tests/tasks/test_lifespan_dependency.py` checks that the scheduler starts
at startup and stops at shutdown.

## Your own resource with `LifespanDependencyMixin`

The property comes from `tempest_fastapi_sdk.core.LifespanDependencyMixin`.
Inherit from it and implement `lifespan()`:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.core import LifespanDependencyMixin


class ModelRegistry(LifespanDependencyMixin[dict[str, str]]):
    """Load the model table at startup, release it at shutdown."""

    @asynccontextmanager
    async def lifespan(self) -> AsyncIterator[dict[str, str]]:
        """Yield the loaded table.

        Yields:
            dict[str, str]: Model name to path.
        """
        table = {"default": "/models/default.onnx"}
        try:
            yield table
        finally:
            table.clear()


registry = ModelRegistry()
app = FastAPI(dependencies=[registry.lifespan_dependency])
```

Put the cleanup in `finally`. When a later lifespan dependency fails to
open, FastAPI throws the exception into the `yield` of the ones already
open; without `finally`, the code after `yield` does not run.

## When startup fails

If a resource does not open, the app does not start, and the resources
already open are closed. In `tests/core/test_lifespan.py`
(`TestStartupFailure`), with the database opening and Redis failing, the
log reads `["open db", "fail redis", "close db"]`. What you see:

- **`TestClient`** re-raises the original exception at `with TestClient(app)`.
- **uvicorn** logs the traceback and exits. With a dependency that raises
  `Bad("cannot connect to postgres")` while opening:

```text
INFO:     Waiting for application startup.
ERROR:    Traceback (most recent call last):
...
Bad: cannot connect to postgres

ERROR:    Application startup failed. Exiting.
```

## Living alongside `lifespan=`

You can keep a `lifespan=` for things that are not resources (warming a
cache, logging the boot). It runs **inside** the lifespan dependencies:
they open before it and close after it —
`test_app_lifespan_runs_inside_lifespan_dependencies` records
`open db → app lifespan enter → serving → app lifespan exit → close db`.
So your `lifespan=` already finds the database connected.

## Tests

Always use `with TestClient(app) as client:`. Without `with`, the lifespan
never runs, and the request fails with
`fastapi.exceptions.DependencyScopeError: Lifespan dependency ... was not
initialized. Register it before startup and run the application's lifespan.
In tests, use TestClient as a context manager.`

To swap the resource in a test, point the manager at another target
(in-memory SQLite, `InMemoryBroker`, `fakeredis`), as
`tests/cache/test_redis_lifespan_dependency.py` does. The manager stays the
same; only what it opens changes.

!!! warning "A mounted sub-app does not run its lifespan"
    `app.mount("/sub", sub_app)` does not run `sub_app`'s lifespan — that
    is Starlette, not the SDK. A sub-app route that declares
    `lifespan_dependency` fails with `DependencyScopeError`, even when the
    parent app declares the same dependency
    (`test_mounted_sub_app_route_is_not_initialized`). Use
    `app.include_router(...)`, which works.

!!! warning "`from __future__ import annotations` and a local `Annotated`"
    Under `from __future__ import annotations`, an
    `Annotated[X, manager.lifespan_dependency]` that references a
    function-**local** variable is not resolved by FastAPI, and the
    parameter becomes a required query parameter (`422 Field required`).
    Define the manager and the alias at module level, as in the example.

## Bounding an expensive route with `max_concurrency`

A route that calls a model, renders a PDF or converts a video should not
run ten times at once just because ten requests arrived.
`Depends(dep, max_concurrency=N)` lets at most `N` calls of the dependency
run at a time; the next one waits its turn.

```python
import asyncio
from collections.abc import AsyncIterator
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, FastAPI

in_flight: dict[str, int] = {"now": 0, "peak": 0}


async def inference_slot() -> AsyncIterator[None]:
    """Hold one of the inference slots until the endpoint returns."""
    yield None


InferenceSlot = Annotated[None, Depends(inference_slot, max_concurrency=2)]

router = APIRouter(prefix="/api/ai")


@router.post("/predict")
async def predict(_: InferenceSlot) -> dict[str, int]:
    """Stand-in for a model call that should not run more than twice at once."""
    in_flight["now"] += 1
    in_flight["peak"] = max(in_flight["peak"], in_flight["now"])
    await asyncio.sleep(0.05)
    in_flight["now"] -= 1
    return {"peak": in_flight["peak"]}


app = FastAPI()
app.include_router(router)


async def main() -> None:
    """Fire ten requests at once and report the peak concurrency."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        responses = await asyncio.gather(
            *(client.post("/api/ai/predict") for _ in range(10)),
        )
    print("status:", sorted({response.status_code for response in responses}))
    print("peak in flight:", in_flight["peak"])


if __name__ == "__main__":
    asyncio.run(main())
```

```text
status: [200]
peak in flight: 2
```

Three details decide whether the limit covers the whole route:

- **The dependency needs `yield`.** A `yield` dependency holds its slot
  until the code after `yield` finishes, which comes after the route body.
  The same `inference_slot` with `return None` instead of `yield` releases
  the slot before the body runs, and the peak goes to **10**
  (`test_plain_slot_does_not_bound_the_endpoint_body` in
  `tests/core/test_lifespan_recipe.py`).
- **The limit belongs to the `Depends` object.** Two
  `Depends(inference_slot, max_concurrency=2)` written on two routes are two
  limits of 2. To share one limit across routes, reuse the same object —
  the `InferenceSlot` alias above.
- **The limit is per process and per event loop**, according to
  `Depends`'s own documentation: with four uvicorn workers there are four
  limits.

`max_concurrency=0` is refused when the `Depends` is built:
`ValueError: max_concurrency must be a positive integer or None`.

!!! tip "What about the SDK's generators?"
    The SDK's heavy engines already bound their own work with
    `max_concurrent` in the constructor (`PdfRenderer`, `SlideRenderer`,
    `ImageGenerator`, `TextToSpeech`, `SpeechToText`), and that limit holds
    for every caller — route, TaskIQ task or script. The dependencies the
    SDK factories build (`make_*_dependency`, `make_agent_router`'s
    `agent_of`) resolve a token, a user or an instance, and are cheap; the
    heavy work runs in the route body. That is why no factory gained a
    `max_concurrency` parameter: to bound a whole SDK router, pass the slot
    when including it,
    `app.include_router(router, dependencies=[Depends(inference_slot, max_concurrency=2)])`
    — with ten concurrent requests the peak inside the routes stays at 2
    (`test_include_router_slot_bounds_every_route` in
    `tests/core/test_lifespan_recipe.py`).

## Recap

- `manager.lifespan_dependency` is `Depends(..., scope="lifespan")` over the
  manager's `lifespan()`; it exists on `AsyncDatabaseManager`,
  `AsyncRedisManager`, `MessageBroker`, `AsyncQueueManager`, `TaskQueue`,
  `AsyncTaskBrokerManager` and `AsyncTaskScheduler`.
- Put it in `FastAPI(dependencies=[...])` to open/close, or in an
  `Annotated` alias to also receive the resource; declaring it many times
  opens it once.
- They open in declaration order and close in reverse; a startup failure
  closes what opened and stops the boot.
- Test with `with TestClient(app)`; a mounted sub-app runs no lifespan.
- `max_concurrency` bounds the whole route only with a `yield` dependency,
  and the limit belongs to the `Depends` object, per process.

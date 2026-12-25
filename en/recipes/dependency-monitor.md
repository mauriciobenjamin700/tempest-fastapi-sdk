# Dependency monitor (`DependencyMonitor`)

[Readiness](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/http/bootstrap.md#liveness-and-readiness) runs its checks only when
somebody calls the route. In a service with no orchestrator nobody does, and it is
a user who tells you Redis is down.

`DependencyMonitor` runs the same checks on its own, inside the process, and logs
the **change** only: one line when the dependency goes down, another when it is
back.

!!! info "Installation"
    It is part of the base package, with no optional extra.

## The first monitor

Name each check and open the monitor with `async with`:

```python
import asyncio
import logging

from tempest_fastapi_sdk.core import DependencyMonitor

logging.basicConfig(format="%(levelname)s %(message)s")

redis_is_up: bool = True


async def redis_check() -> bool:
    """Your `redis.health_check`, with the outage simulated."""
    return redis_is_up


async def main() -> None:
    global redis_is_up
    async with DependencyMonitor({"redis": redis_check}, interval_s=0.1):
        await asyncio.sleep(0.25)
        redis_is_up = False
        await asyncio.sleep(0.55)
        redis_is_up = True
        await asyncio.sleep(0.25)


asyncio.run(main())
```

The output:

```text
CRITICAL dependency 'redis' is down: the check reported it unhealthy
WARNING dependency 'redis' is back after 0.5s
```

Redis was down for five checks, and there are two lines.

## In the service lifespan

Give the monitor the same `checks` dict as readiness, and start it **after** the
connections are open:

```python title="src/api/app.py"
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.api import make_health_router
from tempest_fastapi_sdk.cache import AsyncRedisManager
from tempest_fastapi_sdk.core import DependencyCheck, DependencyMonitor
from tempest_fastapi_sdk.db import AsyncDatabaseManager

db = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
redis = AsyncRedisManager("redis://localhost:6379/0")
checks: dict[str, DependencyCheck] = {
    "database": db.health_check,
    "redis": redis.health_check,
}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open the connections, and only then start the monitor."""
    async with db.lifespan(), redis.lifespan(), DependencyMonitor(checks):
        yield


app = FastAPI(lifespan=lifespan)
app.include_router(make_health_router(checks=checks))
```

On shutdown the order is reversed: the monitor stops first, so the end of the
service is not logged as an outage.

In a worker, with no lifespan, use `monitor.start()` and `await monitor.stop()`.
Both can be called more than once.

!!! tip "Why not a scheduled task"
    A monitor that depends on the queue cannot tell that the queue is down. That is
    why it is a task of the process itself, and each process has its own: with four
    workers, one outage is four lines.

## What it withstands

A dependency in trouble rarely answers "no": it takes too long, or raises.

- **A slow check only holds itself.** Checks run at the same time. One that does
  not answer within `timeout_s` is cancelled and counts as down, alone.
- **A dependency that is down at boot shows up.** The first check is immediate.
- **A failure does not end the monitor.** A check, a callback or a logger that
  raises does not stop the next check.
- **The line does not carry the exception message**, which may hold the DSN with
  its password. It names the type: `the check raised ConnectionRefusedError`.

!!! warning "A check that blocks the event loop is not cut"
    Cancellation only acts at an `await`. A synchronous driver or a `time.sleep`
    stalls the whole process, monitor included. Run that kind of call with
    `asyncio.to_thread`.

!!! note "Redis also writes a line of its own"
    `AsyncRedisManager.health_check` logs `Redis health check failed` as
    `WARNING` every time the `PING` fails, in readiness and here. To keep only the
    change, raise the level of that logger:
    `logging.getLogger("tempest_common.cache.redis_manager").setLevel(logging.ERROR)`.

## Acting when the dependency goes down

Use `on_down` and `on_up` to do something besides the log. Each receives a
`DependencyChange` and can be sync or async:

```python
import asyncio

from tempest_fastapi_sdk.core import DependencyChange, DependencyMonitor

database_is_up: bool = False


async def database_check() -> bool:
    """Your `db.health_check`: here, the database refuses the connection."""
    if not database_is_up:
        raise ConnectionRefusedError("postgresql://app:password@db/app")
    return True


async def tell_the_team(change: DependencyChange) -> None:
    """Send it to the team chat instead of `print`."""
    if change.is_up:
        print(f"{change.name} is back after {change.down_for_s:.1f}s")
    else:
        print(f"{change.name} is down: {change.reason}")


async def main() -> None:
    global database_is_up
    monitor = DependencyMonitor(
        {"database": database_check},
        interval_s=0.1,
        on_down=tell_the_team,
        on_up=tell_the_team,
    )
    async with monitor:
        await asyncio.sleep(0.25)
        database_is_up = True
        await asyncio.sleep(0.25)


asyncio.run(main())
```

What `print` writes:

```text
database is down: the check raised ConnectionRefusedError
database is back after 0.3s
```

`DependencyChange` carries neither the exception nor its message, so it can go to a
chat or an e-mail as it arrives.

To e-mail the admins the callback is ready-made: see
[Critical-failure alerts](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/alerts.md#dependency-down-alert-when-it-goes-down-and-when-it-is-back).

## Parameters

| Parameter | Default | What it does |
| --- | --- | --- |
| `checks` | — | The checks, by name. The same ones as `make_health_router`. |
| `interval_s` | `60.0` | Seconds between the end of a check and the next. |
| `timeout_s` | `3.0` | Seconds each check has to answer. |
| `on_down` | `None` | Called when a dependency goes down. |
| `on_up` | `None` | Called when it is back. |
| `callback_timeout_s` | `30.0` | Seconds each callback has to finish. The next check waits for it. |
| `logger` | `tempest.dependency_monitor` | Logger that receives the lines. |

## Recap

- `DependencyMonitor(checks)` reports an outage and its end, once each, without
  anybody calling the health route.
- In the lifespan, it opens after the connections and closes before them.
- `on_down` and `on_up` receive a `DependencyChange`, with no exception message.

See also: [Liveness and readiness](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/http/bootstrap.md#liveness-and-readiness),
[Critical-failure alerts](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/alerts.md) and
[Event loop lag](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/loop-lag.md).

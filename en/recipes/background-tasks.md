# Background tasks

Sometimes the response does not have to wait: calling a webhook, warming a
cache. Sometimes something has to run every hour. For a service without a
broker or a worker, `tempest_fastapi_sdk.core` has both, inside the process
itself.

!!! info "Where it comes from"
    Both functions are defined in `tempest-common` and re-exported here. They
    ship in the base package, no extra, and log with the
    `tempest_common.lifecycle` logger.

## A one-off task

`asyncio.create_task` has two traps. The loop keeps only a **weak** reference
to the task, so one that nobody stored can be collected halfway. And its
exception shows up, if at all, as `Task exception was never retrieved`.

`spawn_background` holds the task until it ends and logs the failure with the
label:

```python
import asyncio
import logging

from tempest_fastapi_sdk.core import spawn_background

logging.basicConfig(format="%(levelname)s %(message)s", level="INFO")


async def warm_cache() -> int:
    return 3


async def notify() -> None:
    raise RuntimeError("webhook is down")


async def main() -> None:
    warmed: asyncio.Task[int] = spawn_background(warm_cache(), label="warm cache")
    spawn_background(notify(), label="call webhook")
    print(await warmed)  # 3
    await asyncio.sleep(0)


asyncio.run(main())
```

Stderr gets the line with the label, followed by the traceback:

```text
ERROR background task call webhook failed
```

- The task comes back to you: await its result or cancel it.
- A cancelled task logs nothing.
- A value that a Pydantic validation refused is taken out of the traceback
  before it reaches the log.
- The caller's request id goes along with the task.

## A periodic task

`run_periodically` repeats a job while the context is open:

```python
import asyncio

from tempest_fastapi_sdk.core import run_periodically

rounds: list[str] = []


async def purge() -> None:
    rounds.append("purge")


async def main() -> None:
    async with run_periodically(purge, every=0.01, label="retention"):
        await asyncio.sleep(0.1)
    stopped_at: int = len(rounds)
    await asyncio.sleep(0.05)
    print(stopped_at > 1)  # True
    print(len(rounds) == stopped_at)  # True


asyncio.run(main())
```

`every` takes a `timedelta` (`timedelta(days=1)`) or seconds.

- **A round that fails** is logged with the label, and the next one happens.
- **Rounds never overlap.** `every` is the pause between the **end** of one and
  the start of the next.
- **On exit**, the round in progress is cancelled, and the context waits for it
  to finish its `finally`.
- The first round is immediate. With `run_on_start=False`, it waits one
  interval.

### In the service lifespan

Open the task **inside** the resources it uses. On exit the order is reversed,
and it stops before the database disconnects:

```python
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from tempest_fastapi_sdk.core import run_periodically

events: list[str] = []


@asynccontextmanager
async def database() -> AsyncIterator[None]:
    events.append("database connected")
    yield
    events.append("database disconnected")


async def purge() -> None:
    events.append("purge started")
    try:
        await asyncio.sleep(60)
    finally:
        events.append("purge stopped")


@asynccontextmanager
async def lifespan() -> AsyncIterator[None]:
    async with (
        database(),
        run_periodically(purge, every=timedelta(days=1), label="retention"),
    ):
        yield


async def main() -> None:
    async with lifespan():
        await asyncio.sleep(0.01)
    print(events)  # ['database connected', 'purge started', 'purge stopped', 'database disconnected']


asyncio.run(main())
```

### Delete old rows every day

A table that only grows (access, audit, read notifications) needs a deadline.
[`purge_older_than`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-rollup.md#retention-for-any-table) deletes the
expired rows, and `run_periodically` calls it once a day:

```python
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.core import run_periodically
from tempest_fastapi_sdk.db import purge_older_than
from tempest_fastapi_sdk.utils import utcnow


class AccessLogModel(BaseModel):
    """One access per row."""

    __tablename__ = "access_log"

    path: Mapped[str] = mapped_column()


db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")


async def purge_access_log() -> int:
    """Delete the accesses older than 30 days."""
    return await purge_older_than(db, AccessLogModel, "created_at", days=30)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open the database and, while it is open, the daily purge."""
    async with (
        db.lifespan(),
        run_periodically(purge_access_log, every=timedelta(days=1), label="retention"),
    ):
        yield


app: FastAPI = FastAPI(lifespan=lifespan)


async def main() -> None:
    """Store an old access and one from today, and start the service."""
    old: AccessLogModel = AccessLogModel(
        path="/old", created_at=utcnow() - timedelta(days=40)
    )
    await db.create_tables()
    async with db.transaction() as session:
        session.add_all([old, AccessLogModel(path="/today")])

    async with lifespan(app):
        await asyncio.sleep(0.2)
        async with db.transaction() as session:
            print((await session.scalars(select(AccessLogModel.path))).all())  # ['/today']


asyncio.run(main())
```

Your service keeps `purge_access_log`, `lifespan` and `app`. `main` is here only
so you can watch the old row disappear in the first round.

- The purge deletes in batches of 1000 rows, each batch in its own transaction.
- Shutting the service down in the middle of a purge loses nothing: the batches
  already committed stay deleted, and the next round deletes the rest.

!!! warning "Each process runs its own"
    With four workers there are four purges. If that matters, guard the job
    with a lock or schedule it in a [task queue](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/queue-tasks.md). And nothing
    here survives a restart: what must not be lost goes to a queue.

## Recap

- `spawn_background(coro, label=...)`: starts it, holds the reference and logs
  the failure.
- `run_periodically(job, every=..., label=...)`: repeats while the context is
  open, never overlapping, and stops cleanly. With `purge_older_than`, it is the
  daily retention of a table.
- Both apply to **this** process.

See also: [Queue and tasks](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/queue-tasks.md) and
[Jobs (long work with status)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/jobs.md).

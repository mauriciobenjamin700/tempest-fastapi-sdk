# Connection pool metrics

Use this when a route gets slow under load and you need to know whether the
time went into **waiting for a free connection** from the pool, not into
running the query.

Part of the [Database](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database.md) recipe.

Under load a request can sit inside the pool for up to `pool_timeout` seconds
before it runs its first statement. A per-route histogram shows that only as
"slow route", and the [`QueryCounter`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/slow-queries.md) sees nothing, because
the wait happens before any `cursor.execute`. `PoolMetrics` measures the pool
and writes to a [`MetricSink`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metric-sinks.md).

## Turn it on in the lifespan

Use this block when the service already exposes `/metrics` and you want the
pool series next to the others.

```python
# src/api/app.py

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from prometheus_client import CollectorRegistry

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.api import make_prometheus_registry, make_prometheus_router
from tempest_fastapi_sdk.db import PoolMetrics
from tempest_fastapi_sdk.metrics import PrometheusSink

db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
registry: CollectorRegistry = make_prometheus_registry()
sink: PrometheusSink = PrometheusSink(registry, namespace="app")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Connect, measure the pool while the app serves, shut down in reverse."""
    await db.connect()
    async with PoolMetrics(db.engine, sink=sink, sample_interval_s=5):
        yield
    await db.disconnect()


app: FastAPI = FastAPI(lifespan=lifespan)
app.include_router(make_prometheus_router(registry=registry))
```

The `async with` calls `attach()` (instruments the pool) and `start()`
(samples the gauges every `sample_interval_s`); on exit, `stop()` and
`detach()`. Outside an async lifespan, call `attach()` alone: wait, timeouts
and hold time are recorded with no loop at all, and `sample()` writes the
gauges whenever you call it.

## The series

Use this table to build the dashboard and the alert.

| Key | Kind | What it is |
| --- | --- | --- |
| `pool.size` | gauge | The configured `pool_size`. |
| `pool.in_use` | gauge | Connections checked out right now. |
| `pool.idle` | gauge | Open connections sitting in the pool. |
| `pool.overflow` | gauge | Connections open beyond `pool_size`, up to `max_overflow`. |
| `pool.wait` | duration | Time `Pool.connect()` took to hand out the connection, with `outcome` (`ok`, `timeout`, `error`, `cancelled`). |
| `pool.timeouts` | duration with `outcome="timeout"` | One per attempt that hit `pool_timeout`. |
| `pool.hold` | duration | Time between the connection's `checkout` and `checkin`. |

With the `PrometheusSink(registry, namespace="app")` above, after one
connection and one `sample()` on a `QueuePool` of 5, `/metrics` holds (bucket
lines left out):

```text
app_pool_wait_duration_seconds_count{outcome="ok"} 1.0
app_pool_hold_duration_seconds_count{outcome="ok"} 1.0
app_pool_size 5.0
app_pool_in_use 0.0
app_pool_idle 1.0
app_pool_overflow 0.0
```

The duration keys carry no `_ms`: `record` always takes milliseconds, and
`PrometheusSink` appends `_duration_seconds` to the name.

`MetricSink` has no counter, so `pool.timeouts` is a duration: the count is
the number of records (`app_pool_timeouts_duration_seconds_count`) and the
value is how long the caller waited before giving up. The separate series
exists so the alert does not have to filter `pool.wait` by `outcome`; the
attempt that timed out also shows up in `pool.wait`, with
`outcome="timeout"`.

## What exactly the wait measures

SQLAlchemy emits no "before wait" event. `PoolMetrics` times the call every
path goes through: `Engine.raw_connection()` returns `self.pool.connect()`,
and `Engine.connect()`, the `Session` and `AsyncEngine.connect()` all pass
through it. `attach()` wraps `connect` **on that engine's pool instance**
(not on the class), and `detach()` removes the wrapper.

The time covers:

- waiting for a slot when the pool is full;
- opening a new DBAPI connection when the pool grows (or always, with
  `NullPool`);
- `pool_pre_ping` and the `connect`/`checkout` listeners.

`engine.dispose()` replaces the pool; `PoolMetrics` listens to the
`engine_disposed` event and instruments the new pool.

On a one-connection pool (`pool_size=1`, `max_overflow=0`), with one task
holding the connection for 300 ms and another asking for a second one, the
second records a `pool.wait` of ~301 ms; with `pool_timeout=0.5` and the only
connection taken, the second attempt raises `sqlalchemy.exc.TimeoutError` and
records `pool.wait` and `pool.timeouts` of ~500 ms with `outcome="timeout"`.
Both scenarios are the `test_contention_measures_the_real_wait` and
`test_pool_timeout_is_recorded` tests in `tests/db/test_pool_metrics.py`
(which assert the lower bound); the numbers came from a script with the same
setup, `uv run python` on a file-backed `sqlite+aiosqlite`.

## The current request's wait

Use `track_pool_wait()` when you want a request's, task's or command's wait
on its own log line.

```python
from sqlalchemy import text

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.db import current_pool_wait_ms, track_pool_wait


async def nightly_report(db: AsyncDatabaseManager) -> float:
    """Run the report and return how many ms it waited for a connection."""
    with track_pool_wait():
        async with db.get_session_context() as session:
            await session.execute(text("select 1"))
        return current_pool_wait_ms()
```

`current_pool_wait_ms()` adds up every acquisition made in the scope,
timeouts included, on any engine with a `PoolMetrics` attached, and returns
`0.0` outside a scope. The scope follows the same pattern as
`track_queries()`: one `ContextVar` per request or task, nested scopes add
upwards, and a child task adds to the scope it was created in.

## A connection held across external I/O

A high `pool.hold` is usually a session left open while the code waits on an
external API. `warn_hold_above_ms` logs every check-in above the limit:

```python
from sqlalchemy.ext.asyncio import AsyncEngine

from tempest_fastapi_sdk.db import PoolMetrics
from tempest_fastapi_sdk.metrics import MetricSink


def instrument(engine: AsyncEngine, sink: MetricSink) -> PoolMetrics:
    """Attach PoolMetrics, warning on connections held for more than 2 s."""
    meter = PoolMetrics(engine, sink=sink, warn_hold_above_ms=2000)
    meter.attach()
    return meter
```

The line goes to the `tempest_fastapi_sdk.db.pool_metrics` logger at
`WARNING` (change it with `level=`), with `pool_hold_ms` and
`pool_hold_limit_ms` in `extra`.

| Parameter | Default | What for |
| --- | --- | --- |
| `sink` | required | Destination of every series. |
| `sample_interval_s` | `5.0` | Interval between gauge samples. Zero or negative raises `ValueError`. |
| `warn_hold_above_ms` | `None` | `pool.hold` limit to log; `None` never warns. |
| `level` | `logging.WARNING` | Level of that line. |
| `labels` | `None` | Labels on every series, to tell engines apart (`{"db": "replica"}`). |

## SQLite and pools without counters

Only `QueuePool` (and `AsyncAdaptedQueuePool`, its subclass) has occupancy
counters. With `NullPool`, `StaticPool` or `SingletonThreadPool`,
`snapshot()` and `sample()` return `None` and no gauge is written;
`pool.wait` and `pool.hold` are still recorded, and `pool.timeouts` never
shows up, because those pools do not wait. That is the case of in-memory
SQLite, which SQLAlchemy builds on a `StaticPool`. File-backed SQLite uses
`AsyncAdaptedQueuePool` and gets every series. Tests:
`TestPoolsWithoutCounters` and `TestDatabaseManager` in
`tests/db/test_pool_metrics.py`.

!!! warning "One `PoolMetrics` per engine"
    `attach()` is idempotent on the same instance. Two `PoolMetrics` on the
    same engine record every series twice.

A sink that raises is logged on the `tempest.metrics` logger and never
reaches the code that asked for the connection.

**Recap:** `PoolMetrics(db.engine, sink=sink)` in the lifespan puts
occupancy, overflow, wait for a connection, timeouts and hold time in the
same sink as the other metrics; `track_pool_wait()` +
`current_pool_wait_ms()` give the wait of one specific request or task.

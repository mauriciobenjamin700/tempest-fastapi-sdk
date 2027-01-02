# 9. Detect slow queries

Use to log queries above a threshold with `SlowQueryLogger` and to count
each request's queries with `QueryCounter`.

Part of the [Database](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database.md) recipe.

`SlowQueryLogger` registers an engine listener and emits a log line for
every statement above a threshold. Attach it once at boot:

```python
# src/api/app.py — after db.connect()

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.db import SlowQueryLogger

from src.api.dependencies.resources import db


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Connect, instrument slow queries, then serve."""
    await db.connect()
    slow = SlowQueryLogger(db.engine, threshold_ms=200.0)
    slow.attach()
    yield
    await db.disconnect()
```

| Parameter | Default | What for |
| --- | --- | --- |
| `threshold_ms` | `500.0` | Statements at or above this duration are logged. |
| `level` | `logging.WARNING` | Level of the slow-query lines. |
| `log_parameters` | `False` | Includes bind params in the line. **Dev only** — they may carry PII. |
| `explain` | `False` | Runs `EXPLAIN` and appends the plan. Costs a round-trip per slow query. |

!!! danger "`log_parameters=True` in development only"
    Bind parameters may contain secrets and PII. Keep it `False` in
    production — the default is already safe.

## Count queries per request (N+1)

Use this when the problem is not one slow query but many fast ones: the N+1.
None of them crosses `threshold_ms`, so `SlowQueryLogger` sees nothing.
`QueryCounter` counts every statement and adds up its time in the scope of
the request (or task) it ran in:

```python
# src/api/app.py

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.api import AccessLogMiddleware
from tempest_fastapi_sdk.db import QueryCounter

from src.api.dependencies.resources import db


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Connect, count queries per request, then serve."""
    await db.connect()
    QueryCounter(db.engine, warn_above=50).attach()
    yield
    await db.disconnect()


app: FastAPI = FastAPI(lifespan=lifespan)
app.add_middleware(AccessLogMiddleware, include_query_count=True)
```

With `include_query_count=True`, the access log line gets two fields:

| Field | Type | What it is |
| --- | --- | --- |
| `query_count` | `int` | Statements the request executed, failed ones included. |
| `query_ms` | `float` | Sum of each statement's time inside the driver, in ms (three decimals). Fetching the rows afterwards is not included. |

A request that runs 20 `SELECT`s in one `AsyncDatabaseManager` session on
SQLite logs `query_count=21`: the `BEGIN` the manager issues at the start of
the session is a statement too. A request with no query logs `0` and `0.0`.
The default stays `include_query_count=False`, and then the line does not
change.

### Read the count from any layer

`current_query_stats()` returns a `QueryStats(count, total_ms)` for the
active scope, from any layer — service, repository, a test:

```python
from tempest_fastapi_sdk.db import QueryStats, current_query_stats


def log_budget() -> QueryStats:
    """Return the queries the current request ran so far."""
    stats: QueryStats = current_query_stats()
    return stats
```

Outside a scope (at boot, in a script without `track_queries`), the answer
is `QueryStats(count=0, total_ms=0.0)` and nothing is counted.

### Outside a request: `track_queries()`

Background tasks, CLI commands and queue consumers do not go through the
middleware. Open the scope with `track_queries()`:

```python
from tempest_fastapi_sdk.db import QueryStats, current_query_stats, track_queries


async def rebuild_report() -> QueryStats:
    """Run the job and return how many queries it issued."""
    with track_queries():
        await build_report()
        return current_query_stats()


async def build_report() -> None:
    """Placeholder for the job's real work."""
```

Each task that opens its own `track_queries()` sees only its own
statements, even when running concurrently. A task created **inside** a
scope (`asyncio.create_task`, `asyncio.gather`) counts toward that scope.
Nested scopes count upwards: the outer one also sees what the inner block
ran. Isolation between concurrent requests and tasks is covered by
`tests/db/test_query_counter.py` and `tests/api/test_access_log_query_count.py`.

### Budget warning

`warn_above=N` logs one line, once per scope, on the statement that takes
the count to `N + 1` — on the `tempest_fastapi_sdk.db.query_counter` logger,
at `WARNING` (change it with `level=`), with that statement's SQL and the
`query_count` and `query_budget` fields:

```text
query count exceeded 10 in one scope | SELECT 1
```

The SQL is the statement that broke the budget — in an N+1, one of those
running inside the loop. Bind parameters never go in.

| Parameter | Default | What for |
| --- | --- | --- |
| `warn_above` | `None` | Query budget per scope; `None` never warns. Negative raises `ValueError`. |
| `warn_repeated` | `None` | Runs of the same query, from the same lines, that trigger the warning. Below 2 raises `ValueError`. |
| `level` | `logging.WARNING` | Level of the warning line. |

### Which query repeats: `warn_repeated`

The budget says there were too many queries. `warn_repeated=N` says **which one** repeated
and where it came from. Turn it on in development, from the `.env`:

```python
# src/api/app.py

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.api import install_query_warning

from src.api.dependencies.resources import db
from src.core.settings import settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Connect the database and serve."""
    await db.connect()
    yield
    await db.disconnect()


app: FastAPI = FastAPI(lifespan=lifespan)
install_query_warning(app, db, **settings.query_warning_kwargs())
```

```bash
# .env
QUERY_WARN_REPEATED=3
```

`install_query_warning` opens one scope per request (`QueryScopeMiddleware`), attaches the
counter once the `lifespan` has started and detaches it at the end. It does not need the
access log. Without `QUERY_WARN_REPEATED`, the default, and in production
(`is_production()`), nothing is installed. The field comes from `DatabaseSettings`.

If you already attach a `QueryCounter`, pass `warn_repeated` to it instead of installing
another one, and open the scope with `app.add_middleware(QueryScopeMiddleware)`:

```python
from sqlalchemy.ext.asyncio import AsyncEngine

from tempest_fastapi_sdk.db import QueryCounter


def count_queries(engine: AsyncEngine, *, debug: bool) -> None:
    """Count the queries; in development, point at the one that repeats."""
    QueryCounter(engine, warn_above=50, warn_repeated=5 if debug else None).attach()
```

When a query reaches `N` runs from the same lines, one warning is logged, once per query
and scope:

```text
query repeated 5 times in one scope | SELECT users.id FROM users WHERE users.id = ? | at src/db/repositories/user.py:31 in get_by_id < src/services/order.py:41 in list_orders
```

- A scope has to be open: `QueryScopeMiddleware` (which `install_query_warning` adds),
  `AccessLogMiddleware(include_query_count=True)`, `SlowRequestMiddleware` or
  `track_queries()`.
- `current_repeated_queries()` returns the list for the current scope, and the
  [`SlowRequestMiddleware`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/http/slow-requests.md) sample carries it in
  `repeated_queries`.
- No value reaches the warning: parameters are not read, and literals in the SQL become `?`.
- In a test, [`assert_no_repeated_queries`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/testing/database.md#n1-in-a-test-assert_no_repeated_queries)
  fails instead of warning.

!!! note "Why not in production"
    To find the line, the counter reads the stack on every statement. Without
    `warn_repeated`, the default, the stack is never read.

!!! warning "One `QueryCounter` per engine"
    Two counters attached to the same engine count every statement twice.
    `attach()` is idempotent on the same instance; the problem is creating
    another one.

**Recap:** `SlowQueryLogger(db.engine, threshold_ms=...).attach()` in the
lifespan turns slow queries into actionable log lines, with optional
`EXPLAIN` to investigate plans. For the N+1,
`QueryCounter(db.engine).attach()` plus
`AccessLogMiddleware(include_query_count=True)` puts `query_count` and
`query_ms` on every access log line, and `current_query_stats()` reads the
same count from any layer. To only see the query that repeats,
`install_query_warning` and `QUERY_WARN_REPEATED=3` in the `.env`.

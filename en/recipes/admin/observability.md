# Observability pages

The SDK already measures per-route latency, the connection pool, the event
loop and external dependencies, and the admin already draws indicator pages
([`MetricsArea`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/admin/dashboard.md)). This recipe joins them: five ready-made
pages, with no schema and no service to write.

## What has to be measuring

Every page reads **latency windows** recorded in a
[`RedisLatencyStore`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-store.md). A card whose key nothing records
says "No data".

| Key | Recorded by |
| --- | --- |
| `http.request` | `LatencyMiddleware(sink=store)` |
| `pool.wait`, `pool.hold`, `pool.timeouts` | `PoolMetrics` |
| `loop.lag` | `LoopLagMonitor(sink=store)` |
| `dep.<name>` | `DependencyMetrics` |
| `tasks.<task>`, `tasks.wait_ms` | `TaskMetrics(sink=store)` |

## Mounting the panel

```python
from fastapi import FastAPI
from redis.asyncio import Redis

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.admin import (
    AdminSite,
    UserModelAuthBackend,
    api_performance_area,
    make_admin_router,
    runtime_area,
)
from tempest_fastapi_sdk.api import LatencyMiddleware
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.metrics import RedisLatencyStore


class OperatorModel(BaseUserModel):
    """Who signs in to the panel."""

    __tablename__ = "operators"


db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
redis: Redis = Redis.from_url("redis://127.0.0.1:6379/0")
store: RedisLatencyStore = RedisLatencyStore(redis, ttl_seconds=25 * 3600)

site: AdminSite = AdminSite(
    title="Operations",
    display_timezone="America/Sao_Paulo",
    metrics_areas=[
        api_performance_area(store),
        runtime_area(store, dependencies=["gateway_a"]),
    ],
)

app: FastAPI = FastAPI()
app.add_middleware(LatencyMiddleware, sink=store)
app.include_router(
    make_admin_router(
        site,
        db=db,
        auth_backend=UserModelAuthBackend(OperatorModel),
        secret_key="replace-with-a-secret-of-32-bytes-or-more",
    )
)
```

Start the store's flush loop in the lifespan (`store.start()` /
`await store.stop()`), as in the [store recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-store.md). The
pages live at `/admin/metrics/api-performance` and `/admin/metrics/runtime`,
in the **Metrics** section of the sidebar.

!!! warning "The store keeps 1 hour by default"
    `RedisLatencyStore` windows expire after `ttl_seconds` (3600 by default),
    so a 24 h page needs a larger `ttl_seconds`, as above. And
    `LatencyRollup.flush()` **deletes from Redis** what it consolidated, by
    default: in a service with a rollup, pass the rollup to every page
    (`api_performance_area(rollup)`). With `keep_windows=True` the store
    keeps serving the recent-hours pages, as long as `ttl_seconds` covers
    the period.

## History per day

The other two pages have the from/to filter and one bar per day, in the
site's `display_timezone`. Their natural source is the
[`LatencyRollup`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-rollup.md), which keeps the windows in the
database:

```python
from tempest_fastapi_sdk.admin import (
    AdminSite,
    api_history_area,
    resource_history_area,
)
from tempest_fastapi_sdk.metrics import LatencyRollup


def build_history_site(rollup: LatencyRollup) -> AdminSite:
    """Build the panel with the two history pages.

    Args:
        rollup (LatencyRollup): The service's rollup.

    Returns:
        AdminSite: The panel.
    """
    return AdminSite(
        display_timezone="America/Sao_Paulo",
        metrics_areas=[
            api_history_area(rollup, max_days=90),
            resource_history_area(rollup, dependencies=["gateway_a"]),
        ],
    )
```

!!! note "Rollup granularity"
    A window counts on the day it **starts**. With the default granularity
    (1 hour) that matches the local day in whole-hour zones; a granularity of
    1 day only matches a panel in UTC.

## Task ranking

When you want to know which background task is slow, failing or waiting in
the queue, `task_performance_area` reads what
[`TaskMetrics`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metric-sinks.md) records into the store: one
`tasks.<task>` key per task and `tasks.wait_ms` (label `task`) for the queue
wait. The names come from `source.keys("tasks.")` each time the page opens,
so a new task shows up without touching a list. Both the store and the
rollup work as the source, since both have `keys` (the protocol is
`KeyedLatencyWindowSource`).

```python
from tempest_fastapi_sdk.admin import AdminSite, task_performance_area
from tempest_fastapi_sdk.metrics import RedisLatencyStore
from tempest_fastapi_sdk.tasks import TaskMetrics


def build_task_site(store: RedisLatencyStore) -> tuple[TaskMetrics, AdminSite]:
    """Wire task metrics into the store and build the ranking page.

    Args:
        store (RedisLatencyStore): The store the API and the worker use.

    Returns:
        tuple[TaskMetrics, AdminSite]: The metrics, for
        `TaskQueue.enable_metrics`, and the panel.
    """
    metrics: TaskMetrics = TaskMetrics(
        sink=store, prometheus=False, measure_wait=True
    )
    site: AdminSite = AdminSite(
        locale="en",
        display_timezone="America/Sao_Paulo",
        metrics_areas=[task_performance_area(store)],
    )
    return metrics, site
```

The page lives at `/admin/metrics/task-performance`. With three runs
recorded through that `TaskMetrics` (`send_email` at 20 ms and, failing, at
30 ms; `build_report` at 800 ms) and one 400 ms wait, the cards read 3 runs,
a 33.3 % error rate, `build_report` (800 ms) ahead of `send_email`
(29.5 ms) among the slowest, `send_email` with 1 failure and a 400 ms wait
(`tests/admin/test_observability_tasks.py` pins the same path, from
`TaskMetrics` to the card).

* `tasks.wait_ms` and `tasks.schedule_delay_ms` hold the queue wait and the
  scheduler delay, not tasks: they stay out of the run rankings. The
  "Longest queue waits" card needs `TaskMetrics(measure_wait=True)`.
* With no failure in the period, the failures card says "No failures"
  instead of "No data".
* Each page load reads one key per task: the cost grows with the number of
  names.
* `namespace=` follows `TaskMetrics(namespace=)`, if you changed it.

## What each page shows

| Factory | URL | Cards |
| --- | --- | --- |
| `api_performance_area` | `/metrics/api-performance` | requests, error rate, p50/p95/p99, requests and p95 per hour, slowest and busiest routes |
| `runtime_area` | `/metrics/runtime` | pool wait and hold, timeouts, event loop lag, latency and errors per dependency |
| `api_history_area` | `/metrics/api-history` | requests, errors, p95/p99, three series per day, slowest routes |
| `resource_history_area` | `/metrics/resource-history` | pool, timeouts, event loop and dependencies per day |
| `task_performance_area` | `/metrics/task-performance` | runs, error rate, runs per hour, slowest, busiest, most failing and longest-waiting tasks |

Titles follow the site's `locale` (`"en"` or `"pt-BR"`); the URL is the same
in both. `title=` and `locale=` override them.

## Color limits

`thresholds=` replaces the limit of one field and keeps the others; a name the
page does not have raises `ValueError`.

```python
from tempest_fastapi_sdk.admin import (
    LatencyWindowSource,
    MetricsArea,
    Threshold,
    api_performance_area,
)


def strict_api_page(source: LatencyWindowSource) -> MetricsArea:
    """API page with a stricter p95.

    Args:
        source (LatencyWindowSource): A store or a rollup.

    Returns:
        MetricsArea: The page.
    """
    return api_performance_area(
        source,
        thresholds={"p95_ms": Threshold(200, 400, lower_is_better=True)},
    )
```

| Field | Default (green / yellow) |
| --- | --- |
| `error_rate` (API and tasks), `dep_<name>_error_rate` | 1 / 5 % |
| `p95_ms` | 500 / 1000 ms |
| `p99_ms` | 1000 / 2500 ms |
| `pool_wait_p95_ms` | 10 / 100 ms |
| `pool_timeouts` | 0 / 0 |
| `loop_lag_p95_ms` | 50 / 100 ms |
| `dep_<name>_p95_ms` | 500 / 2000 ms |

## Building your own page

The pieces are public and work with any `LatencyWindowSource`:

```python
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from tempest_fastapi_sdk.admin import (
    MetricPartition,
    MetricSeries,
    day_steps,
    ranking_from_windows,
    series_from_windows,
)
from tempest_fastapi_sdk.metrics import LatencyWindow, summarize_windows

zone: ZoneInfo = ZoneInfo("America/Sao_Paulo")
window: LatencyWindow = LatencyWindow(
    key="http.request",
    labels={"route": "/orders"},
    start=datetime(2026, 6, 10, 1, tzinfo=UTC),
    window_seconds=60,
    count=3,
    errors=0,
    sum_ms=1200.0,
    min_ms=400.0,
    max_ms=400.0,
    buckets={"500.0": 3},
)

series: MetricSeries = series_from_windows(
    [window],
    day_steps(date(2026, 6, 9), date(2026, 6, 10)),
    lambda summary: float(summary.count),
    zone,
)
ranking: MetricPartition = ranking_from_windows(
    [window], lambda s: s.p95_ms, lambda w: w.labels["route"]
)

print(series.points)
print(ranking.segments)
print(summarize_windows([window]).count_above(250))
```

It prints:

```text
[(datetime.date(2026, 6, 9), 3.0), (datetime.date(2026, 6, 10), 0.0)]
[('/orders', 400.0)]
3
```

* `series_from_windows` draws **every** step, zero where nothing ran,
  in the zone you pass: 01:00 UTC on June 10 is June 9 in São
  Paulo. `LatencyRollup.series` aligns in UTC and leaves empty steps out.
* `hour_steps(now, 24, zone)` gives the hourly steps.
* `LatencySummary.count_above(ms)` only accepts a band bound (`bounds=`,
  `DEFAULT_LATENCY_BUCKETS_MS` by default; pass `store.bounds_for(key)` if you
  changed them). A value inside a band raises `ValueError`, because the count
  would be approximate.

## What is not here

* **Task history per day**: the task ranking covers the last `hours`; a
  per-day page with a period filter you build with the rollup's
  `keys("tasks.")`, `day_steps` and `series_from_windows`.
* **Gauges** (`pool.in_use`, `queue.backlog`): the ready-made pages do not
  read gauges. The store keeps the last value; with `gauge_history_s` it also
  keeps a short history, which you read with `gauge_history()`
  ([Short history of a gauge](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-store.md#short-history-of-a-gauge)).

## Recap

* Five factories return a `MetricsArea`: pass them in `metrics_areas=`.
* The source is the store (TTL covering the period) or the rollup.
* Titles follow `locale`, days and hours follow `display_timezone`.
* With no measurement, the card says "No data".

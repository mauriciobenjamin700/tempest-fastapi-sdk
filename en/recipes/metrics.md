# Metrics

The SDK offers **two complementary metrics paths**:

1. **Prometheus RED/USE for HTTP** (`PrometheusMiddleware` + `make_prometheus_router`) — listens to every request, increments `http_requests_total` + a latency histogram + `http_requests_in_progress`, and exposes it all on `GET /metrics` in Prometheus text format ready to be scraped by your Prometheus / Grafana / Datadog.
2. **On-demand system snapshots** (`MetricsUtils`) — collects CPU / memory / disk / NVIDIA GPU stats for a custom endpoint (internal debug page, /oncall, etc.). No built-in Prometheus exporter — the goal is the instant snapshot.

Use **#1** in production always. Add **#2** when you need to inspect the host where the app runs.

What **users** do (orders per day, unique visitors, funnels) is kept in Redis, and it is [#4](#4-product-metrics-daily-counts-unique-visitors-and-funnels).

## #1 Prometheus HTTP — `[prometheus]` extra

Install with `[prometheus]` (pulls `prometheus-client`). The middleware measures every request; the router serves the scrape endpoint.

```bash
uv add "tempest-fastapi-sdk[prometheus]>=0.151.1"
```

```python
# src/api/app.py
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import (
    PrometheusMiddleware,
    make_prometheus_registry,
    make_prometheus_router,
    make_token_dependency,
)


def create_app(metrics_token: str) -> FastAPI:
    app = FastAPI(title="my-service")
    register_exception_handlers(app)

    registry = make_prometheus_registry()

    app.add_middleware(PrometheusMiddleware, registry=registry)
    app.include_router(
        make_prometheus_router(
            registry=registry,
            dependencies=[make_token_dependency(metrics_token)],
        )
    )
    return app
```

`make_prometheus_registry()` builds a per-app registry, which avoids
collisions with other global `prometheus-client` users.
`make_token_dependency(metrics_token)` gates the scrape behind a header:
without `X-Token`, or with the wrong value, `GET /metrics` answers `401`; with
`X-Token: <metrics_token>`, it answers `200`. The secret travels in the
header, never in the URL, so it stays out of access logs. Read
`metrics_token` from your `Settings`; don't hard-code it.

The `200` of a gated scrape carries `Cache-Control: no-store`, the header
`make_token_dependency` writes so no cache in front of the app keeps the
response. Up to the previous release it was lost, because the route returns a
`Response` of its own. The `401` goes out without it unless the app installs
[`DependencyHeadersMiddleware`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/http/body-cache.md#dependency-headers-on-a-route-that-returns-a-response).

!!! warning "Without `dependencies=`, `/metrics` is public"
    `make_prometheus_router` defaults to **no authentication at all**:
    `make_prometheus_router(registry=registry)` answers `200` to anyone who
    reaches the port, and the labels expose the service's route map. Mount
    it without `dependencies=` only when the port already sits on a private
    network that only Prometheus reaches.

!!! info "An empty secret fails the boot"
    Since 0.342.0, `make_token_dependency("")` raises `ValueError` when the
    dependency is built, instead of letting `GET /metrics` answer `200` with
    no header:

    ```text
    ValueError: make_token_dependency() got an empty secret, which would let every request through. Set TOKEN_SECRET (e.g. with `tempest secrets init`), or pass allow_unauthenticated=True for a local run nothing else reaches.
    ```

    A `METRICS_TOKEN` forgotten in the environment shows up at boot, not
    later. For a local run without the gate, pass
    `allow_unauthenticated=True`.

!!! info "Each `dependencies=` item is the function, or a ready `Depends(...)`"
    Pass the **bare** dependency (`[make_token_dependency(token)]`) — the
    router wraps it in `Depends` itself. An already-built `Depends(...)` /
    `Security(...)` is accepted too and attached as-is, never wrapped twice.
    What does **not** work is `require_x_token`: it is the imperative variant
    (`require_x_token(secret, token)`), and FastAPI would read `secret` and
    `token` from the **query string** — every scrape would turn into a
    `422`, and the only way through would be putting the secret in the URL.
    So the router refuses it at build time:

    ```text
    TypeError: require_x_token is not a FastAPI dependency: its 'secret' and 'token' parameters would be read from the query string. Pass make_token_dependency(secret) instead, which reads the X-Token header.
    ```

Done. After two requests to a `GET /api/users/{user_id}` route, `GET /metrics` with the header returns (an excerpt of the real output; the `..._created` lines and the remaining buckets are cut, and `in_progress` counts the scrape itself):

```text
# HELP http_requests_total HTTP requests by method, route template, and response status.
# TYPE http_requests_total counter
http_requests_total{method="GET",path="/api/users/{user_id}",status="200"} 2.0
...
# HELP http_request_duration_seconds HTTP request latency by method and route template (seconds).
# TYPE http_request_duration_seconds histogram
http_request_duration_seconds_bucket{le="0.005",method="GET",path="/api/users/{user_id}"} 2.0
...
http_request_duration_seconds_count{method="GET",path="/api/users/{user_id}"} 2.0
...
# HELP http_requests_in_progress HTTP requests currently being handled.
# TYPE http_requests_in_progress gauge
http_requests_in_progress{method="GET"} 1.0
```

Default buckets (`DEFAULT_LATENCY_BUCKETS`) cover 5ms → 10s — fits typical APIs. Override with `PrometheusMiddleware(registry=..., latency_buckets=(0.001, 0.005, 0.025, 0.1, 0.5, 2, 10))` when your workload is more granular.

!!! tip "Path normalization"
    The `path` label uses the route template (`/api/users/{user_id}`), not the concrete path, so cardinality doesn't explode with unique UUIDs. That comes from FastAPI/Starlette — no config needed on your end.

    A request that matches no route (every `404`) is recorded as `path="<unmatched>"`, and a method outside the standard set (`GET`, `HEAD`, `POST`, `PUT`, `PATCH`, `DELETE`, `OPTIONS`, `CONNECT`, `TRACE`) as `method="OTHER"`. No label takes a value the client chooses, so the series count stays bounded by routes × methods × statuses — an anonymous client inventing paths creates no new series.

### Scrape config

`prometheus.yml` — `http_headers` sends `X-Token` on every scrape, read from
a file so the secret stays out of the YAML:

```yaml
scrape_configs:
  - job_name: my-service
    metrics_path: /metrics
    http_headers:
      X-Token:
        files: ["/etc/prometheus/metrics_token"]
    static_configs:
      - targets: ["my-service:8000"]
```

Measured on Prometheus `v3.1.0`, scraping the app above: the job with
`http_headers` reports `up == 1`; an identical job without the block reports
`up == 0`, with `server returned HTTP status 401 Unauthorized` on the targets
page.

Or via compose (the `metrics_token` file holds the same value as
`METRICS_TOKEN`):

```yaml
services:
  my-service:
    image: ...
    environment:
      METRICS_TOKEN: ${METRICS_TOKEN}
    ports: ["8000:8000"]
  prometheus:
    image: prom/prometheus:v3.1.0
    volumes:
      - ./prometheus.yml:/etc/prometheus/prometheus.yml:ro
      - ./metrics_token:/etc/prometheus/metrics_token:ro
    ports: ["9090:9090"]
```

### Business metrics — `BusinessMetrics`

The middleware covers HTTP (RED). For **your domain** metrics — orders,
queue depth, job duration — use `BusinessMetrics`: a typed factory of
`Counter` / `Gauge` / `Histogram` bound to the **same** registry, so it
all shows up on the same `GET /metrics`.

```python
import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.api import BusinessMetrics, make_prometheus_registry

from src.db.models import UserModel

# In a service the session comes from `db.get_session_context()`; here, SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

elapsed = 0.42

repo = BaseRepository(session, model=UserModel)


registry = make_prometheus_registry()
metrics = BusinessMetrics(registry, namespace="shop")

orders = metrics.counter("orders_total", "Orders placed", labelnames=["status"])
queue = metrics.gauge("queue_depth", "Items in queue")
job = metrics.histogram("job_seconds", "Job duration", buckets=[0.1, 1, 10])

orders.labels(status="paid").inc()


async def main() -> None:
    """Run this example."""
    queue.set(await repo.count({"status": "pending"}))
    job.observe(elapsed)


asyncio.run(main())
```

Shows on `/metrics` as `shop_orders_total{status="paid"}`, `shop_queue_depth`,
`shop_job_seconds_bucket`. Creating the same name twice returns the **same**
metric (no `Duplicated timeseries` on reload/tests). Asking for a name already
taken by **another** type (`gauge("x")` after `counter("x")`) raises
`ValueError` naming both types, instead of handing back the cached `Counter`,
which then broke on `.set()` with `AttributeError`.

!!! note "No magic"
    The returned objects are the real `prometheus_client`
    `Counter`/`Gauge`/`Histogram` — `.inc()` / `.set()` / `.observe()` /
    `.labels(...)` behave as upstream documents. `BusinessMetrics` only binds
    them to the registry + namespace, hiding nothing.

## #2 System snapshots — `[metrics]` extra

`MetricsUtils` collects CPU, memory, disk and NVIDIA GPU usage via `psutil` + `pynvml`. Every method has a sync and an async variant (the async wrapper runs the same code via `asyncio.to_thread`). GPU sampling gracefully degrades to `[]` when `pynvml` or NVIDIA drivers are missing.

Install with `[metrics]`.

```python
# src/api/routers/system.py
from fastapi import APIRouter

from tempest_fastapi_sdk.utils import MetricsUtils, SystemMetricsDict

router = APIRouter()


@router.get("/system-metrics")
async def system_metrics() -> SystemMetricsDict:
    """JSON snapshot. NOT the Prometheus endpoint — that one is /metrics."""
    snapshot = await MetricsUtils.snapshot_async(disk_paths=["/", "/data"])
    return snapshot.to_dict()
```

!!! warning "Don't mount this at `/metrics`"
    This endpoint is **not** the Prometheus one — mounting it on the same path collides with `make_prometheus_router` when both are active. Use `/system-metrics`, `/admin/sysinfo`, or some restricted oncall prefix.

!!! warning "`MetricsUtils.cpu(interval=...)` blocks the event loop"
    The sync call spends `interval` seconds sampling — the `cpu_async` wrapper avoids the block by running in a thread. Always prefer `MetricsUtils.snapshot_async()` from handlers.

### Individual collectors

```python
import asyncio

from tempest_fastapi_sdk.utils import MetricsUtils


async def main() -> None:
    """Run this example."""
    snapshot = await MetricsUtils.snapshot_async(disk_paths=["/"])

    print(snapshot.cpu.percent, snapshot.memory.percent)
    for disk in snapshot.disks:
        print(disk.path, disk.percent)
    for gpu in snapshot.gpus:
        print(gpu.name, gpu.utilization_percent, gpu.memory_used_bytes)


asyncio.run(main())
```

Individual collectors are also available: `MetricsUtils.cpu(interval=...)`, `MetricsUtils.memory()`, `MetricsUtils.disk(path)`, `MetricsUtils.disks(paths)`, `MetricsUtils.gpus()` — plus their `*_async` variants. Each one returns a typed dataclass (`CPUMetrics`, `MemoryMetrics`, `DiskMetrics`, `GPUMetrics`, `SystemMetrics`) with a `to_dict()` helper for JSON serialization.

!!! warning "One disk: use `disk_async`, not `disks_async([path])`"
    The two variants treat a bad path in opposite ways, and the difference
    shows up exactly on a metrics endpoint:

    ```python
    import asyncio

    from tempest_fastapi_sdk.utils import DiskMetrics, MetricsUtils


    async def main() -> None:
        """Read the same missing path both ways."""
        empty = await MetricsUtils.disks_async(["/mnt/gone"])
        print(empty)  # [] — the error became a log line, the payload a gap

        try:
            disk: DiskMetrics = await MetricsUtils.disk_async("/mnt/gone")
        except FileNotFoundError as exc:
            print(f"propagated: {exc}")


    asyncio.run(main())
    ```

    `disks_async` logs and skips because the list is plural — one bad path
    should not take the other four down. For a single path that becomes silent
    absence: the dashboard shows "no disk" where there was a permission error
    or a mount that vanished. Callers passing several paths **and** wanting to
    fail ask for `disks(paths, strict=True)` (or `disks_async(paths, strict=True)`).

## #3 Periodic probes — CPU, memory, disk and Redis over time

`MetricsUtils` answers with the value of this instant. For a dashboard with
the series, three probes read on an interval and publish gauges to a
[`MetricSink`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metric-sinks.md), with the same idempotent `start()`/`stop()`
as `QueueBacklogProbe`:

| Probe | Gauges | Default interval | Extra |
| --- | --- | --- | --- |
| `HostResourceProbe` | `host.cpu_percent`, `host.memory_percent`, `host.disk_percent` | 60 s | `[metrics]` |
| `ProcessResourceProbe` | `process.cpu_percent`, `process.rss_bytes` (label `pid`) | 30 s | `[metrics]` |
| `RedisInfoProbe` | `redis.used_memory_bytes`, `redis.connected_clients` | 30 s | Redis client (`[cache]`) |

```python
# src/api/app.py
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis

from tempest_fastapi_sdk.metrics import (
    HostResourceProbe,
    ProcessResourceProbe,
    RedisInfoProbe,
    RedisLatencyStore,
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run the probes with the application."""
    redis = Redis.from_url("redis://localhost:6379/0")
    store = RedisLatencyStore(redis)
    probes = [
        HostResourceProbe(sink=store, disk_path="/", history=True),
        ProcessResourceProbe(sink=store, labels={"role": "api"}, history=True),
        RedisInfoProbe(redis, sink=store, history=True),
    ]
    store.start()
    for probe in probes:
        probe.start()
    yield
    for probe in probes:
        await probe.stop()
    await store.stop()
    await redis.aclose()


app = FastAPI(lifespan=lifespan)
```

`RedisInfoProbe` takes other fields with
`fields=(RedisInfoFieldEnum.MAXMEMORY, ...)`: `MAXMEMORY` (`0` means no
limit), `BLOCKED_CLIENTS` and `EVICTED_KEYS` (total since the server started).
It reads only the `INFO` sections those fields need. A cluster client is not
supported.

### History: `history=True`

A gauge keeps only the current value. With `history=True` the probe also
passes every reading to `sink.record()`, so `RedisLatencyStore` aggregates it
per window and [`LatencyRollup`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-rollup.md) keeps the hourly mean and
maximum in the table. To keep each reading (not the mean and maximum per
window) for the last hours, turn on `gauge_history_s` in the store
([Short history of a gauge](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-store.md#short-history-of-a-gauge)).

The value goes in unconverted: in `summarize("host.cpu_percent", ...)`, the
`mean_ms` and `max_ms` fields are in the unit of the gauge (percent, bytes,
clients), despite the suffix. Percentiles come from the store's bands; set
`buckets_ms` for one of these keys before using its p95.

!!! warning "Do not use `history=True` with `PrometheusSink`"
    `PrometheusSink` divides what `record` receives by 1000, because it reads
    the value as milliseconds. The gauge history already lives in the
    Prometheus server.

### One process or the machine

`MetricsUtils.process(pid=None)` reads one process (this one by default)
without blocking and returns `ProcessMetrics` (`cpu_percent`, `rss_bytes`,
`vms_bytes`, `num_threads`, `num_fds`, `pid`):

```python
from tempest_fastapi_sdk.utils import MetricsUtils, ProcessMetrics

MetricsUtils.process()
later: ProcessMetrics = MetricsUtils.process()
print(later.pid, later.cpu_percent, later.rss_bytes)
```

- `cpu_percent` is the use since the previous reading of the same PID, so the
  first call returns `0.0`. It is per core, as in `top`: four busy threads
  pass 100.
- For the same reason `HostResourceProbe` and `ProcessResourceProbe` wait one
  interval before their first reading. `RedisInfoProbe` reads as it starts.
- `num_fds` is `None` where the system does not report it (Windows).

!!! warning "In a container, `host.*` is the whole machine"
    `psutil` reads `/proc`, which knows nothing about the cgroup limit: in a
    container run with `--memory 256m --cpus 1` on a 24-CPU machine, it
    reported the 24 CPUs and the machine's total memory. For what your service
    uses, run `ProcessResourceProbe`.

!!! info "Several workers"
    Start `ProcessResourceProbe` in every worker: the `pid` label keeps the
    series apart. `HostResourceProbe` and `RedisInfoProbe` measure the same
    thing in all of them; in the gauge the last one wins, with no sum, and in
    the history the sample count grows with the number of workers.

A failed reading becomes one log line and the next round runs. `RedisInfoProbe`
logs only the class name of the error, without the URL or the password.

## #4 Product metrics — daily counts, unique visitors and funnels

How many orders per day? How many different people visited this week? How many of
those who started the sign-up finished it? `ProductMetrics` keeps those answers in
the Redis you already use, one key per day, and each day disappears by itself when
the retention ends.

The store takes a ready client (`redis.asyncio.Redis`). The example runs with
`fakeredis`:

```python
import asyncio
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk.metrics import DailySeries, ProductMetrics

ANA: str = "8c1f0e6b"
BIA: str = "d42a97c3"


async def main() -> None:
    """Record two days and read the interval."""
    metrics: ProductMetrics = ProductMetrics(
        FakeAsyncRedis(), retention_days=90, tz=ZoneInfo("America/Sao_Paulo")
    )
    today: date = metrics.today()
    yesterday: date = today - timedelta(days=1)

    await metrics.count("order.paid")
    await metrics.count("order.paid")
    orders: DailySeries = await metrics.counts("order.paid", yesterday, today)
    print([item.value for item in orders.days], orders.total)

    await metrics.unique("visit", ANA, yesterday)
    await metrics.unique("visit", ANA)
    await metrics.unique("visit", BIA)
    visits: DailySeries = await metrics.uniques("visit", yesterday, today)
    print([item.value for item in visits.days], visits.total)

    await metrics.journey("signup.started", ANA)
    await metrics.journey("signup.started", BIA)
    await metrics.journey("signup.finished", ANA)
    steps: list[str] = ["signup.started", "signup.finished"]
    for step in await metrics.funnel(steps, today, today):
        print(step.step, step.sessions, step.conversion)


asyncio.run(main())
```

```text
[0, 2] 2
[1, 2] 2
signup.started 2 1.0
signup.finished 1 0.5
```

- **`count`** adds one to the day. Without `day` it is today in the zone of `tz`
  (UTC by default).
- **`count(name, amount=7)`** adds 7 in one call *(v1.15.0+)*. It is how an
  average is kept: when the session buys, add how many searches it made, count
  the purchase under another name, and divide the two sums of the day. Below 1
  it raises `ValueError`.
- **`unique`** counts different people. Ana came on both days and counts once: the
  `total` is 2, not 3.
- **`journey`** records that a session reached a step, and `conversion` is the
  share of the first step.
- Reads include the first and the last day. A day without data comes as `0`.

### The identifier goes anonymized

`member` and `session` reach Redis as you passed them. Never send an IP, an e-mail
or a user id: send a keyed hash. For the IP it is
[`hash_client_ip`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/utilities.md#counting-without-storing-the-ip-hash_client_ip):

```python
from fastapi import FastAPI, Request
from redis.asyncio import Redis

from tempest_fastapi_sdk.metrics import ProductMetrics
from tempest_fastapi_sdk.utils import get_client_ip, hash_client_ip

SECRET: str = "replace-with-a-key-from-the-environment"
app: FastAPI = FastAPI()
metrics: ProductMetrics = ProductMetrics(Redis.from_url("redis://localhost:6379/0"))


@app.get("/landing")
async def landing(request: Request) -> dict[str, str]:
    """Count the visitor of the day without storing the IP."""
    ip: str = get_client_ip(request, trusted_header="x-real-ip")
    visitor: str | None = hash_client_ip(ip, SECRET, "visits")
    if visitor is not None:
        await metrics.unique("visit", visitor)
    return {"page": "landing"}
```

!!! warning "The purpose has no date here"
    With `"visits:2026-12-24"`, the same person has one hash per day. Each day is
    still right, but the `total` of the interval becomes the sum of the days.

### In the admin panel

The series comes ready for the cards: `series.points` is what `MetricSeries` takes,
and two intervals make a `MetricTrend`. This area shows the period the person
chooses, compared with the one before it:

```python
from datetime import date, timedelta

from pydantic import BaseModel, Field
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.admin import (
    AdminSite,
    DateRangeFilter,
    MetricsArea,
    MetricSeries,
    MetricTrend,
)
from tempest_fastapi_sdk.metrics import DailySeries, ProductMetrics

metrics: ProductMetrics = ProductMetrics(Redis.from_url("redis://localhost:6379/0"))


class OrdersSchema(BaseModel):
    per_day: MetricSeries = Field(title="Paid orders per day")
    trend: MetricTrend = Field(title="Paid orders in the period")


class OrdersService:
    def __init__(self, session: AsyncSession) -> None:
        self.session: AsyncSession = session

    async def collect(self, start: date, end: date) -> OrdersSchema:
        """Read the requested period and the one before it, of the same length."""
        length: timedelta = end - start + timedelta(days=1)
        current: DailySeries = await metrics.counts("order.paid", start, end)
        previous: DailySeries = await metrics.counts(
            "order.paid", start - length, end - length
        )
        return OrdersSchema(
            per_day=MetricSeries(current.points, kind="bar", show_total=True),
            trend=MetricTrend(value=current.total, previous=previous.total),
        )


site: AdminSite = AdminSite(
    title="Shop",
    metrics_areas=[
        MetricsArea(
            "Orders",
            OrdersSchema,
            provider=OrdersService,
            method="collect",
            date_range=DateRangeFilter(default_days=7, max_days=30),
        )
    ],
)
```

The trend card shows the total with the arrow and the change (`↑ +50.0%`). The
period filter and the other cards are in
[Dashboard: cards, indicators and map](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/admin/dashboard.md#period-fromto-on-the-page-date_range).

### Retention and failure

- Each day disappears at the end of the day, in UTC, plus `retention_days`: 90 by
  default, up to 3650. Writing again does not extend it.
- A day past the retention comes as `0`, and an interval longer than it raises
  `ValueError`. In the panel, keep `max_days` at up to half of `retention_days`:
  the card reads the period before it too.
- A write Redis refuses becomes a warning on the `tempest.metrics` logger, without
  the identifier, and the request goes on. A read that fails raises.
- Unique counts are an **estimate**: Redis keeps a HyperLogLog, not who came. The
  margin of error is on the
  [`tempest-common` page](https://mauriciobenjamin700.github.io/tempest-common/en/product-metrics/),
  where the code lives. `count` is exact.

### Testing without Redis

In unit tests, `FakeProductMetricsRedis` stands in for the Redis client without
requiring `fakeredis[lua]` or `lupa`. It runs the six Lua scripts from
`ProductMetrics` (including `batch()`) in memory, stores unique visitors and
funnel steps in a `set[str]` (exact counts rather than approximations), and
exposes readers so tests can inspect written state without building keys by
hand:

```python
import asyncio
from datetime import date

from tempest_fastapi_sdk.metrics import ProductMetrics
from tempest_fastapi_sdk.testing.fakes import FakeProductMetricsRedis


async def main() -> None:
    """Record and inspect metrics without running Redis."""
    redis: FakeProductMetricsRedis = FakeProductMetricsRedis()
    metrics: ProductMetrics = ProductMetrics(redis, prefix="app:metrics")
    today: date = metrics.today()

    await metrics.count("signup", amount=2)
    await metrics.unique("visitor", "hash-a")
    await metrics.journey("onboarding", "sess-1")

    assert redis.count("app:metrics", "signup", today) == 2
    assert redis.members("app:metrics", "visitor", today) == {"hash-a"}
    assert redis.members("app:metrics", "onboarding", today, kind="step") == {
        "sess-1"
    }
    assert redis.expires_at("app:metrics", "count", "signup", today) is not None


asyncio.run(main())
```

- `count(prefix, name, day)` returns the day's total (or `0`).
- `members(prefix, name, day, *, kind="unique")` returns a copy of the member
  `set` (`kind="step"` for `journey` steps).
- `expires_at(prefix, kind, name, day)` returns the Unix timestamp sent to
  `EXPIREAT` (or `None` if nothing was written for that day).

### Strict backfills and batched writes

On a request path, a Redis failure is logged on `tempest.metrics` and dropped so
metrics never fail the request. In a backfill that deletes a legacy key after
copying it, pass `strict=True` (on the constructor or per call) so write
failures propagate. To send several writes in one atomic round trip, use
`async with metrics.batch()`:

```python
import asyncio
from datetime import date

from tempest_fastapi_sdk.metrics import ProductMetrics
from tempest_fastapi_sdk.testing.fakes import FakeProductMetricsRedis


async def backfill_day(metrics: ProductMetrics, day: date, total: int) -> None:
    """Copy legacy counters while guaranteeing the Redis write landed."""
    async with metrics.batch(strict=True) as batch:
        batch.count("visits", day, amount=total)
        batch.unique("visitor", "hash-legacy-1", day)


async def main() -> None:
    """Run a strict batched backfill."""
    redis: FakeProductMetricsRedis = FakeProductMetricsRedis()
    metrics: ProductMetrics = ProductMetrics(redis, prefix="app:metrics", strict=True)
    today: date = metrics.today()
    await backfill_day(metrics, today, 42)
    print(redis.count("app:metrics", "visits", today))  # 42


asyncio.run(main())
```

## Recap

- **Path #1 (`[prometheus]`)** — `PrometheusMiddleware` + `make_prometheus_router` expose RED/USE series (`http_requests_total`, `http_request_duration_seconds`, `http_requests_in_progress`) on a scrape-ready `GET /metrics`. This is what you turn on in production — with `dependencies=[make_token_dependency(token)]`, because without it the endpoint is public.
- **Path #2 (`[metrics]`)** — `MetricsUtils` gives an instant CPU / memory / disk / GPU snapshot on a custom endpoint. No Prometheus exporter — it's the on-demand photo of the host.
- **Path #3** — `HostResourceProbe`, `ProcessResourceProbe` and `RedisInfoProbe` publish gauges to a `MetricSink`; with `history=True` the value also goes into the history.
- **Path #4** — `ProductMetrics` counts per day, estimates unique visitors and measures funnels in Redis, with a retention. `series.points` goes straight into the admin's `MetricSeries`, and the identifier always goes anonymized.

## Next steps

- [Observability](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/observability.md) — how to combine metrics with request-id, structured logging, and the typed `HTTPClient`.
- [Logging](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/logging.md) — structured logging, per-level files, and the `/logs` endpoint.

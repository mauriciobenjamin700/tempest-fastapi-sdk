# Per-route latency in Redis (multi-worker)

You want the admin panel to show how long each route takes: volume, errors,
minimum, p50, p95, p99 and maximum per time window, and which request was the
worst of the window (when it happened, what status it answered, who made it).
The API runs several uvicorn workers, and you have no Prometheus to query
with PromQL.

`PrometheusMiddleware` resolves the route template, but its registry is per
process: each worker keeps its own histogram. `RedisLatencyStore` merges every
worker into one histogram per window, in the Redis you most likely already
run, and `LatencyMiddleware` feeds it every request.

!!! info "Installation"
    The store only needs an async Redis client:
    `uv add "tempest-fastapi-sdk[cache]"` brings `redis`. In tests,
    `fakeredis` (with `lupa`, which runs the Lua scripts) works the same.

## Record and read

Use `record` to record a duration and `summarize` to read the summary of a
time range. `RedisLatencyStore` is a [`MetricSink`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metric-sinks.md):
`record` only accumulates in memory, with no I/O, and `flush` ships the
accumulated data to Redis.

```python
import asyncio
from datetime import UTC, datetime, timedelta

from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk.metrics import LatencySummary, RedisLatencyStore


async def main() -> None:
    """Two "workers" write to the same Redis; the summary reads both."""
    redis: FakeAsyncRedis = FakeAsyncRedis()
    worker_a: RedisLatencyStore = RedisLatencyStore(redis)
    worker_b: RedisLatencyStore = RedisLatencyStore(redis)
    for ms in range(1, 101):
        worker_a.record("http.request", float(ms), labels={"route": "/items"})
        worker_b.record(
            "http.request",
            float(ms + 100),
            outcome="error",
            labels={"route": "/items"},
            exemplar={"user_id": f"u-{ms}"},
        )
    await worker_a.flush()
    await worker_b.flush()

    now: datetime = datetime.now(UTC)
    summary: LatencySummary = await worker_a.summarize(
        "http.request",
        start=now - timedelta(minutes=5),
        end=now + timedelta(minutes=1),
        labels={"route": "/items"},
    )
    print(summary.count, summary.errors, summary.min_ms, summary.max_ms)
    print(summary.p50_ms, summary.p95_ms, summary.p99_ms)
    print(summary.max_exemplar)


asyncio.run(main())
```

Prints (run with `fakeredis` 2.37.1):

```text
200 100 1.0 200.0
100.0 190.0 198.0
{'user_id': 'u-100'}
```

Piece by piece:

* The two stores have separate buffers, like two workers. Each `flush` adds
  into the **same** Redis hash: `count` 200, `errors` 100.
* An `outcome` other than `"ok"` counts in `errors`.
* `min_ms` and `max_ms` are exact. The exemplar follows the maximum: the
  200 ms request was `u-100`'s.
* `p50_ms`, `p95_ms` and `p99_ms` are estimated from the histogram (see
  [Percentile precision](#percentile-precision)). The true values here would
  be 100.5, 190.5 and 198.5.
* `labels` filters series: every series carrying **all** the given pairs is
  merged. Without `labels`, every series of the key is.

!!! tip "Only flushed data shows up"
    `summarize` reads Redis. What is still in a worker's buffer shows up after
    that worker's next `flush` (every `flush_interval_s` seconds).

## The complete application

Use `LatencyMiddleware` to measure every HTTP route and the lifespan to start
and stop the periodic flush. The admin route reads one route's summary.

```python
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI, Request
from pydantic import JsonValue
from redis.asyncio import Redis

from tempest_fastapi_sdk.api import LatencyMiddleware
from tempest_fastapi_sdk.metrics import LatencyPoint, LatencySummary, RedisLatencyStore

redis: Redis = Redis.from_url("redis://localhost:6379/0")
store: RedisLatencyStore = RedisLatencyStore(
    redis,
    prefix="latency",
    window_seconds=60,
    flush_interval_s=5,
    buckets_ms={
        "http": (25, 50, 100, 250, 500, 1000, 2500, 5000, 10000),
        "dependency": (50, 100, 250, 500, 1000, 2500, 5000, 15000, 30000, 60000),
    },
    ttl_seconds=3600,
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Start the periodic flush and drain the buffer on shutdown."""
    store.start()
    try:
        yield
    finally:
        await store.stop()
        await redis.aclose()


def principal(request: Request) -> Mapping[str, JsonValue]:
    """Exemplar attributes: who made the request."""
    return {"principal_id": getattr(request.state, "user_id", None)}


app: FastAPI = FastAPI(lifespan=lifespan)
app.add_middleware(
    LatencyMiddleware,
    sink=store,
    attributes=principal,
    exempt_paths=("/health",),
)


@app.get("/items/{item_id}")
async def get_item(item_id: int, request: Request) -> dict[str, int]:
    """Any route; the middleware measures it by template."""
    request.state.user_id = "u-42"
    return {"id": item_id}


@app.get("/admin/latency")
async def route_latency(route: str, method: str = "GET", minutes: int = 15) -> LatencySummary:
    """Summary of one route over the last ``minutes`` minutes."""
    now: datetime = datetime.now(UTC)
    return await store.summarize(
        "http.request",
        start=now - timedelta(minutes=minutes),
        end=now,
        labels={"route": route, "method": method},
    )


@app.get("/admin/latency/series")
async def route_latency_series(route: str, minutes: int = 60) -> list[LatencyPoint]:
    """One point per window, for the chart."""
    now: datetime = datetime.now(UTC)
    return await store.series(
        "http.request",
        start=now - timedelta(minutes=minutes),
        end=now,
        labels={"route": route},
    )
```

What each part does:

* `store.start()` creates the task that calls `flush()` every
  `flush_interval_s` seconds. `await store.stop()` cancels it and drains the
  buffer one last time, so shutdown does not lose the last interval. Both
  calls can be repeated harmlessly.
* The middleware records each request under the `"http.request"` key, with
  `method` and `route` labels. The route is the **template**
  (`/items/{item_id}`), never the URL, so cardinality stays bounded by the
  routes that exist. A request that matched no route gets
  `route="<unmatched>"`.
* A `5xx` response records `outcome="error"`. A propagating exception is
  classified by `outcome_for_exception` (`error`, `timeout` or `cancelled`).
* Each request's exemplar carries `status`, `at` (request end, ISO-8601 UTC),
  `path` (the request path; *(v1.7.0+)* with the token of
  `/auth/password-reset/{token}` and its siblings replaced by `[REDACTED]`,
  because the store keeps the exemplar and `LatencyRollup` copies it into its
  table — `redact_capability_urls=False` turns that off), `request_id` when the response sets `X-Request-ID`,
  and whatever `attributes` returns. `attributes` runs after the response, so
  it sees the `request.state` your authentication dependency filled.
* `exempt_paths` (equality) and `exempt_prefixes` (prefix) are not measured.
* `LatencySummary` and `LatencyPoint` are dataclasses: FastAPI serializes
  them as the route response with no extra schema.

With three requests to `/items/{id}`, `GET /admin/latency?route=/items/{item_id}`
answered this (run with `TestClient` and `fakeredis`):

```json
{"count": 3, "errors": 0, "sum_ms": 2.59, "mean_ms": 0.86, "min_ms": 0.52,
 "p50_ms": 0.92, "p95_ms": 1.28, "p99_ms": 1.32, "max_ms": 1.33,
 "max_exemplar": {"status": 200, "at": "2026-12-21T19:36:24.118478+00:00",
                  "path": "/items/0", "principal_id": "u-42"},
 "buckets": {"25.0": 3}}
```

!!! warning "Protect the admin route"
    The summary exposes the route structure and the principal of the worst
    request. Mount the route behind admin authentication (for example, a
    `make_token_dependency` dependency).

The middleware takes any `MetricSink`: with a `PrometheusSink` or a
`FanOutSink(store, prometheus_sink)`, the same request goes to both.

## Bands per family

Use `buckets_ms` to give each kind of measurement its own bands. HTTP bands
(milliseconds to a few seconds) do not fit a slow external call or a task
that takes minutes.

The family is the part of the key before the first dot: `"http.request"` uses
`buckets_ms["http"]`, `"task.send_email"` uses `buckets_ms["task"]`. A full
key in `buckets_ms` wins over its family. A key matching neither uses
`default_buckets_ms` (5 ms to 10 s).

```python
from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk.metrics import RedisLatencyStore

store: RedisLatencyStore = RedisLatencyStore(
    FakeAsyncRedis(),
    buckets_ms={
        "http": (25, 50, 100, 250, 500, 1000, 2500, 5000, 10000),
        "task": (100, 500, 1000, 5000, 15000, 60000, 300000, 900000),
        "http.export": (1000, 5000, 30000, 120000),
    },
)
print(store.bounds_for("http.request")[-1])
print(store.bounds_for("http.export")[-1])
print(store.bounds_for("llm.chat")[-1])
```

Prints `10000.0`, `120000.0` and `10000.0`.

Every set gets an open `+Inf` band above its highest bound. Put the highest
bound **above the operation's timeout**: that way the p99 does not land in
the open band, where the estimate is bounded only by the maximum.

!!! tip "Other measurements in the same store"
    `timed(..., sink=store)` and `TaskMetrics(sink=store)` write to the same
    store, under `"<layer>.<op>"` and `"<namespace>.<task>"` keys. See
    [Metric sinks](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metric-sinks.md).

## Percentile precision

Percentiles are estimated by linear interpolation inside a band: the rank
`q * count` falls in one band, and the value is interpolated between that
band's lower and upper bound, as if its observations were spread evenly. The
band edges are clamped to the observed `min_ms` and `max_ms`.

So the error is at most the width of the band the percentile falls in. In the
first example, the 100 to 250 ms band gave a p95 of 190.0 for a true value of
190.5. Narrow bands around the latencies you care about give good answers; a
percentile in the `+Inf` band is bounded only by the maximum.

The function is pure and you can call it directly:

```python
from tempest_fastapi_sdk.metrics import estimate_percentile

buckets: list[tuple[float, int]] = [(10.0, 50), (20.0, 50)]
print(estimate_percentile(buckets, 0.5, min_ms=1.0, max_ms=20.0))
print(estimate_percentile(buckets, 0.99, min_ms=1.0, max_ms=20.0))
```

Prints `10.0` and `19.8`.

## List keys and gauge series

Use `keys(prefix)` and `gauges(key)` when the page does not know in advance
what exists: every `dep.*` dependency, every `tasks.<name>` job, every `pid`
writing `process.rss_bytes`.

```python
import asyncio

from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk.metrics import GaugeReading, RedisLatencyStore


class Clock:
    """A clock the example moves by hand."""

    def __init__(self) -> None:
        """Start at 2026-01-01T12:00:00Z."""
        self.now: float = 1_767_268_800.0

    def __call__(self) -> float:
        """Return the current epoch seconds."""
        return self.now


async def main() -> None:
    """List keys by prefix and read a gauge without knowing its labels."""
    clock: Clock = Clock()
    store: RedisLatencyStore = RedisLatencyStore(
        FakeAsyncRedis(), clock=clock, gauge_stale_after_s=60
    )
    store.record("dep.redis", 2.0)
    store.record("dep.openai", 900.0)
    store.record("tasks.send_email", 120.0)
    store.set_gauge("process.rss_bytes", 150e6, labels={"pid": "101"})
    await store.flush()

    clock.now += 120
    store.set_gauge("process.rss_bytes", 90e6, labels={"pid": "202"})
    await store.flush()

    print(await store.keys("dep."))
    print(await store.keys("tasks."))
    print(await store.gauge_keys())
    readings: list[GaugeReading] = await store.gauges("process.rss_bytes")
    for reading in readings:
        print(reading.labels, reading.value, reading.updated_at)


asyncio.run(main())
```

Prints:

```text
['dep.openai', 'dep.redis']
['tasks.send_email']
['process.rss_bytes']
{'pid': '202'} 90000000.0 2026-01-01 12:02:00+00:00
```

* `keys(prefix="")` returns, sorted, the keys with flushed windows that start
  with `prefix` (plain text, no wildcard). A key leaves the list when
  `delete_windows` removes its last window, or when its windows expire by the
  TTL.
* `gauges(key)` reads every series of the gauge and returns `GaugeReading`
  with `labels`, `value` and `updated_at`, the moment the worker called
  `set_gauge`. `gauge_keys(prefix)` lists the gauges, as `keys` lists window
  keys.
* `gauge_stale_after_s=60` says a series without a new value for more than
  60 s is stale: `gauge` and `gauges` leave it out, and every gauge flush
  deletes the stale series of the gauges it writes. That is what happened to
  `pid` 101 above.
* `gauges(key, stale_after_s=...)` applies another limit on read only,
  deleting nothing. `purge_stale_gauges(stale_after_s=...)` sweeps the gauges
  no worker writes any more and returns how many series it removed.

!!! warning "High-turnover labels"
    The `EXPIRE` covers the gauge's whole hash, and live workers renew it on
    every write. Without `gauge_stale_after_s`, every restart leaves the old
    `pid` in the hash forever. A label that changes per process (`pid`, pod
    hostname) calls for `gauge_stale_after_s`.

A series written by an SDK version that did not store the time yet comes back
with `updated_at=None` and never counts as stale.

## Short history of a gauge

Use `gauge_history_s` when the page needs to see a gauge **change**, not just
its value now: the task queue growing over the last 30 minutes, a process's
RSS climbing. The gauge still keeps only its last value; the history is a
separate series, with the time of each write.

```python
import asyncio

from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk.metrics import GaugeSample, RedisLatencyStore


class Clock:
    """A clock the example moves by hand."""

    def __init__(self) -> None:
        """Start at 2026-01-01T12:00:00Z."""
        self.now: float = 1_767_268_800.0

    def __call__(self) -> float:
        """Return the current time in epoch seconds."""
        return self.now


async def main() -> None:
    """Keep 30 minutes of backlog and read the queue growing."""
    clock: Clock = Clock()
    store: RedisLatencyStore = RedisLatencyStore(
        FakeAsyncRedis(), clock=clock, gauge_history_s=1800
    )
    for backlog in [0.0, 3.0, 12.0, 40.0]:
        store.set_gauge("queue.backlog", backlog, labels={"queue": "taskiq"})
        await store.flush()
        clock.now += 15

    history: list[GaugeSample] = await store.gauge_history(
        "queue.backlog", labels={"queue": "taskiq"}
    )
    for sample in history:
        print(sample.at.time(), sample.value)


asyncio.run(main())
```

Prints:

```text
12:00:00 0.0
12:00:15 3.0
12:00:30 12.0
12:00:45 40.0
```

* `gauge_history_s=1800` turns the history on: besides the current value,
  every `flush` writes one `(set_gauge time, value)` sample per series and
  drops the samples older than 1800 s. Without it (the default) nothing
  changes: only the last value stays in Redis.
* `gauge_history_max_samples` (default `DEFAULT_GAUGE_HISTORY_MAX_SAMPLES`,
  720) caps the samples per series, keeping the newest. The key has the same
  `ttl_seconds` as the others, refreshed on every write.
* `gauge_history(key, labels=..., since=...)` returns `GaugeSample` (`at`,
  `value`) oldest first; an empty list when there is nothing. The labels are
  exact, as in `gauge`; find them with `gauges(key)`. A reader (the admin
  page) can build the store without `gauge_history_s`: the samples the
  worker wrote come back the same.
* A series gets at most **one sample per `flush`**, the last value set before
  it. With `QueueBacklogProbe` every 15 s and the default 5 s flush, every
  broker read becomes a sample.

!!! info "Why not `sink.record()`"
    Recording the backlog as latency (the resource probes' `history=True`)
    gives mean and maximum per `window_seconds` window, not each reading,
    and pays for the window hash with its bands. Running 120 readings of
    three series (360 samples, 30 min at 15 s, with the real `time.time()`
    clock) against Redis 7.4, the latency path ran about 14 Redis commands
    per sample and took 24 944 bytes; the gauge history ran 4 (`ZADD`,
    `ZREMRANGEBYSCORE`, `ZREMRANGEBYRANK`, `EXPIRE`) inside the gauge's own
    Lua script, with no extra round trip, and took 18 752 bytes
    (`MEMORY USAGE`), about 52 bytes per sample.
    `LatencyRollup` is still the path for days of history.

The behaviour above is the one in `tests/metrics/test_redis_latency_gauge_history.py`.

## How Redis keeps the windows

This section explains what happens on `flush`, so you can size Redis and know
what survives a failure.

Each `(key, labels, window)` becomes a hash
`<prefix>:w:<key>:<start>|<labels>`, written by **one** atomic Lua script per
`flush`:

* `HINCRBY` on `count`, `errors` and each band (`le:25.0`, `le:+Inf`);
  `HINCRBYFLOAT` on `sum_ms`;
* `min_ms` and `max_ms` by compare-and-set; `max_exemplar` only changes along
  with the maximum;
* the TTL (`ttl_seconds`) is refreshed on every key touched.

That is why two workers flushing at the same time add up correctly: each
script runs to completion before the other. `tests/metrics/test_redis_latency.py`
proves it with two subprocesses writing to a `fakeredis.TcpFakeServer` over
TCP (400 observations, minimum and maximum from different workers) and with
ten stores flushing concurrently.

Windows are aligned to the epoch (`start = floor(t / window_seconds) *
window_seconds`) using the recording process's clock. Workers on hosts with
different clocks can file the same instant under neighbouring windows.

!!! warning "Redis failure"
    `record` never talks to Redis, so a slow or down Redis does not affect the
    response. A failed `flush` is logged on the `tempest.metrics` logger, and
    the unsent windows go back into the buffer. The buffer holds at most
    `max_buffered_series` windows (default 10 000); past that, the oldest is
    dropped and counted in `store.dropped_series`. A failure **after** the
    script ran (a timeout on the reply) can count that window twice when it is
    retried.

Reads touch several keys, so the store targets a standalone Redis (or a
single cluster slot, with a `{hash tag}` in `prefix`).

## Consolidate closed windows

Use `closed_windows` and `delete_windows` when a job copies windows somewhere
else (a history table) and then removes them from Redis.

```python
import asyncio
from datetime import UTC, datetime

from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk.metrics import LatencyWindow, RedisLatencyStore, summarize_windows


async def consolidate(store: RedisLatencyStore, before: datetime | None = None) -> int:
    """Copy closed windows elsewhere, and only then delete them."""
    moved: int = 0
    while windows := await store.closed_windows(before=before, limit=500):
        for window in windows:
            print(window.key, window.labels, window.start.isoformat(), window.count)
        await store.delete_windows(windows)
        moved += len(windows)
    return moved


async def main() -> None:
    """Record into an old window and consolidate."""
    clock_now: float = datetime(2026, 1, 1, 12, 0, 5, tzinfo=UTC).timestamp()
    store: RedisLatencyStore = RedisLatencyStore(FakeAsyncRedis(), clock=lambda: clock_now)
    store.record("http.request", 12.0, labels={"route": "/items"})
    store.record("task.send_email", 850.0)
    await store.flush()
    before: datetime = datetime(2026, 1, 1, 13, tzinfo=UTC)
    windows: list[LatencyWindow] = await store.closed_windows(before=before)
    print(summarize_windows(windows).count)
    print(await consolidate(store, before))


asyncio.run(main())
```

Prints:

```text
2
http.request {'route': '/items'} 2026-01-01T12:00:00+00:00 1
task.send_email {} 2026-01-01T12:00:00+00:00 1
2
```

* `closed_windows(before=None, limit=1000)` lists the windows of **every** key
  that ended by `before`. Without `before`, the cut-off is now minus twice
  `flush_interval_s`, so every worker has flushed those windows.
* Each `LatencyWindow` carries `key`, `labels`, `start`, `window_seconds`,
  `count`, `errors`, `sum_ms`, `min_ms`, `max_ms`, `max_exemplar` and
  `buckets` (count per band, keyed by the upper bound as text, `"+Inf"`
  included), all JSON-serializable.
* `delete_windows(windows)` removes **exactly what was read**. If a late flush
  added observations after the read, only the read amounts are subtracted and
  the remainder stays for the next read: nothing is lost or counted twice.
  Call it once per read, and only after your copy committed.
* `summarize_windows(windows)` does the same merge as `summarize`, over
  windows you kept elsewhere, and `summarize_steps(windows, 3600)`
  returns one `LatencyPoint` per hour, as `series` does.

To consolidate **without** emptying the store the recent pages read, use
`unrolled_windows` and `mark_rolled` instead of `closed_windows` and
`delete_windows`. The consolidated window gets `rolled:*` fields (how much of
it was consolidated), stays readable through `windows`/`summarize` and leaves
by the TTL. The next read returns only what arrived after the mark. The mark
applies only while the window still has the `rolled_count` it was read with,
so repeating `mark_rolled` with the same read changes nothing.
`LatencyRollup` does this with `keep_windows=True`
([Latency history in the database](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-rollup.md)).

## Ready-made collection: lifespan, edge and JSON report

Use this section to turn everything on at once — store, event loop monitor,
the wait in the proxy's queue — and read the result through a JSON route,
without writing a service or a schema.

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from redis.asyncio import Redis

from tempest_fastapi_sdk.api import (
    EdgeQueueMiddleware,
    LatencyMiddleware,
    RequestIDMiddleware,
    make_latency_router,
    principal_attributes,
)
from tempest_fastapi_sdk.core import LoopLagMonitor
from tempest_fastapi_sdk.metrics import PerformanceMetrics, RedisLatencyStore

redis: Redis = Redis.from_url("redis://localhost:6379/0")
store: RedisLatencyStore = RedisLatencyStore(redis, ttl_seconds=3600)
performance: PerformanceMetrics = PerformanceMetrics(
    store=store,
    monitors=[LoopLagMonitor(sink=store, block_threshold_ms=None)],
    enabled=True,
)


async def require_admin(x_admin_token: str = Header(default="")) -> None:
    """Let through only callers with the admin token."""
    if x_admin_token != "change-me":
        raise HTTPException(status_code=403)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Turn the whole collection on, and off in the right order."""
    async with performance.lifespan():
        yield
    await redis.aclose()


orders: APIRouter = APIRouter()


@orders.get("/{order_id}")
async def get_order(order_id: int, request: Request) -> dict[str, int]:
    """Any route, mounted under ``/api/orders``."""
    request.state.auth_user = {"id": 42}
    return {"id": order_id}


app: FastAPI = FastAPI(lifespan=lifespan)
app.include_router(orders, prefix="/api/orders")
app.include_router(
    make_latency_router(store, dependencies=[Depends(require_admin)]),
    prefix="/api/metrics",
)
app.add_middleware(RequestIDMiddleware)
app.add_middleware(
    LatencyMiddleware,
    sink=store,
    attributes=principal_attributes("auth_user"),
    exempt_prefixes=("/api/metrics",),
)
app.add_middleware(EdgeQueueMiddleware, sink=store)
```

What each piece does:

* `PerformanceMetrics` groups the collection. `start()` attaches the
  `counters` (`QueryCounter`, `PoolMetrics`), starts the `store` flush and
  the `monitors` (`LoopLagMonitor`); `stop()` shuts down in reverse — the
  monitors, then `store.stop()` (which drains the buffer into Redis), and the
  counters last. Both are idempotent, `lifespan()` (or `async with
  performance:`) composes them into the FastAPI or worker lifespan, and
  `enabled=False` turns both into no-ops, to measure what the instrumentation
  itself costs in a load test.
* `EdgeQueueMiddleware` reads `X-Request-Start` (nginx's `$msec`, with or
  without `t=`) and records the wait between the proxy and the process under
  `http.edge_queue`. A missing or malformed header, one in the future, or a
  wait above `max_ms` (60 s by default) is not a measurement and is left
  out. In nginx: `proxy_set_header X-Request-Start "t=${msec}";`. Add it
  last, so it is the outermost. The pure parser is `edge_queue_ms(header,
  now)`.
* `principal_attributes("auth_user")` is the ready `attributes` extractor:
  it reads `request.state.auth_user.id` (or `["id"]` for a dict) after the
  response and returns `{"user_id": <id or None>}`, without breaking on a
  public route. `id_field=` and `key=` change the names. The SDK does not
  store the principal on `request.state` by itself, so `state_attr` is the
  name your auth dependency uses.
* `make_latency_router(store, dependencies=[...])` mounts
  `GET /latency?minutes=N`: routes from the highest p95 down, the
  dependencies (read from `dep.<name>`) — without `dependency_names=`,
  every `dep.<name>` the store still holds, by name, found with
  `store.keys("dep.")` on each request; with the list, only those, in the
  given order and even without measurements (`count=0`) —,
  `pool_wait`, `pool_hold` and `loop_lag`. Each series carries `count`,
  `errors`, mean, p50, p95, p99, max and `worst_request_id` (the worst
  case's `request_id`, which leads to its log lines). A series without
  measurements is `null`. `minutes` is capped at `store.ttl_seconds // 60`
  (`max_minutes=` lowers the cap; above the TTL the factory refuses).

Running the example with `fakeredis` in place of Redis, three `GET
/api/orders/{id}` and a flush, the route answered `403` without the admin
header, and with it `?minutes=15` answered (numbers rounded here):

```json
{"minutes": 15, "start": "2026-12-23T15:55:44.830221Z", "end": "2026-12-23T16:10:44.830221Z",
 "routes": [{"count": 3, "errors": 0, "mean_ms": 0.774, "p50_ms": 1.044, "p95_ms": 1.809,
             "p99_ms": 1.877, "max_ms": 1.894,
             "worst_request_id": "201ea2ff-1544-440f-987b-1e37c8e92e3d",
             "method": "GET", "route": "/api/orders/{order_id}"}],
 "dependencies": [], "pool_wait": null, "pool_hold": null, "loop_lag": null}
```

!!! warning "The route exposes the route map"
    Without `dependencies=`, `make_latency_router` raises `ValueError` at
    construction. `allow_unauthenticated=True` is the named way out for a
    local environment nothing else reaches.

!!! note "The route template carries the `include_router` prefix"
    The recorded `route` is the full template (`/api/orders/{order_id}`),
    with the prefixes of `APIRouter(prefix=...)` and
    `include_router(prefix=...)`. On the FastAPI the SDK requires,
    `scope["route"].path` lacks those prefixes; the SDK reads the route's
    effective context with `tempest_fastapi_sdk.api.route_template(scope)`,
    which your code can use too. Series recorded before the fix keep the
    name without the prefix.

## Recap

* `RedisLatencyStore` is a `MetricSink`: `record` accumulates in memory and
  `flush` adds into Redis through one atomic Lua call per
  `(key, labels, window)`.
* `start()`/`await stop()` in the lifespan run the periodic flush and drain on
  shutdown.
* `LatencyMiddleware(sink=...)` records `http.request` with `method` and
  `route` (template), error for `5xx`, and an exemplar with status, time and
  whatever `attributes` returns.
* `summarize` returns count, errors, min, p50, p95, p99, max and the max's
  exemplar; `series` does the same step by step.
* `buckets_ms` gives bands per family; a percentile's error is at most the
  width of the band it falls in.
* `closed_windows` + `delete_windows` are the door to consolidating history;
  `unrolled_windows` + `mark_rolled` consolidate while keeping the windows in
  Redis.
* `keys(prefix)` lists the keys; `gauges(key)` lists a gauge's series with the
  time each was set, and `gauge_stale_after_s` expires a stale series.
* `gauge_history_s` keeps each gauge's short history, read with
  `gauge_history(key, labels=...)`.
* `PerformanceMetrics` starts and stops the collection in the right order;
  `EdgeQueueMiddleware` measures the proxy queue; `make_latency_router` serves
  the JSON report, behind `dependencies=`.

See also: [Metric sinks](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metric-sinks.md), [Metrics](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metrics.md) and
[Layer observability](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/layer-observability.md).

# Latency history in the database (rollup)

The [`RedisLatencyStore`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-store.md) keeps short windows (one minute)
for an hour or so. To answer "what was this route's p95 last month?" you need
to copy those windows into a table, aggregated at a coarser granularity (one
hour), and delete what is past the retention.

`LatencyRollup` does all three:

* `flush()` reads the closed windows from Redis, adds them to the hour's row
  (count, errors, sum, histogram bands, smallest minimum, largest maximum with
  the maximum's exemplar) and deletes them from Redis only after the commit;
* `purge()` deletes the summaries older than `retention_days` and, if you
  want, the individual samples (slow requests) by `created_at`;
* `summarize()` and `series()` answer from the table, in the same shape as
  the store.

!!! info "Installation"
    Nothing beyond what the store already needs: an async Redis client
    (`[cache]`) and your database driver (`[postgres]` or `[sqlite]`).

## The table

Compose `LatencySummaryMixin` with the SDK's `BaseModel`, which brings `id`,
`created_at` and `updated_at`:

```python
from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.metrics import LatencySummaryMixin


class RouteLatencyModel(BaseModel, LatencySummaryMixin):
    """One row per route and per hour."""

    __tablename__ = "route_latency"
```

The mixin declares `key`, `labels` (JSON), `labels_hash`, `window_start`,
`window_seconds`, `count`, `errors`, `sum_ms`, `min_ms`, `max_ms`,
`max_exemplar` (JSON), `buckets` (JSON) and the two columns of the
acknowledgement journal, `pending_windows` (JSON) and `ack_pending`.

* The row's identity is `(key, labels_hash, window_start)`, with a unique
  constraint. `labels_hash` is the SHA-256 of the labels' canonical JSON
  (`canonical_labels_hash`, sorted keys, no spaces). A unique constraint on
  the JSON column itself does not work: PostgreSQL's `json` type has no
  equality operator, and JSON text changes with key order. A 64-character
  string compares the same on SQLite and PostgreSQL.
* There is an index on `(key, window_start)` for reads, on `window_start` for
  the retention and on `ack_pending` for the journal.
* Generate the migration with Alembic as usual
  (`tempest db revision -m "route latency"`).

## Consolidate and read

Use `flush` to move the closed windows and `summarize`/`series` to read. The
example below runs on `fakeredis` and in-memory SQLite; the clock injected
into the store simulates three hours of traffic.

```python
import asyncio
from datetime import UTC, datetime, timedelta

from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.metrics import (
    LatencyPoint,
    LatencyRollup,
    LatencySummary,
    LatencySummaryMixin,
    RedisLatencyStore,
)


class RouteLatencyModel(BaseModel, LatencySummaryMixin):
    """One row per route and per hour."""

    __tablename__ = "route_latency"


class Clock:
    """Settable clock, to simulate time passing."""

    def __init__(self, now: datetime) -> None:
        """Start at ``now``."""
        self.now: datetime = now

    def __call__(self) -> float:
        """Return the current instant in epoch seconds."""
        return self.now.timestamp()


async def main() -> None:
    """Record three hours of latency, consolidate, and read it back from the table."""
    db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    begin: datetime = datetime(2026, 3, 2, 9, tzinfo=UTC)
    clock: Clock = Clock(begin)
    store: RedisLatencyStore = RedisLatencyStore(
        FakeAsyncRedis(), clock=clock, ttl_seconds=6 * 3600
    )
    for minute in range(0, 180, 5):
        clock.now = begin + timedelta(minutes=minute)
        for ms in (12.0, 40.0, 95.0, 180.0 + minute):
            store.record(
                "http.request",
                ms,
                outcome="error" if ms > 300 else "ok",
                labels={"route": "/items"},
                exemplar={"minute": minute},
            )
    await store.flush()
    from_redis: LatencySummary = await store.summarize(
        "http.request", start=begin, end=begin + timedelta(hours=3)
    )

    clock.now = begin + timedelta(hours=3, minutes=1)
    rollup: LatencyRollup = LatencyRollup(
        store=store,
        model=RouteLatencyModel,
        db=db,
        granularity=timedelta(hours=1),
        retention_days=365,
    )
    print("consolidated:", await rollup.flush())
    print("again:", await rollup.flush())

    from_table: LatencySummary = await rollup.summarize(
        "http.request", start=begin, end=begin + timedelta(hours=3)
    )
    print("same as Redis:", from_table == from_redis)
    print(
        from_table.count,
        from_table.errors,
        round(from_table.p95_ms or 0.0, 1),
        from_table.max_exemplar,
    )
    points: list[LatencyPoint] = await rollup.series(
        "http.request", start=begin, end=begin + timedelta(hours=3)
    )
    for point in points:
        print(
            point.start.isoformat(),
            point.summary.count,
            round(point.summary.p99_ms or 0.0, 1),
        )
    await db.disconnect()


asyncio.run(main())
```

Prints (run with `fakeredis` 2.37.1):

```text
consolidated: 36
again: 0
same as Redis: True
144 11 319.0 {'minute': 175}
2026-03-02T09:00:00+00:00 48 229.6
2026-03-02T10:00:00+00:00 48 292.6
2026-03-02T11:00:00+00:00 48 344.8
```

Piece by piece:

* `granularity=timedelta(hours=1)` groups the one-minute windows into
  one-hour rows, aligned to the epoch in UTC. It must be a multiple of the
  store's `window_seconds`, so no window falls into two rows; otherwise the
  constructor raises `ValueError`.
* The second `flush` returns `0`: Redis has no closed window left, so running
  it again adds nothing.
* `summarize` reads from the table and returns a `LatencySummary` **equal**
  to what the store returned for the same data: each row becomes a
  `LatencyWindow` and goes through the same `summarize_windows`, so the
  percentiles come from the same computation over the merged histogram (see
  [Percentile precision](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-store.md#percentile-precision)).
* `series` groups by step; without `step_seconds`, the step is the
  granularity. With `step_seconds=86400` you get one point per day.
* `labels` filters as in the store: the series that carry every requested
  pair are included.

!!! warning "The store's TTL bounds how late the flush can run"
    The store keeps each window for `ttl_seconds` (3600 by default). Schedule
    `flush` well within that (every 5 minutes, for instance): a window that
    expires before the `flush` never reaches the table.

!!! tip "A long period does not stall the loop"
    `windows` selects only the columns `LatencyWindow` uses and reads in
    batches of 500 rows (`READ_PARTITION_ROWS`), yielding to the event loop
    between batches; `summarize` and `series` merge the windows in
    `asyncio.to_thread` from 2000 on (`THREAD_MERGE_MIN_WINDOWS`). With 43 200
    rows (20 routes, 90 days, hourly) in an in-memory SQLite, the longest gap
    without the loop running went from 0.65–0.73 s to about 0.04 s, on the
    same machine, three reads of each; what is left is Python's
    oldest-generation garbage collection. `TestLongReads` in
    `tests/metrics/test_rollup_keep.py` reads that volume and fails if the loop
    spends more than 0.5 s of CPU without yielding.

## What happens if the process dies halfway

`flush` has three steps per batch: the commit to the table, the
`delete_windows` on Redis, and clearing the journal. In the same commit that
adds the windows, it writes to each row's `pending_windows` the windows that
row received, and sets `ack_pending`. Every `flush` starts by replaying the
`delete_windows` of the marked rows.

* **Died before the commit:** nothing was written or deleted; the next
  `flush` reads the same windows.
* **Died after the commit, before the delete:** the next `flush` replays the
  delete from the journal and only then reads Redis. The windows are not
  added again. `TestCrash.test_crash_before_delete_does_not_double_count` in
  `tests/metrics/test_rollup.py` breaks `delete_windows` and checks that the
  row still holds 8 observations after the second `flush`; with the journal
  replay switched off, the same test fails because the second `flush`
  consolidates the 4 windows again.
* **Died after the delete, before clearing the journal:** the next `flush`
  replays a delete of windows that no longer exist, which changes nothing
  (`test_crash_after_delete_replays_harmlessly`). The exception is a worker
  flushing new observations **into the same Redis window** in that gap: the
  replayed delete removes them without consolidating. That takes a crash at
  exactly that point and a write to a window that was already closed.

`delete_windows` removes exactly what was read, so observations a late worker
added to a window after the read stay for the next `flush`
(`test_late_flush_between_read_and_delete`).

!!! warning "One flush at a time"
    Two concurrent `flush` calls read the same windows and both add them.
    Calls on the same instance are already serialized by an `asyncio.Lock`;
    across processes, schedule it through the SDK scheduler with a lease
    (`tq.lifespan(scheduler=True)`), which fires each schedule once even with
    several replicas.

## Keep the windows in Redis

Use `keep_windows=True` when the same store serves the page over the last
hours (read from Redis) and the months of history (read from the table).
Without it, `flush` deletes from Redis every window it consolidates, and the
recent page goes empty.

The example also uses the engine and the `async_sessionmaker` the service
already has, and lists the table's keys:

```python
import asyncio
from datetime import UTC, datetime

from fakeredis import FakeAsyncRedis
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.metrics import (
    LatencyRollup,
    LatencySummary,
    LatencySummaryMixin,
    RedisLatencyStore,
)


class RouteLatencyModel(BaseModel, LatencySummaryMixin):
    """One row per route and per hour."""

    __tablename__ = "route_latency"


class Clock:
    """A clock the example moves by hand."""

    def __init__(self) -> None:
        """Start at 2026-01-01T12:00:05Z."""
        self.now: float = 1_767_268_805.0

    def __call__(self) -> float:
        """Return the current epoch seconds."""
        return self.now


async def main() -> None:
    """Consolidate while keeping the windows in Redis, on the service engine."""
    engine: AsyncEngine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    session_maker: async_sessionmaker[AsyncSession] = async_sessionmaker(
        engine, expire_on_commit=False
    )

    clock: Clock = Clock()
    store: RedisLatencyStore = RedisLatencyStore(FakeAsyncRedis(), clock=clock)
    rollup: LatencyRollup = LatencyRollup(
        store=store, model=RouteLatencyModel, db=session_maker, keep_windows=True
    )
    for ms in (10.0, 20.0, 30.0):
        store.record("http.request", ms, labels={"route": "/items"})
    store.record("tasks.send_email", 850.0)
    await store.flush()

    clock.now += 3600
    print(await rollup.flush(), await rollup.flush())

    start: datetime = datetime(2026, 1, 1, 12, tzinfo=UTC)
    end: datetime = datetime(2026, 1, 1, 13, tzinfo=UTC)
    recent: LatencySummary = await store.summarize("http.request", start=start, end=end)
    history: LatencySummary = await rollup.summarize("http.request", start=start, end=end)
    print(recent.count, history.count)
    print(await rollup.keys("tasks."))
    await engine.dispose()


asyncio.run(main())
```

Prints:

```text
2 0
3 3
['tasks.send_email']
```

* With `keep_windows=True`, `flush` reads `unrolled_windows` and calls
  `mark_rolled` instead of `delete_windows`: the consolidated window stays
  marked in Redis, readable through the store, and leaves by the TTL. The
  second `flush` returns `0`, and the store and the table answer the same 3
  observations.
* An observation that reaches an already marked window is consolidated by the
  next `flush`, into the same table row, once
  (`test_late_observation_lands_in_the_same_row`).
* The mark is written to the journal with the commit. A crash between the
  commit and the mark: the next `flush` replays the mark and does not add
  again (`test_crash_between_commit_and_mark_does_not_duplicate`). A crash
  after the mark: replaying it changes nothing, because it applies only while
  the window still has the `rolled_count` it was read with
  (`test_crash_after_mark_replays_harmlessly`). Both live in
  `tests/metrics/test_rollup_keep.py`.
* Every `flush` reads each closed window still in Redis, marked or not, so
  its cost follows the store's `ttl_seconds`.
* `db=` takes the SDK's `AsyncDatabaseManager` or the service's
  `async_sessionmaker`, adopted through
  `AsyncDatabaseManager.from_session_maker`: same engine, same pool, and the
  tests' in-memory SQLite is the same database. To adopt just the engine, use
  `AsyncDatabaseManager.from_engine(engine)`. The adopted manager creates no
  engine on `connect()` and does not close it on `disconnect()`, because it
  belongs to the service.
* `keys(prefix, start=..., end=...)` runs a `SELECT DISTINCT key` on the
  table, filtered by the prefix (plain text: `%` and `_` match themselves)
  and the period.

## The complete application

Use `TaskQueue` to schedule `flush` every 5 minutes and `purge` once a day,
an admin route that reads `series`, and an admin panel metrics area
(`MetricsArea`) fed by the same series.

```python
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta

from fastapi import Depends, FastAPI
from pydantic import BaseModel as Schema
from pydantic import Field
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.admin import (
    AdminSite,
    DateRangeFilter,
    MetricSeries,
    MetricsArea,
)
from tempest_fastapi_sdk.metrics import (
    LatencyPoint,
    LatencyRollup,
    LatencySummaryMixin,
    RedisLatencyStore,
)
from tempest_fastapi_sdk.tasks import TaskQueue


class RouteLatencyModel(BaseModel, LatencySummaryMixin):
    """Latency summary: one row per route and per hour."""

    __tablename__ = "route_latency"


class SlowRequestModel(BaseModel):
    """Individual slow-request sample, kept for 30 days."""

    __tablename__ = "slow_requests"


db: AsyncDatabaseManager = AsyncDatabaseManager("postgresql+asyncpg://app@db/app")
redis: Redis = Redis.from_url("redis://localhost:6379/0")
store: RedisLatencyStore = RedisLatencyStore(redis, window_seconds=60, ttl_seconds=3600)
rollup: LatencyRollup = LatencyRollup(
    store=store,
    model=RouteLatencyModel,
    db=db,
    granularity=timedelta(hours=1),
    retention_days=365,
    sample_model=SlowRequestModel,
    sample_retention_days=30,
)

tq: TaskQueue = TaskQueue.redis("redis://localhost:6379/1", resources=[db])


tq.schedule_rollup(rollup)


async def task_queue() -> AsyncIterator[TaskQueue]:
    """Open the queue and run the scheduler in the web process, behind a lease."""
    async with tq.lifespan(scheduler=True) as queue:
        yield queue


app: FastAPI = FastAPI(dependencies=[Depends(task_queue, scope="lifespan")])


class LatencyPointSchema(Schema):
    start: datetime
    count: int
    errors: int
    p50_ms: float | None
    p95_ms: float | None
    p99_ms: float | None
    max_ms: float | None


@app.get("/admin/latency/series")
async def latency_series(
    route: str, days: int = 7
) -> list[LatencyPointSchema]:
    """Hourly series of one route over the last ``days`` days."""
    end: datetime = datetime.now(UTC)
    points: list[LatencyPoint] = await rollup.series(
        "http.request",
        start=end - timedelta(days=days),
        end=end,
        labels={"route": route},
    )
    return [
        LatencyPointSchema(
            start=point.start,
            count=point.summary.count,
            errors=point.summary.errors,
            p50_ms=point.summary.p50_ms,
            p95_ms=point.summary.p95_ms,
            p99_ms=point.summary.p99_ms,
            max_ms=point.summary.max_ms,
        )
        for point in points
    ]


class LatencyMetricsSchema(Schema):
    p95: MetricSeries = Field(title="p95 per day (ms)")
    volume: MetricSeries = Field(title="Requests per day")


class LatencyMetricsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def collect(self, start: date, end: date) -> LatencyMetricsSchema:
        points: list[LatencyPoint] = await rollup.series(
            "http.request",
            start=datetime.combine(start, time.min, UTC),
            end=datetime.combine(end + timedelta(days=1), time.min, UTC),
            step_seconds=86400,
        )
        return LatencyMetricsSchema(
            p95=MetricSeries(
                [(p.start.date(), p.summary.p95_ms or 0.0) for p in points],
                unit="ms",
            ),
            volume=MetricSeries(
                [(p.start.date(), float(p.summary.count)) for p in points],
                kind="bar",
                show_total=True,
            ),
        )


site: AdminSite = AdminSite(
    title="Operations",
    metrics_areas=[
        MetricsArea(
            "Latency",
            LatencyMetricsSchema,
            provider=LatencyMetricsService,
            method="collect",
            date_range=DateRangeFilter(default_days=7, max_days=90),
        )
    ],
)
```

* `tq.schedule_rollup(rollup)` registers the tasks `latency_rollup:flush`
  (every 5 min) and `latency_rollup:purge` (at midnight UTC); tune with
  `flush_cron=`, `purge_cron=` (`None` registers no purge),
  `cron_offset=` and `name=`, one per rollup on the same queue.
  `tq.lifespan(scheduler=True)` runs the scheduler in the web process
  behind a Redis lease, so only one replica schedules.
* `purge()` deletes the `route_latency` rows whose `window_start` is older
  than `retention_days` (the period the row describes, so consolidating an old
  period late does not extend its life) and the `slow_requests` rows whose
  `created_at` is older than `sample_retention_days`.
* The `/admin/latency/series` route returns one point per hour, with p50,
  p95, p99 and maximum.
* In the admin panel, `LatencyMetricsService.collect` receives the
  `DateRangeFilter` period and builds two `MetricSeries` with
  `step_seconds=86400`: the p95 per day as a line and the volume per day as
  bars.

## Retention for any table

Use `purge_older_than` to apply retention to any table with a UTC date
column, not only the rollup's:

```python
import asyncio
from datetime import UTC, datetime, timedelta

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.db import purge_older_than


class AuditTrailModel(BaseModel):
    """Audit trail kept for 90 days."""

    __tablename__ = "audit_trail"


async def main() -> None:
    """Write ten rows, one per day, and delete those older than three days."""
    db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    now: datetime = datetime(2026, 6, 1, tzinfo=UTC)
    async with db.transaction() as session:
        for days in range(10):
            session.add(AuditTrailModel(created_at=now - timedelta(days=days, hours=1)))
    deleted: int = await purge_older_than(
        db, AuditTrailModel, "created_at", days=3, batch_size=2, now=now
    )
    print(deleted)
    await db.disconnect()


asyncio.run(main())
```

Prints:

```text
7
```

* It deletes by primary key in batches of `batch_size`, each batch in its own
  transaction; no batch holds the table for long.
* If it dies halfway, the committed batches stay deleted and the rest stays
  in place; running it again finishes the job.
* The column can be `UtcDateTime` or `NaiveUtcDateTime` (the `BaseModel`
  `created_at` is one) or `DateTime(timezone=True)`, which get the UTC
  cut-off with its offset. A `DateTime` column without time zone
  (`TIMESTAMP WITHOUT TIME ZONE`) gets the same instant without offset, in
  UTC, because asyncpg refuses an aware value there; its values must be UTC
  (`test_naive_column_gets_a_naive_cutoff` in `tests/db/test_retention.py`).
* `db=` also takes the service's `async_sessionmaker`.
* With no broker to schedule it,
  [`run_periodically`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/background-tasks.md#delete-old-rows-every-day) calls
  the purge every day inside the service itself.

## Recap

* `LatencySummaryMixin` gives the columns, the unique constraint on
  `(key, labels_hash, window_start)` and the indexes.
* `LatencyRollup.flush()` consolidates at the chosen granularity, writes the
  journal in the same commit and only then deletes from Redis; a crash
  between the commit and the delete counts nothing twice.
* `summarize()` and `series()` read from the table with the store's math, in
  batches, without stalling the loop over a long period.
* `keep_windows=True` marks instead of deleting, so recent pages keep reading
  the store; `keys()` lists the table's keys; `db=` takes the service's
  `async_sessionmaker`.
* `purge()` applies `retention_days` to the summaries and
  `sample_retention_days` to the samples; `purge_older_than` does the same for
  any table.
* Schedule `flush` and `purge` with `tq.schedule_rollup` and the scheduler lease.

See also: [Latency per route in Redis](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-store.md),
[Queues and tasks](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/queue-tasks.md) and
[Admin panel: dashboard](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/admin/dashboard.md).

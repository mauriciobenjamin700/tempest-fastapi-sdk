# Task reliability and observability

Use to turn on typed retry, dead-letter, per-task Prometheus metrics and the dead-letter panel in the admin.

Part of the [Queues and Tasks](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/queue-tasks.md) recipe.

A worker-only task needs three things TaskIQ has but scatters: **retry**, **dead-letter**, and **metrics**. `TaskQueue` exposes all three as opt-in middleware — call them **before `connect()`**, and nothing touches the broker's middleware API.

## Typed retry

`RetryPolicy` carries the retry config as labels; `enable_retries()` installs the TaskIQ middleware that reads them:

```python
from tempest_fastapi_sdk.tasks import RetryPolicy, TaskQueue

tq: TaskQueue = TaskQueue.rabbitmq("amqp://guest:guest@localhost:5672/")
tq.enable_retries(default_max_retries=3)


@tq.task(name="reports:nightly", retry=RetryPolicy(max_retries=5))
async def nightly() -> None:
    ...   # re-run up to 5x on error
```

## Dead-letter — where terminal failures go

When a task fails **with no retry configured**, or after its retries are exhausted, the call goes to your `DeadLetterSink` exactly once. The target is yours — a `MessageBroker` channel, a DB row, an alert. The SDK assumes no backend:

```python
from tempest_fastapi_sdk.tasks import DeadLetter, TaskQueue

from src.queue import mq


tq: TaskQueue = TaskQueue.rabbitmq("amqp://guest:guest@localhost:5672/")


async def to_dlq(dead_letter: DeadLetter) -> None:
    await mq.publish("tasks.dead", {
        "task": dead_letter.task_name,
        "args": dead_letter.args,
        "error": str(dead_letter.exception),
        "retries": dead_letter.retries,
    })


tq.dead_letter(to_dlq, default_max_retries=3)
```

Any `async` function taking a `DeadLetter` is a sink, whatever you name the parameter — `async def to_dlq(letter: DeadLetter)` passes mypy and basedpyright alike.

!!! tip "Pair it with retry"
    Pass the **same** `default_max_retries` to `enable_retries` and `dead_letter` so the "retries exhausted" point lines up for tasks that set no explicit `max_retries`. Install order does not matter — the dead-letter middleware decides on its own, by reading the message labels and looking for the retry middleware on the broker.

!!! warning "Without `enable_retries()`, the first failure is the last"
    A task with a `RetryPolicy` is only repeated with `tq.enable_retries()`. Without it, since 1.14.0, the sink receives the first failure; it used to go unrecorded. An exception outside the policy's types also arrives right away, and `Context.requeue()` does not.

!!! warning "A message the worker cannot run is dead-lettered too"
    TaskIQ's `Receiver` returns **without acking** when the body does not
    decode or the message names a task the worker never registered (a task
    renamed in a deploy, a producer on a newer version). `TaskQueue` handles
    both before the receiver does: each `dead_letter` sink gets a
    `DeadLetter` with `retries=0` (`exception` is the formatter's error,
    with an empty `task_name`, or an `UnknownTaskError` naming the task),
    and the message is acknowledged.

    Measured with the real receiver against containers, with one message
    whose body is invalid, one naming an unknown task and one valid: before
    the fix `RedisStreamBroker` left **2** in `XPENDING` while the worker
    was alive, and `AioPikaBroker` left 2 unacknowledged, which came back as
    `messages_ready` for the next worker once the process exited. With the
    fix both brokers end with nothing pending and both `DeadLetter`s reach
    the sink.

    Without a sink the two part ways. A body that does not decode runs on
    no worker, so it is acknowledged anyway. An unknown task may be one a
    newer worker knows (a rolling deploy), so it stays **unacknowledged**,
    as the receiver leaves it, and the SDK logs a warning once per task
    name per process. Measured the same way without a sink:
    `RedisStreamBroker` kept 1 in `XPENDING` (the unknown task) and
    `AioPikaBroker` kept 1 unacknowledged, which came back as
    `messages_ready` once the worker exited; the invalid body was
    acknowledged on both. Register a sink (the `DbDeadLetterSink` below,
    with the **requeue** action) to take the unknown task off the queue and
    enqueue it again later.

## Per-task Prometheus metrics

`TaskMetrics` counts executions (by status) and a duration histogram, labelled by task, into the **same** `/metrics` the SDK already serves. Pass the `registry` that `make_prometheus_router` scrapes: without it the series go to `prometheus-client`'s global registry, which that router does not read.

```python
from prometheus_client import CollectorRegistry

from tempest_fastapi_sdk.api import make_prometheus_registry
from tempest_fastapi_sdk.tasks import TaskMetrics, TaskQueue

registry: CollectorRegistry = make_prometheus_registry()
tq: TaskQueue = TaskQueue.rabbitmq("amqp://guest:guest@localhost:5672/")
tq.enable_metrics(TaskMetrics(registry=registry))   # tasks_runs_total{task,status} + tasks_duration_seconds{task}
```

To also send task durations to the other measurers' destination (a `MetricSink`), pass `sink=`; with `prometheus=False` they go to the sink only. See [Metric sinks](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metric-sinks.md).

## Worker measurements that survive a restart

Use this when the sink has to be started and stopped with the worker, like
[`RedisLatencyStore`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-store.md). The worker does not run FastAPI's
lifespan; with `manage_sink=True`, `enable_metrics` does it instead:

```python
from redis.asyncio import Redis

from tempest_fastapi_sdk.cache import AsyncRedisManager
from tempest_fastapi_sdk.metrics import RedisLatencyStore
from tempest_fastapi_sdk.tasks import TaskMetrics, TaskQueue

redis: Redis = Redis.from_url("redis://localhost:6379/0")
cache: AsyncRedisManager = AsyncRedisManager("redis://localhost:6379/0")
store: RedisLatencyStore = RedisLatencyStore(redis)

tq: TaskQueue = TaskQueue.redis("redis://localhost:6379/1")
tq.enable_metrics(
    TaskMetrics(sink=store, prometheus=False),
    resources=[cache],
    manage_sink=True,
)
```

- A sink with `start` and `stop` (also inside a `FanOutSink`): the worker
  calls `start` on startup and `stop` on shutdown. `stop` runs **before** the
  other shutdown hooks registered so far, so the last flush happens with the
  resources still connected, whether they came from the constructor's
  `resources=`, from `use()` or from `enable_metrics` itself. Verified with a
  real Redis and a `taskiq` worker stopped with `SIGTERM` right after the task
  (`tests/tasks/test_worker_lifecycle_live.py`).
- `resources=` are connected on startup and disconnected on shutdown. Do not
  repeat them in `use()`, or they connect twice.
- With the in-memory broker the "worker" is the enqueuing process, usually
  the web application, which owns its resources: neither `resources` nor the
  sink is touched.
- Without `manage_sink=True` (the default), `start`/`stop` stay with you.
  A service that already wires the sink by hand changes nothing.

## Queue wait, scheduler delay and backlog

Use this when the question is "are we short of workers?" or "is the scheduler running late?". Duration alone cannot answer it: a 200 ms task that waited four minutes in the queue looks healthy on the dashboard.

```python
from prometheus_client import CollectorRegistry

from tempest_fastapi_sdk.api import make_prometheus_registry
from tempest_fastapi_sdk.metrics import RecordingSink
from tempest_fastapi_sdk.tasks import QueueBacklogProbe, TaskMetrics, TaskQueue

registry: CollectorRegistry = make_prometheus_registry()
sink: RecordingSink = RecordingSink()
tq: TaskQueue = TaskQueue.redis("redis://localhost:6379/0")
tq.enable_metrics(
    TaskMetrics(
        registry=registry,
        sink=sink,
        measure_wait=True,
        measure_schedule_delay=True,
    )
)
probe: QueueBacklogProbe = QueueBacklogProbe(tq, sink=sink, interval_s=15)
```

- **`measure_wait=True`** — the middleware writes the `tempest_enqueued_at` label (`ENQUEUED_AT_LABEL`) on every send: `Task.enqueue`, `enqueue_by_name`, a raw `.kiq`, a retry and a scheduler send. The worker records `now - enqueued_at` before running the task, into `tasks_wait_seconds{task}` and the sink key `tasks.wait_ms` with label `task`. A retry is stamped again: its wait counts from the retry.
- **`measure_schedule_delay=True`** — the SDK's scheduler writes `tempest_scheduled_for` (`SCHEDULED_FOR_LABEL`) with the time the schedule was due; once the send reaches the broker, the middleware records the delay into `tasks_schedule_delay_seconds{task}` and `tasks.schedule_delay_ms`. It is recorded in the process that runs the scheduler, once per firing (retries are skipped). For `cron`, the due time is the start of the matched minute (TaskIQ skips a minute the loop missed entirely instead of sending it late); for `time`, the configured datetime; for `interval`, the previous firing plus the interval, so the first firing after start carries no stamp.
- **`QueueBacklogProbe`** — reads the broker every `interval_s` and publishes gauges into the sink: `queue.backlog{queue}` (not yet handed to any worker), `queue.pending{queue,group}` (handed over, not acknowledged) and `queue.oldest_age_s{queue}`. Call `probe.start()` with the queue connected and `await probe.stop()` before disconnecting; both are idempotent, and a failing read is logged without stopping the loop.

!!! tip "The queue growing over the last 30 minutes"
    The gauge keeps only the size right now. To see the curve, use a `RedisLatencyStore(redis, gauge_history_s=1800)` as the sink: every flush also keeps the reading with its time, and `await store.gauge_history("queue.backlog", labels={"queue": "taskiq"})` returns the samples oldest first. See [Short history of a gauge](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-store.md#short-history-of-a-gauge).

!!! tip "Hourly mean and peak of the queue, over months"
    With `QueueBacklogProbe(tq, sink=store, history=True)`, each reading also goes to `sink.record()`, as in the [resource probes](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metrics.md). `LatencyRollup` then keeps the mean and the maximum of each window in the database. In the histogram the value is the reading, not milliseconds: `queue.backlog` counts messages and `queue.oldest_age_s` counts seconds.

!!! warning "Both sides need the `enable_metrics` call"
    The stamp is written by the sender. If the API enqueues without the worker's `enable_metrics(TaskMetrics(measure_wait=True))`, the message arrives unstamped and the worker records no wait for it. Make the call in the module the API, the worker and the scheduler all import.

!!! note "Wall clock and skew"
    Sending and running happen in different processes (and usually different machines), so both sides read the wall clock (`time.time()`). Clock skew between the machines goes straight into the number; a negative difference is recorded as `0`. The same holds for `queue.oldest_age_s`, which compares the stream id's time (the Redis clock) with this process's clock.

The probe also takes a raw TaskIQ broker
(`QueueBacklogProbe(broker, sink=sink)`), for a service that does not use
`TaskQueue`. It only reads the broker: no middleware is installed.

What each broker answers:

| Broker | `queue.backlog` | `queue.pending` | `queue.oldest_age_s` |
| --- | --- | --- | --- |
| Redis Streams (`TaskQueue.redis`) | the group's `lag` from `XINFO GROUPS` (Redis 7.0+) | the group's `pending` | the older of the oldest pending entry (`XPENDING`) and the first undelivered one (`XRANGE`) |
| RabbitMQ (`TaskQueue.rabbitmq`) | `message_count` of a passive `queue.declare` per task queue | not published | not published |
| In-memory | refused at construction (`TypeError`): the task runs on send, there is no queue | — | — |

`XLEN` is **not** the backlog: TaskIQ acknowledges without deleting, so the stream length keeps every processed task until something trims it. When Redis cannot compute the `lag` (entries deleted from the middle of the stream), the backlog gauge is left out for that round. On RabbitMQ, the AMQP protocol does not tell the client the unacknowledged count or the age of the oldest message, so those two gauges are not made up.

**Recap:** `measure_wait` shows whether workers are short, `measure_schedule_delay` shows whether the scheduler is late, and `QueueBacklogProbe` shows what is sitting there right now, before anyone picks it up.

## Dead-letter panel in the admin

The `DeadLetterSink` says *what* to do with a failure; to **see and re-run** failures, persist them to a table and surface them in the admin. `DbDeadLetterSink` writes each terminal failure; `make_dead_letter_admin_model` builds a read-mostly `AdminModel` (filter by task, search the error, export) with an optional **requeue** bulk action.

```python
from tempest_fastapi_sdk.admin import AdminSite
from tempest_fastapi_sdk.tasks import (
    DbDeadLetterSink,
    TaskQueue,
    make_dead_letter_admin_model,
    make_dead_letter_model,
)

from src.core.resources import db   # AsyncDatabaseManager


DeadLetterModel = make_dead_letter_model()   # or subclass BaseDeadLetterModel by hand

tq: TaskQueue = TaskQueue.rabbitmq("amqp://guest:guest@localhost:5672/")
tq.dead_letter(DbDeadLetterSink(db, DeadLetterModel))   # persist terminal failures

site: AdminSite = AdminSite(title="Ops")
site.register(make_dead_letter_admin_model(DeadLetterModel, tq=tq))   # panel + requeue
```

Passing `tq=` wires the **requeue** action: the operator selects rows, each call is re-enqueued with its stored `args` / `kwargs`, and the requeued rows are deleted.

### What a row keeps — and the service under data-protection law

By default, each `DbDeadLetterSink` row keeps:

| Column | Content |
| --- | --- |
| `error` | The exception message after `redact_rejected_values` (the Postgres `DETAIL`, with the row's values, and the validation's `input_value` go) and the default `RedactionPolicy` (e-mail, `Bearer`, JWT, `token=`/`password=`…). |
| `traceback` | The frames as `file:line in function`, innermost last — never a source line nor a local variable. Shown in the panel's detail view. |
| `args` / `kwargs` | The whole call, so **requeue** can run it again. |
| `requeueable` | `True` when `args`/`kwargs` are the whole call. |

A task that receives user content takes that content to the table and to
the admin screen. `store_arguments` decides what stays: `False` writes
`[]`/`{}`, and a function receives the `DeadLetter` and returns the
`(args, kwargs)` to keep — only the ids, for instance:

```python
from typing import Any

from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.tasks import (
    DbDeadLetterSink,
    DeadLetter,
    TaskQueue,
    make_dead_letter_model,
)

DeadLetterModel = make_dead_letter_model()


def only_ids(dead_letter: DeadLetter) -> tuple[list[Any], dict[str, Any]]:
    return [], {"essay_id": dead_letter.kwargs.get("essay_id")}


def wire_dead_letters(tq: TaskQueue, db: AsyncDatabaseManager) -> None:
    tq.dead_letter(DbDeadLetterSink(db, DeadLetterModel, store_arguments=only_ids))
```

An `essays:grade(essay_id="e-42", text="my essay")` that raises
`RuntimeError("falhou para ana@example.com token=abc")` becomes the row
`error="falhou para [REDACTED] token=[REDACTED]"`, `args=[]`,
`kwargs={"essay_id": "e-42"}`, `requeueable=False`, and its `traceback`
ends in `...:16 in grade`. The essay's text never reaches the database.

A row with `requeueable=False` is not re-enqueued: running the task with
arguments that are not the call's is a different call. **Requeue** skips the
row, keeps it in the table and says `Skipped 1 (arguments not stored).`

The same sink works on `MessageBroker.dead_letter`, where the message body
arrives in `kwargs["body"]` — `store_arguments=False` keeps the body out.

`policy=None` stores the message without the `RedactionPolicy`, and
`redact_exception=None` reads the exception as raised; both together
reproduce the raw storage of before.

!!! note "Migration"
    `BaseDeadLetterModel` gained two columns: `traceback` (`Text`,
    nullable) and `requeueable` (`Boolean`, `server_default` true). Generate
    the migration with Alembic; existing rows get a null `traceback` and
    `requeueable` true, which is what they were.

!!! info "No Flower clone"
    TaskIQ exposes no live queue state (Flower is Celery-specific), so this panel does **not** try to show pending/in-flight jobs. It shows what is real and persisted: the terminal failures.

For a "what tasks exist" inventory, `task_inventory(tq)` returns `list[TaskInfo]` (name / schedule / retry) read straight off the broker — serve it as JSON, a log, or your own page:

```python
from tempest_fastapi_sdk.tasks import task_inventory

from src.tasks import tq


for info in task_inventory(tq):
    print(info.name, info.schedule, info.retry_on_error, info.max_retries)
```

## A job limit per owner

Use when an expensive job (a transcription, an export) must not let one user fill the queue. `OwnerSlotLimiter` counts in Redis how many jobs each owner has, and a slot nobody gives back expires on its own after `ttl_seconds`:

```python
from redis.asyncio import Redis

from tempest_fastapi_sdk.exceptions import TooManyRequestsException
from tempest_fastapi_sdk.tasks import OwnerSlotLimiter

slots: OwnerSlotLimiter = OwnerSlotLimiter(
    Redis.from_url("redis://localhost:6379/0"),
    limit=3,
    ttl_seconds=600,
)


async def reserve(user_id: str) -> str:
    """Reserve a slot before enqueuing.

    Args:
        user_id (str): The owner of the job.

    Returns:
        str: The slot token, to send along with the job.

    Raises:
        TooManyRequestsException: When the owner already has 3 jobs.
    """
    token: str | None = await slots.acquire(f"user:{user_id}")
    if token is None:
        raise TooManyRequestsException()
    return token


async def run(token: str) -> None:
    """Run the job, renewing the slot, and give it back at the end.

    Args:
        token (str): What reserve() returned.
    """
    async with slots.hold(token):
        ...
```

In a task that will be repeated, use `renew` and release only on the last failure, because `hold` gives the slot back on the first one. More on the [`tempest-workers`](https://mauriciobenjamin700.github.io/tempest-workers/en/recipes/slots/) site.

### With `JobStore`: the slot comes back by itself

Use when the work is already a [job with a status](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/jobs.md): `JobStore` reserves the slot on `enqueue` and gives it back when the job ends. It is optional and takes two things: `JobSlotMixin` on the model, which adds the `slot_token` column (generate the migration; it is nullable), and the limiter in `slots=`:

```python
from fastapi import APIRouter
from redis.asyncio import Redis

from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.tasks import (
    BaseJobModel,
    JobSlotMixin,
    JobStore,
    OwnerSlotLimiter,
)


class JobModel(JobSlotMixin, BaseJobModel):
    """The job table, with the `slot_token` column."""

    __tablename__ = "jobs"


db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
store: JobStore[JobModel] = JobStore(
    db,
    model=JobModel,
    stale_after=300.0,
    slots=OwnerSlotLimiter(
        Redis.from_url("redis://localhost:6379/0"),
        limit=3,
        ttl_seconds=600,
    ),
)
router: APIRouter = APIRouter(prefix="/api/exports")


@router.post("/{user_id}")
async def start_export(user_id: str) -> dict[str, str]:
    """Accept the export, or answer 429.

    Args:
        user_id (str): The owner of the job.

    Returns:
        dict[str, str]: The id of the job.
    """
    job: JobModel = await store.enqueue("export", owner=f"user:{user_id}")
    return {"job_id": str(job.id)}
```

With `slots=`, `owner` is required on `enqueue`. The fourth job of the same owner raises `JobOwnerLimitException` (`429`, `JOB_OWNER_LIMIT_REACHED`) and no row is written. Without the mixin on the model, `JobStore` refuses to be built, with a `TypeError`. Without `slots=`, nothing changes, and the table does not need the column.

| What happens to the job | The slot |
| --- | --- |
| `enqueue` | reserved before the row is written; given back if the write fails |
| `claim`, `report_progress`, `is_cancelled` on a running job | renewed |
| back to `queued` in `reclaim_stale`, or resent by `redispatch_queued` | kept and renewed |
| `succeed`, `fail`, `cancel`, `reclaim_stale` giving up | given back, after the new status is committed |

!!! tip "Pick `ttl_seconds` from the longest stretch without a renewal"
    `ProgressTracker` and `cancellation_watch` renew on every check, so a job longer than the TTL keeps its slot. Without either, the TTL has to cover the whole run. The wait in the queue counts too, until `claim` or the next `redispatch_queued`. If the slot runs out before `claim`, the job still runs, uncounted, and a `WARNING` says so.

!!! warning "Redis down"
    On `enqueue`, the error of the Redis client propagates and the job is **not** accepted: accepting it uncounted would switch the limit off exactly when nobody is looking. To accept it anyway, catch `redis.exceptions.RedisError` and enqueue through a second `JobStore` without `slots=`. Everywhere else the failure is only a `WARNING`: the job changes status as usual and the slot expires by TTL. Renewing and releasing wait 5 seconds per call at most. The reservation in `enqueue` has no such ceiling: set `socket_timeout` on the Redis client.

Three things to watch:

- **Every `JobStore` that closes jobs of that table needs the same `slots=`**, the admin panel's included. A store without it cancels the job, but the slot only comes back by TTL. Deleting the row does not give the slot back either.
- **`cancel` gives the slot back right away**, and the worker still takes until its next check to stop. In between, the owner may have one more job running.
- **The token has the owner in clear text** and stays on the row after the job ends. The column is in `__secret_columns__`, so the panel does not show it; do not return it from your API. If the owner is an IP, treat the table as personal data.

The transitions, the race for the limit and Redis being down are in `tests/tasks/test_jobs_slots.py`.

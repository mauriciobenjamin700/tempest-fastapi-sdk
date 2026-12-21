---
description: "Use to add reliability to background tasks; covers typed `RetryPolicy`, dead-letter for terminal failures, per-task Prometheus metrics and the admin dead-letter panel."
---

# Task reliability and observability

Use to turn on typed retry, dead-letter, per-task Prometheus metrics and the dead-letter panel in the admin.

Part of the [Queues and Tasks](../queue-tasks.md) recipe.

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
    Pass the **same** `default_max_retries` to `enable_retries` and `dead_letter` so the "retries exhausted" point lines up for tasks that set no explicit `max_retries`. Install order does not matter — the dead-letter middleware decides on its own by reading the message labels.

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

To also send task durations to the other measurers' destination (a `MetricSink`), pass `sink=`; with `prometheus=False` they go to the sink only. See [Metric sinks](../metric-sinks.md).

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
| `error` | The exception message after `redact_database_errors` (the Postgres `DETAIL`, with the row's values, goes) and the default `RedactionPolicy` (e-mail, `Bearer`, JWT, `token=`/`password=`…). |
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

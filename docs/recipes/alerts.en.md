---
description: "Use to e-mail the admins on an API 5xx, an app crash, a task/consumer that failed for good or a database/Redis that is down; covers deduplication, the ceiling and redaction."
---

# Critical-failure alerts: the admin knows before the user complains

The API answered `500` at three in the morning. The log has the traceback,
but nobody reads logs at three in the morning. You find out the next day,
from support.

This recipe makes the `500` (and the crash the app reports, and the task that
failed for good in the worker) reach whoever needs to know by e-mail, **once per defect**, without flooding the inbox in
the middle of an incident.

## What you will build

Three pieces, each replaceable:

| Piece | What it does |
| --- | --- |
| `AlertNotifier` | Decides whether the alert goes out: one per defect per window, a per-window ceiling for each source (API, app, task, consumer), never raises. |
| `EmailAlertChannel` | Delivers plain text through any mailer with `send(to, subject, body)` — `EmailUtils` works as is. |
| `static_recipients` / `admin_recipients` | Say who: the `.env` list or the active admins of the user table. |

```python
from tempest_fastapi_sdk.alerts import (
    AlertNotifier,
    EmailAlertChannel,
    admin_recipients,
    make_server_error_alert,
    static_recipients,
)
```

No new extra: the channel uses `EmailUtils`, which comes from the `[email]`
extra you already install to send e-mail.

## Configuration

Add `AlertSettings` to your settings:

```python
from tempest_fastapi_sdk.settings import AlertSettings, BaseAppSettings, EmailSettings


class Settings(AlertSettings, EmailSettings, BaseAppSettings):
    pass
```

```dotenv
ALERT_ENABLED=true
ALERT_EMAILS=["ops@example.com", "oncall@example.com"]
ALERT_WINDOW_SECONDS=900
ALERT_MAX_PER_WINDOW=20
ALERT_SUBJECT_PREFIX=[ALERT]
ALERT_APP_MIN_SEVERITY=fatal
```

| Variable | Default | What it controls |
| --- | --- | --- |
| `ALERT_ENABLED` | `false` | Turns everything on. On with no recipient (empty `ALERT_EMAILS` and no `admin_recipients`), the alert is dropped with a `WARNING` on the `tempest_common.alerts` logger — nothing more. Off, every call is a no-op and `disabled_integrations()` lists `"alerts"`. |
| `ALERT_EMAILS` | `[]` | Fixed recipients. |
| `ALERT_WINDOW_SECONDS` | `900` | After one alert, the same defect stays silent this long. |
| `ALERT_MAX_PER_WINDOW` | `20` | Ceiling of e-mails per window across every defect of one source (API and app count separately). |
| `ALERT_SUBJECT_PREFIX` | `[ALERT]` | Start of every subject, for mail filters. |
| `ALERT_APP_MIN_SEVERITY` | `fatal` | Lowest app-report severity that alerts. |

!!! warning "`ALERT_EMAILS` is a JSON list"
    Same shape as `CORS_ORIGINS`. `ALERT_EMAILS=ops@example.com,oncall@example.com`
    does **not** become two entries: pydantic-settings refuses the value at
    boot with `SettingsError: error parsing value for field "ALERT_EMAILS"`.

## API: alert on every 5xx

`register_exception_handlers` already has the `on_server_error` hook, which
runs **after** the response went out. `make_server_error_alert` is the ready
callback:

```python
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.utils import EmailUtils
from tempest_fastapi_sdk.alerts import (
    AlertNotifier,
    EmailAlertChannel,
    make_server_error_alert,
    static_recipients,
)
from tempest_fastapi_sdk.settings import AlertSettings, BaseAppSettings, EmailSettings


class Settings(AlertSettings, EmailSettings, BaseAppSettings):
    pass


settings = Settings()
mailer = EmailUtils(**settings.email_kwargs())
notifier = AlertNotifier(
    EmailAlertChannel(mailer, **settings.email_alert_kwargs()),
    static_recipients(settings.ALERT_EMAILS),
    **settings.alert_kwargs(),
    environment="production",
)

app = FastAPI()
register_exception_handlers(app, on_server_error=make_server_error_alert(notifier))
```

Three `GET /orders/1`, `/orders/2`, `/orders/3` raising the same
`RuntimeError` produce **one** e-mail. This is the one that went out,
captured with `FakeEmailUtils` (the traceback is shortened here and the
paths, absolute in the real e-mail, abbreviated):

```text
Subject: [ALERT] [production] 500 GET /orders/{order_id}: RuntimeError

500 GET /orders/{order_id}: RuntimeError

pricing failed for [REDACTED] token=[REDACTED]

source: api_server_error
environment: production
occurred_at: 2026-12-04T15:53:46.830313+00:00
status: 500
method: GET
route: /orders/{order_id}
exception: RuntimeError
request_id: 715fc7fe-a9f7-4dd4-9873-de773cb32751
fingerprint: cae7186ca235925a

traceback (innermost last):
  ...
  .../fastapi/routing.py:381 in run_endpoint_function
  .../orders.py:17 in read_order
```

The original message was `pricing failed for ana@example.com token=s3cr3t`.

### Only the 500, not the maintenance 503

By default every 5xx the handlers report alerts, a deliberate
`HTTPException(503)` included. To keep it to unexpected errors:

```python
from tempest_fastapi_sdk.alerts import AlertNotifier, make_server_error_alert
from tempest_fastapi_sdk.api.handlers import ServerErrorCallback


def only_500(notifier: AlertNotifier) -> ServerErrorCallback:
    return make_server_error_alert(notifier, statuses={500})
```

## App: alert on a crash

`AppErrorService` takes the same notifier. A report now has a `severity`
field (`info`, `warning`, `error`, `fatal`; default `error`), and only what is
at `ALERT_APP_MIN_SEVERITY` or above becomes an e-mail:

```python
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.alerts import AlertNotifier
from tempest_fastapi_sdk.app_errors import (
    AppErrorService,
    AppErrorSeverityEnum,
    make_app_error_model,
)

AppErrorModel = make_app_error_model()


def make_service_factory(
    notifier: AlertNotifier, minimum: AppErrorSeverityEnum
) -> Callable[[AsyncSession], AppErrorService]:
    def service_factory(session: AsyncSession) -> AppErrorService:
        return AppErrorService(
            BaseRepository(session, model=AppErrorModel),
            notifier=notifier,
            alert_min_severity=minimum,
        )

    return service_factory
```

The app sends the severity in the `POST` body:

```json
{"code": "CHECKOUT_CRASH", "message": "NullPointerException at Cart.total", "severity": "fatal", "platform": "android", "app_version": "2.1.0"}
```

The service schedules the e-mail with `AlertNotifier.dispatch` and answers
without waiting for SMTP: the app that just crashed is not left hanging on
the send. The subject reads `[ALERT] App fatal on android 2.1.0: CHECKOUT_CRASH`,
and the body carries the `report_id` so you can open the full report in the
listing. The `code` comes from the client, so the subject collapses every run
of whitespace — `\r` and `\n` included — to one space: a `code` of
`E\r\nBcc: x@evil.test` gives the subject
`[ALERT] App fatal on android 2.1.0: E Bcc: x@evil.test`, on one line, and the
e-mail goes out.

!!! warning "The severity comes from the client"
    The `POST` is public. Anyone can send `fatal` — which is why every app
    alert goes through deduplication and the window ceiling, and an attacker
    cannot get past `ALERT_MAX_PER_WINDOW` e-mails per window. The ceiling is
    counted **per source**: forged reports with varied `code`s spend the
    app's quota, not the API's, and the next real `500` still goes out (test:
    `test_app_flood_cannot_silence_an_api_alert`).

!!! note "Migration"
    The table gained a `severity` column (`String(20)`, nullable, indexed,
    `server_default='error'`). Generate the migration with Alembic; existing
    rows get `error` from the `server_default` itself.

## Worker: alert on the task and the consumer

The `500` happens in the request; much of the real failure happens in the
worker — the outbox relay, the AI pipeline, the overnight sweep, the event
consumer. A TaskIQ task that spends its attempts lands in the
`DeadLetterSink` of `TaskQueue.dead_letter`, and a FastStream consumer that
fails for good lands in the one of `MessageBroker.dead_letter`.
`AlertingDeadLetterSink` is a `DeadLetterSink` that sends the alert **and**
hands the record to the sink that stores it:

```python
from tempest_fastapi_sdk.alerts import (
    AlertingDeadLetterSink,
    AlertNotifier,
    AlertSourceEnum,
)
from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.queue import MessageBroker
from tempest_fastapi_sdk.tasks import (
    DbDeadLetterSink,
    TaskQueue,
    make_dead_letter_model,
)

DeadLetterModel = make_dead_letter_model()


def wire_worker_alerts(
    tq: TaskQueue,
    mq: MessageBroker,
    db: AsyncDatabaseManager,
    notifier: AlertNotifier,
) -> None:
    tq.dead_letter(
        AlertingDeadLetterSink(
            notifier,
            source=AlertSourceEnum.TASK_FAILURE,
            inner=DbDeadLetterSink(db, DeadLetterModel),
        )
    )
    mq.dead_letter(
        AlertingDeadLetterSink(
            notifier,
            source=AlertSourceEnum.CONSUMER_FAILURE,
            inner=DbDeadLetterSink(db, DeadLetterModel, store_arguments=False),
        )
    )
```

A task `essays:grade` that raises `RuntimeError(f"falhou para {email} token=abc123")`
three times in one window writes three rows and sends **one** e-mail
(excerpt):

```text
[ALERT] [prod] Task essays:grade failed: RuntimeError

falhou para [REDACTED] token=[REDACTED]

source: task_failure
environment: prod
task_name: essays:grade
task_id: 70e0c647b2424fe6856ea92ab1fd2831
retries: 1
exception: RuntimeError
```

followed by the traceback as `file:line in function`. For a consumer the
subject is `Consumer <channel> failed: <Type>`, and the body carries
`channel` and `message_id` instead of `task_name` and `task_id`.

The e-mail **never** carries the task's `args`/`kwargs` nor the message
body, by the same rule that keeps headers, query and body out of the API
alert: they are the user's data, not the failure's. The `ALERT_*` you
already set apply to all four sources; no new variable.

Neither step brings the other down. If the database refuses the row, the
alert still goes out and `inner`'s exception is re-raised afterwards, so the
worker logs it as it always did. If SMTP is down, the row is already
written and nothing is re-raised. Without `inner=`, the sink only alerts.

!!! tip "Alert without keeping the content"
    `DbDeadLetterSink` redacts the message and stores the traceback by
    default, and `store_arguments=False` takes the arguments out of the row
    — the path for a service under data-protection law is in
    [Task reliability](queue-tasks/tasks-reliability.md#dead-letter-panel-in-the-admin).

## Dependency down: alert when it goes down and when it is back

[`DependencyMonitor`](dependency-monitor.md)
notices that the database or Redis is down without anybody calling the service.
`make_dependency_alert` is the callback that turns the outage, and its end, into
an e-mail:

```python
from tempest_fastapi_sdk.alerts import (
    AlertNotifier,
    EmailAlertChannel,
    make_dependency_alert,
    static_recipients,
)
from tempest_fastapi_sdk.core import DependencyCheck, DependencyMonitor
from tempest_fastapi_sdk.settings import AlertSettings, BaseAppSettings, EmailSettings
from tempest_fastapi_sdk.utils import EmailUtils


class Settings(AlertSettings, EmailSettings, BaseAppSettings):
    pass


def build_monitor(
    checks: dict[str, DependencyCheck],
    settings: Settings,
) -> DependencyMonitor:
    """Build the monitor that e-mails."""
    notifier = AlertNotifier(
        EmailAlertChannel(
            EmailUtils(**settings.email_kwargs()),
            **settings.email_alert_kwargs(),
        ),
        static_recipients(settings.ALERT_EMAILS),
        **settings.alert_kwargs(),
        environment="production",
    )
    alert = make_dependency_alert(notifier)
    return DependencyMonitor(checks, on_down=alert, on_up=alert)
```

The e-mail of the outage, captured with `FakeEmailUtils`:

```text
Subject: [ALERT] [production] Dependency database is down

Dependency database is down

the check did not finish within 3s

source: api_server_error
environment: production
occurred_at: 2026-12-25T01:30:13.290614+00:00
dependency: database
state: down
fingerprint: 6d0e37cbd8e63509
```

Three things to mind:

- **An `AlertNotifier` just for the monitor.** A database that is down fails many
  routes at once, and their `500` alerts would spend the window's ceiling before
  this one. With `backend=` on Redis, give it its own `namespace=` too.
- **`static_recipients`, not `admin_recipients`.** The list of admins lives in the
  database that is down.
- **Every change goes out, also inside the window.** If the database goes down,
  comes back and goes down again, that is three e-mails: deduplicated, the last one
  would say it is back. The per-source ceiling still applies, and each process
  sends its own.

The `source` field is the one of the process the monitor runs in, because the list
of sources has none for a dependency. In a worker, pass
`make_dependency_alert(notifier, source=AlertSourceEnum.TASK_FAILURE)`.

## Who receives the e-mail

`static_recipients(settings.ALERT_EMAILS)` is the fixed list: blank entries
go away and repeats collapse into one.

`admin_recipients` reads the active admins (`is_admin` and `is_active`) of
your user table at every delivery — a newly promoted admin starts receiving
without a restart:

```python
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.alerts import AlertRecipientsProvider, admin_recipients


def recipients(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_model: type[BaseUserModel],
    emails: list[str],
) -> AlertRecipientsProvider:
    return admin_recipients(sessionmaker, user_model, extra=emails)
```

The query runs in its own session, once per e-mail sent (not per error),
because the alert runs after the response, when the request's session is
already closed — or rolled back.

## Deduplication and the ceiling

The *fingerprint* decides what "the same defect" is:

| Source | Fingerprint |
| --- | --- |
| API | exception type + method + route **template** (`/orders/{order_id}`, never `/orders/42`) |
| App | platform + `code` + `app_version` |
| Task | task name + exception type |
| Consumer | channel + exception type |

Inside `ALERT_WINDOW_SECONDS`, only the first occurrence of each fingerprint
becomes an e-mail. The rest are counted, and the next e-mail of the same
fingerprint says how many there were:

```text
suppressed: 3 earlier occurrence(s) of this fingerprint were not e-mailed
```

On top of that, `ALERT_MAX_PER_WINDOW` caps the window's total **per
source**: an incident that brings down a hundred different routes sends
twenty e-mails, not a hundred — and a flood from one source does not silence
the other.

### Several workers: Redis

The default counter lives in the **process** memory. With four uvicorn
workers, each one sends its own first occurrence. It keeps at most
`DEFAULT_ALERT_MAX_TRACKED_KEYS` (10 000) keys — `max_tracked_keys=` changes
it — and drops the least recently touched beyond that: the app-error
fingerprint carries the `code` a public client picks, and up to 1.6.1 each
distinct one left keys for 24 hours that every alert then scanned. A dropped
key costs at most one more e-mail for an old fingerprint; the per-source
ceiling is never the one dropped while new fingerprints keep arriving. To count together, pass
Redis:

```python
import redis.asyncio as redis

from tempest_fastapi_sdk.alerts import AlertChannel, AlertNotifier, static_recipients


def shared_notifier(channel: AlertChannel, url: str) -> AlertNotifier:
    return AlertNotifier(
        channel,
        static_recipients(["ops@example.com"]),
        backend=redis.Redis.from_url(url),
    )
```

If Redis goes down, the notifier counts in the process memory instead and
logs `alert throttle backend failed; counting in memory`: it neither drops
the alert nor sends one e-mail per error — and Redis being down is exactly
when every request fails.

## What the e-mail never carries

No headers, no query string, no request body, no IP, no `user_id`, no
`device_id`, no task argument, no queue message body, no source line, no
traceback local. The exception message goes
through `redact_rejected_values` and
[`BrazilianRedactionPolicy`](#cpf-cnpj-and-phone) (e-mail,
`Bearer`, JWT, `token=`/`password=`…, CPF, CNPJ and phone), and the route is
the template, not the path with the id.

The suite proves it with a real request: `tests/alerts/test_server_errors.py`
sends `Authorization: Bearer headersecret`, `?api_key=querysecret` and a
message holding an e-mail, a `token=` and a JWT, and checks that none reaches
the e-mail.

### Without the exception message

Use this when the message may quote data no pattern recognizes, such as a
person's name. With `include_message=False`, the e-mail carries the type,
route or task, `request_id` and frames, and the summary says to read the
message in the log:

```python
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.alerts import (
    AlertingDeadLetterSink,
    AlertNotifier,
    make_server_error_alert,
)


def wire_alerts(app: FastAPI, notifier: AlertNotifier) -> AlertingDeadLetterSink:
    """Alert without the exception message, in the API and the worker.

    Args:
        app (FastAPI): The application.
        notifier (AlertNotifier): Deduplicates and delivers.

    Returns:
        AlertingDeadLetterSink: The sink for tasks.
    """
    register_exception_handlers(
        app,
        on_server_error=make_server_error_alert(notifier, include_message=False),
    )
    return AlertingDeadLetterSink(notifier, include_message=False)
```

The same option exists on the builders (`server_error_alert`,
`dead_letter_alert`, `app_error_alert`) and, for app crashes, on
`AppErrorService(..., alert_include_message=False)`. The default is `True`.

Passing `policy=` **replaces** the default policy. To add a pattern of your
own without losing CPF, CNPJ and phone, build another
`BrazilianRedactionPolicy` with `extra_patterns=`.

### CPF, CNPJ and phone

The default policy recognizes no document and no phone. Use
`BrazilianRedactionPolicy` when the service handles personal data: it takes the
same arguments and applies the Brazilian pass after the policy's patterns.

```python
from tempest_fastapi_sdk.core import BrazilianRedactionPolicy

policy: BrazilianRedactionPolicy = BrazilianRedactionPolicy()
print(policy.redact_text("refund of 529.982.247-25 to +5586999998888"))
print(policy.redact_text("order 12345678901 not found"))
```

```text
refund of [REDACTED] to [REDACTED]
order 12345678901 not found
```

- A CPF or CNPJ **with** punctuation is always hidden, whether its check digits
  are right or not.
- Without punctuation, only when the check digits match, so an 11-digit order
  number stays. The alphanumeric CNPJ is included.
- A phone with or without `+55`, area code, parentheses, spaces or hyphen.
  Without an area code it needs the hyphen (`99999-8888`).

!!! warning "What it cannot tell apart"
    A 10- or 11-digit number shaped like an area code plus a phone is hidden
    too, whatever it is. And no pattern recognizes a person's name.

## Nothing here breaks the response

An SMTP, Redis or recipient-query failure is logged on
`tempest_common.alerts` and swallowed. The client still gets the same
`500` with the same envelope — tested with the fake mailer set to refuse the
send.

## Recap

- `AlertSettings` + `alert_kwargs()` / `email_alert_kwargs()` build the
  notifier; `ALERT_EMAILS` is a JSON list.
- `make_server_error_alert(notifier)` goes in `on_server_error=`;
  `statuses=` filters.
- `AppErrorService(..., notifier=, alert_min_severity=)` alerts on app
  crashes from `fatal` up; the `severity` column needs a migration.
- `AlertingDeadLetterSink(notifier, source=..., inner=DbDeadLetterSink(...))`
  on `TaskQueue.dead_letter` and `MessageBroker.dead_letter` alerts on the
  task and the consumer that failed for good, with no argument nor body in
  the e-mail.
- `make_dependency_alert(notifier)` as `on_down=` and `on_up=` of
  `DependencyMonitor` tells that the database or Redis is down, and that it is
  back.
- One e-mail per defect per window, a per-source ceiling, Redis for several
  workers.
- Recipients from `.env` or from the database's active admins.

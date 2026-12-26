---
description: "Use to keep secrets out of Sentry events and turn Sentry on the same way in the API and the workers; covers make_sentry_before_send, redact_in_place and init_sentry."
---

# Sentry (secrets out of the event)

You turn Sentry on, a 500 happens, and the event lands in the dashboard with
the user's JWT in clear text. This recipe shows why that happens even with
Sentry's scrubber on, how to close the hole with one line, and how to turn
Sentry on the same way in the API and in every worker with `init_sentry`.

!!! info "The code comes from `tempest-common`"
    `make_sentry_before_send` and `RedactionPolicy` are defined in [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/en/redaction/) and re-exported by the SDK from `tempest_fastapi_sdk.core`, as the same objects.

!!! info "Installation"
    `make_sentry_before_send` needs no extra: the callback only knows the
    shape of the event, a `dict`, and `sentry-sdk` is what you already
    install in the service (`uv add sentry-sdk`). `init_sentry` imports
    `sentry-sdk` and comes with the `[sentry]` extra
    (`uv add "tempest-fastapi-sdk[sentry]"`), which pins the floor it boots
    on.

## The leak

Sentry's `EventScrubber` hides a value by the **name of its key**:
`password`, `authorization`... A secret without a key of its own goes
straight through.

The case every FastAPI service hits: Sentry collects the local variables of
every traceback frame (the default in `sentry-sdk` 2.x and 3.x), and the ASGI
`scope` is one of them. There the headers are a **list of pairs** of bytes,
`[(b"authorization", b"Bearer eyJ...")]`. There is no `authorization` key to
match, only a position in a list.

Measured with `sentry-sdk` 2.56.0 and 3.0.2, `sentry_sdk.init` with nothing
but the DSN, and a handler that fails with `headers` and `token` as local
variables. The frame variables that reached the transport:

```text
token:   '[Filtered]'                                  (2.56.0)
token:   "'abc'"                                       (3.0.2)
headers: [["b'host'", "b'api.example.com'"],
          ["b'authorization'", "b'Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln'"]]
```

The JWT went out whole in both versions. The variable named `token` was
filtered only on 2.56.0.

## The fix: redact by value

`make_sentry_before_send()` builds a `before_send` that runs **every
string** of the event through a `RedactionPolicy` — the same one as
[log redaction](logging/redaction.md#personal-data-out-of-every-line-redacttrue) —
at any depth:

```python
import sentry_sdk

from tempest_fastapi_sdk.core import make_sentry_before_send

sentry_sdk.init(
    dsn="https://public@sentry.example.com/1",
    before_send=make_sentry_before_send(),
)
```

The same error, now:

```text
message: 'Stripe recusou [Filtered]'
token:   '[Filtered]'
headers: [["b'host'", "b'api.example.com'"],
          ["b'authorization'", "b'Bearer [Filtered]'"]]
```

Same on 2.56.0 and 3.0.2. The header name and the `host` stay: you still see
*that* there was an `Authorization`, just not the token.

What the callback's default policy hides:

- **By value**, in every string: JWT, `Bearer <credential>`, e-mail, the
  token of the SDK's capability routes (`/password-reset/<token>`...) and
  `SECRET_KEY_PATTERN` — a third-party secret key written `sk_...` /
  `rk_...` (RevenueCat, Stripe `sk_live_`/`sk_test_`/`rk_live_`/`rk_test_`).
- **By key**, in every dict: the same sensitive keys as log redaction
  (`token`, `password`, `secret`, `authorization`, `cookie`, `email`...),
  plus `key=value` inside text.
- Everything written as `[Filtered]` (`SENTRY_FILTERED`), the
  `EventScrubber`'s own marker, so a value filtered by Sentry and one
  filtered by the SDK read the same in the dashboard.

The callback **adds to** Sentry's scrubber, it does not replace it, and it
never drops the event: it returns the same `dict` it received.

!!! warning "By value errs on the side of hiding"
    `Bearer` matches regardless of length, so the phrase `"bearer of news"`
    becomes `"[Filtered] news"`. And a key with `token` in its name goes
    whole — `token_type` included. That is the deliberate trade: a less
    readable field, never a secret in the dashboard.

## The event keeps its shape

Sentry expects a structured event: a dict where there was a dict, a list
where there was a list. That is why the callback does not use
`RedactionPolicy.redact_value` (what log redaction uses), which returns a
flattened copy: from the eighth level of nesting the node becomes its
`str`, a tuple becomes a list and `bytes` becomes `"b'...'"`. In an event,
`exception.values[0].stacktrace.frames[i].vars.<variable>` is already at the
eighth level.

It uses `RedactionPolicy.redact_in_place`:

- **No depth limit.** Dicts, lists and sets are walked with an explicit
  stack, so not even nesting deeper than Python's recursion limit blows up.
  A container seen twice (a cycle, or one object in two places) is walked
  once.
- **In place.** Dicts and lists are changed where they stand and come back
  as the same object.
- **Types kept.** A tuple (a named tuple too) and a `frozenset` come back as
  the same type; `bytes` is decoded as UTF-8 with `surrogateescape`,
  redacted and encoded back, so any byte sequence round-trips.
- **Other objects are left as they are.** A number, `None`, an arbitrary
  object: nothing becomes a `str`.

You can use it outside Sentry, on any payload that must leave without
secrets and without changing shape:

```python
from tempest_fastapi_sdk.core import RedactionPolicy

payload: dict[str, object] = {
    "headers": [(b"host", b"api.example.com"), (b"x-auth", b"Bearer abc123")],
}
RedactionPolicy().redact_in_place(payload)
print(payload)
```

```text
{'headers': [(b'host', b'api.example.com'), (b'x-auth', b'[REDACTED]')]}
```

!!! note "What Sentry actually hands to `before_send`"
    Measured on 2.56.0 and 3.0.2: `sentry-sdk` serializes the event
    **before** calling `before_send`. So in the event the callback
    receives, `bytes` already arrives as the text `"b'...'"`, a tuple as a
    list, and past a certain depth of the variables Sentry itself already
    hands the node over as text. Keeping tuples and `bytes` matters for
    `redact_in_place` used outside Sentry; inside it, what matters is the
    depth.

## Your own policy

Pass a `RedactionPolicy` to change what is hidden. It **replaces** the
default whole, so bring along what you want to keep — here, the secret key
and Sentry's marker:

```python
import sentry_sdk

from tempest_fastapi_sdk.core import (
    SECRET_KEY_PATTERN,
    SENTRY_FILTERED,
    RedactionPolicy,
    make_sentry_before_send,
)

policy: RedactionPolicy = RedactionPolicy(
    extra_keys={"cpf"},
    extra_patterns=(SECRET_KEY_PATTERN,),
    replacement=SENTRY_FILTERED,
)
sentry_sdk.init(
    dsn="https://public@sentry.example.com/1",
    before_send=make_sentry_before_send(policy),
)
```

!!! tip "Typing"
    The callback is generic in the event type, so `sentry_sdk.init` accepts
    it without a `cast` — checked with mypy `--strict` and basedpyright
    against the `sentry-sdk` 2.56.0 and 3.0.2 stubs. A hand-written
    `def before_send(event: dict[str, object], hint: object) -> dict[str,
    object]` is rejected by both, because Sentry types the event as a
    `TypedDict`.

!!! note "`_meta` is left out"
    `sentry-sdk` 2.x annotates trimmed values in `event["_meta"]`, keyed by
    the value's path: a trimmed variable `token` becomes
    `_meta...vars.token = {"": {"rem": [...]}}`. That is not event data, and
    redacting it by key would turn the annotation into a string. The
    callback skips the top-level `_meta` key (`SENTRY_META_KEY`).

## One `init` for the API and the workers: `init_sentry`

Use it when the service runs more than one process — the API plus a TaskIQ
worker or a FastStream consumer — and each one has to turn Sentry on the same
way. Copying the `sentry_sdk.init` block into every process ends with a
worker without Sentry, or with the tracing rate hard-coded at `1.0`.

`init_sentry` reads everything from one settings mixin, `SentrySettings`, and
needs the `[sentry]` extra:

```bash
uv add "tempest-fastapi-sdk[sentry]"
```

The `.env` of every process:

```bash
SENTRY_DSN=https://public@o0.ingest.sentry.io/0
SENTRY_ENVIRONMENT=production
SENTRY_TRACES_SAMPLE_RATE=0.1
SENTRY_PROFILES_SAMPLE_RATE=0.05
```

| Variable | Default | What it does |
| --- | --- | --- |
| `SENTRY_DSN` | `""` | Project DSN. Empty turns Sentry off in the process |
| `SENTRY_ENVIRONMENT` | `""` | Environment in the dashboard. Empty keeps the `sentry-sdk` default |
| `SENTRY_TRACES_SAMPLE_RATE` | unset | Share of transactions traced, from `0.0` to `1.0`. Unset, tracing is off |
| `SENTRY_PROFILES_SAMPLE_RATE` | unset | Profiling rate, from `0.0` to `1.0`. Unset, profiling is off |

A rate outside `0.0`–`1.0` refuses the boot with a `ValidationError`.

### In the API

Call it before building the app:

```python
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.core import init_sentry
from tempest_fastapi_sdk.settings import BaseAppSettings, SentrySettings


class Settings(SentrySettings, BaseAppSettings):
    """Service settings."""


settings: Settings = Settings()
init_sentry(settings, component="api")

app: FastAPI = FastAPI()
register_exception_handlers(app)
```

### In the TaskIQ worker

The `WORKER_STARTUP` event runs in the worker process only. That way the
API, which imports the same `broker` to enqueue tasks, does not tag itself as
a worker:

```python
from taskiq import TaskiqEvents, TaskiqState
from taskiq_aio_pika import AioPikaBroker

from tempest_fastapi_sdk.core import init_sentry
from tempest_fastapi_sdk.settings import BaseAppSettings, SentrySettings


class Settings(SentrySettings, BaseAppSettings):
    """Service settings."""


settings: Settings = Settings()
broker: AioPikaBroker = AioPikaBroker("amqp://guest:guest@localhost:5672/")


@broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def start_sentry(state: TaskiqState) -> None:
    """Turn Sentry on in the worker process."""
    init_sentry(settings, component="worker")


@broker.task
async def send_invoice(invoice_id: int) -> None:
    """A task that can fail."""
    raise RuntimeError(f"invoice {invoice_id} failed")
```

### In the FastStream consumer

```python
from faststream import FastStream
from faststream.rabbit import RabbitBroker

from tempest_fastapi_sdk.core import init_sentry
from tempest_fastapi_sdk.settings import BaseAppSettings, SentrySettings


class Settings(SentrySettings, BaseAppSettings):
    """Service settings."""


settings: Settings = Settings()
broker: RabbitBroker = RabbitBroker("amqp://guest:guest@localhost:5672/")


async def start_sentry() -> None:
    """Turn Sentry on in the consumer process."""
    init_sentry(settings, component="worker")


app: FastStream = FastStream(broker, on_startup=[start_sentry])


@broker.subscriber("invoices")
async def handle(invoice_id: int) -> None:
    """A handler that can fail."""
    raise RuntimeError(f"invoice {invoice_id} failed")
```

### What it does

- **No DSN, nothing.** An empty `SENTRY_DSN` returns `False` without
  importing `sentry-sdk`, so development needs neither the package nor a
  Sentry project.
- **Redaction on.** The `before_send` is this page's
  `make_sentry_before_send()`. Pass `policy=` to use
  [your own policy](#your-own-policy).
- **Spans redacted too** *(v1.7.0+)*. `before_send` only runs on error
  events; with `SENTRY_TRACES_SAMPLE_RATE` set, the spans' `url.path` and
  `http.query` carried the `/auth/password-reset/{token}` token and a signed
  URL's `signature` in clear. The same callback is installed on
  `before_send_span` (3.x) or `before_send_transaction` (2.x), whichever the
  installed `sentry-sdk` accepts, and the default policy also hides the OAuth
  callback's `code` and `state`. Checked with a real 3.0.2 span in
  `tests/core/test_sentry_span_redaction.py`.
- **`component` becomes a tag.** Every event carries the `component` tag
  (`api` or `worker`, `SENTRY_COMPONENT_TAG`), on the global scope, to filter
  the API apart from the workers in the dashboard. The parameter takes a
  `SentryComponentEnum` or the strings `"api"`/`"worker"`; any other value
  raises `ValueError` instead of falling silently into the wrong set of
  integrations.
- **Integrations per component.** Both get the logging integration; the API
  also gets Starlette and FastAPI. `sentry-sdk` has no TaskIQ, FastStream or
  aio-pika integration: what carries a worker failure to Sentry is the log,
  because TaskIQ and FastStream catch the task's exception and log it at
  `ERROR` with the traceback.
- **Calling twice does not re-initialize.** When the process already has an
  active client — from an earlier call or from a direct `sentry_sdk.init` —
  it returns `False` and keeps the first configuration and the first tag.
- **The rest goes straight through.** Extra arguments (`release=`,
  `send_default_pii=`...) go to `sentry_sdk.init` and win over the computed
  ones: a `before_send` or `integrations` passed there replaces the SDK's.

### Structured logs: `structured_logs=True`

Use this when the code writes to the Sentry Logs product on purpose, with
`sentry_sdk.logger` — an audit record, for instance — and you do not want the
rest of `logging` to follow:

```python
import sentry_sdk

from tempest_fastapi_sdk.core import init_sentry
from tempest_fastapi_sdk.settings import BaseAppSettings, SentrySettings


class Settings(SentrySettings, BaseAppSettings):
    """Service settings."""


settings: Settings = Settings()
init_sentry(settings, component="api", structured_logs=True)

sentry_sdk.logger.info("AUDIT order updated by {actor}", actor="admin")
```

- **On 2.x** it turns `enable_logs=True` on and keeps the stdlib `logging`
  (`sentry_logs_level=None`) and loguru, when installed, out of Sentry Logs.
- **On 3.x there is nothing to turn on:** `sentry_sdk.logger` ships whenever a
  client is active, with `structured_logs` `True` or `False`.
- **On both**, those records go through the same redactor, on
  `before_send_log`.

The component's integrations do not change. Measured by
`tests/core/test_sentry_init.py` on 2.56.0 and 3.0.2.

!!! warning "On `sentry-sdk` 3.x, a bare `init` loses the worker failure"
    3.x stopped turning an `ERROR` log into an event: `LoggingIntegration`
    defaults to `event_level=None` and left the default integrations. With a
    bare `sentry_sdk.init(dsn=...)`, the failing TaskIQ task and the 500 that
    `register_exception_handlers` answers never reach Sentry — zero events on
    3.0.2, two on 2.56.0. With `init_sentry`, each one is an event, on both
    versions. Measured by `tests/core/test_sentry_init.py` (`TestEndToEnd`),
    on the lock (3.0.2) and on the floor with
    `uv run --no-sync --with sentry-sdk==2.56.0 python -m pytest tests/core/test_sentry_init.py`.

    The logging integration is built to behave the same on both majors:
    `ERROR` becomes an event, `INFO` becomes a breadcrumb, and no stdlib log
    goes to the Sentry Logs product — logs do not pass through `before_send`,
    so they would leave unredacted.

!!! note "Profiling on 2.x and 3.x"
    3.x removed `profiles_sample_rate`: passing it raises
    `TypeError: Unknown option 'profiles_sample_rate'`. On 3.x,
    `SENTRY_PROFILES_SAMPLE_RATE` becomes `profile_session_sample_rate` with
    `profile_lifecycle="trace"`, which profiles while a sampled transaction
    runs and draws once per process, not per transaction. On 2.x it stays
    `profiles_sample_rate`. The choice comes from the signature of the
    installed `sentry-sdk`, not from the version number.

??? info "Why the `[sentry]` floor is 2.56.0"
    The SDK base install brings `markupsafe` (through `alembic` → `mako`) but
    not `jinja2`. Through 2.55.0, the `sentry-sdk` Starlette integration
    takes `markupsafe` as a sign that `jinja2` exists and imports
    `starlette.templating`, which on Starlette 1.11.2 raises
    `ImportError: jinja2 must be installed to use Jinja2Templates` — and the
    whole `sentry_sdk.init` fails, the bare one included, with no explicit
    integration. 2.56.0 is the first release that boots. Reproduce it in a
    clean venv:

    ```bash
    uv venv /tmp/s && VIRTUAL_ENV=/tmp/s uv pip install "tempest-fastapi-sdk==1.5.0" "sentry-sdk==2.55.0"
    /tmp/s/bin/python -c 'import sentry_sdk; sentry_sdk.init(dsn="https://p@127.0.0.1:9/1")'
    ```

!!! note "No asyncio integration in the worker"
    Running against a local RabbitMQ, the asyncio integration reported the
    `ChannelClosed` of aio-pika's internal tasks as an error on every normal
    shutdown of the FastStream consumer. That is why the worker keeps the
    logging one only.

## Recap

- Sentry's `EventScrubber` filters by key name; the `Authorization` header
  inside the ASGI `scope` is a list of pairs and goes straight through —
  measured on `sentry-sdk` 2.56.0 and 3.0.2.
- `sentry_sdk.init(before_send=make_sentry_before_send())` redacts by value
  (JWT, `Bearer`, e-mail, `sk_...`) and by key, writing `[Filtered]`.
- The event is changed in place, with no depth limit, and the same object
  comes back — never `None`.
- `RedactionPolicy.redact_in_place` is the piece underneath, and works for
  any payload that must keep tuples, `bytes` and nesting.
- A policy of your own replaces the default: bring `SECRET_KEY_PATTERN` and
  `SENTRY_FILTERED` along if you want to keep them.
- `init_sentry(settings, component="api" | "worker")` turns Sentry on the
  same way in every process from `SentrySettings`: without a DSN it does
  nothing, redaction is on, `component` becomes a tag and a second call does
  not re-initialize.
- `structured_logs=True` sends `sentry_sdk.logger` to Sentry Logs, redacted,
  without the stdlib `logging`.
- In a worker, call it at startup (TaskIQ's `WORKER_STARTUP`, FastStream's
  `on_startup`); the task failure arrives through the `ERROR` log, on
  `sentry-sdk` 3.x too, where a bare `init` loses it.

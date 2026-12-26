# Logging

In this recipe you set up structured JSON logs with per-request correlation, one file per severity level, and an HTTP endpoint to read them back. The goal is that every log line is parseable, traceable to the request that produced it, and inspectable without SSHing into the server.

`configure_logging` installs a JSON handler on the root logger that emits one-line JSON records carrying the active request ID. `LogUtils` is a thin facade that adds level methods accepting structured `**fields`.

!!! info "The code comes from `tempest-common`"
    `configure_logging`, `LogUtils`, `JSONFormatter` and redaction (`RedactionPolicy`, `RedactionFilter`) are defined in [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/en/logging/) and re-exported by the SDK under the same paths, as the same objects. Redaction has its own page there: [Redaction](https://mauriciobenjamin700.github.io/tempest-common/en/redaction/).

```python
from tempest_fastapi_sdk.core import configure_logging
from tempest_fastapi_sdk.utils import LogUtils
from tempest_fastapi_sdk.core import get_request_id

from src.db.models import UserModel


def risky() -> None:
    """Blow up, so the log shows a real traceback."""
    raise RuntimeError("boom")


user = UserModel(email="ana@example.com")


# Imperative — call once during bootstrap.
configure_logging(level="INFO", json_output=True)

# Facade — handy for service-wide singletons.
log = LogUtils("app.users", level="INFO")
log.info("user_created", user_id=str(user.id), email=user.email)
log.warning("login_throttled", ip="1.2.3.4", attempts=5)

try:
    risky()
except RuntimeError:
    log.exception("risky_failed", op="reconcile")  # appends traceback

# Surface the correlation ID outside the log line if needed.
request_id = get_request_id()
```

!!! tip "Adopting it in a service that already logs `%`-style"
    The level methods take `logging`'s positional arguments, so existing call
    sites move over without a rewrite — and keep **lazy** interpolation and the
    stable template a log tool groups on:

    ```python
    from tempest_fastapi_sdk.utils import LogUtils

    log = LogUtils("app.email", level="INFO")

    log.info("Email sent to %s", "ana@example.com")
    log.error("Sending to %s failed: %s", "bruno@x.com", "timeout")

    log.error("Sending to %s failed: %s", "bruno@x.com", "timeout", op="send")
    ```

    The last line shows the two styles coexisting: the positionals build the
    message, and `**fields` still becomes top-level keys on the JSON.

    `funcName`/`lineno` point at **your** call site, not inside the facade —
    the default is `stacklevel=2`. Wrapping `LogUtils` in a layer of your own?
    Pass `stacklevel=3` (or more) to walk past the extra frames.

JSON output (single line — formatted here for readability):

```json
{
  "timestamp": "2026-05-16T20:14:33.412Z",
  "level": "INFO",
  "logger": "app.users",
  "message": "user_created",
  "request_id": "d83e4b0c-7c2f-4bd6-aaa1-7d4f6cf5e5e9",
  "user_id": "9c1a5b2d-...",
  "email": "ana@example.com"
}
```

The middleware accepts a custom header name (`RequestIDMiddleware(app, header_name="X-Correlation-ID")`); the same header is echoed back on every response.


## One handler set, not one per module

`LogUtils(__name__)` is how the class reads, and how it gets used: one line at
the top of every module.

```python
# src/services/user.py
from tempest_fastapi_sdk.utils import LogUtils

logger: LogUtils = LogUtils(__name__)

logger.info("User %s created", "u-1")
```

```python
# src/services/payment.py
from tempest_fastapi_sdk.utils import LogUtils

logger: LogUtils = LogUtils(__name__)

logger.warning("Charge %s expired", "c-9")
```

Both modules write to the same files through the **same** handler set: the
constructor configures the **root** logger, once per process, and binds
`__name__` to it by propagation. The logger name still rides on every line
(the `logger` field), so you still know who wrote what.

!!! warning "The first instance decides level and format"
    "Once per process" has a consequence: the second call reconfigures
    nothing, so `level=` and `json_output=` from the second one on are
    ignored. That is what you want in a service — the bootstrap decides — but
    it surprises in tests, where each case wants its own. Call
    `reinitialize_logging()` between them.

To isolate one logger on purpose — a subsystem whose stream you do not want
merged — ask for the old shape:

```python
from tempest_fastapi_sdk.utils import LogUtils

audit: LogUtils = LogUtils("audit", log_dir="logs/audit", scope="logger")
```


## Per-level files + isolated `500.log`

**By default the SDK writes to stdout AND to `logs/`** (one JSON file per level) at the same time. Each file receives **only its own level** (exact match — an `ERROR` never lands in `warning.log`), so every severity becomes an isolated, greppable stream.

```python
from tempest_fastapi_sdk.core import configure_logging

# Defaults — stdout + logs/{debug,info,warning,error,critical,500}.log
configure_logging(level="INFO")

# Custom directory
configure_logging(level="INFO", log_dir="/var/log/myapp")

# Disable file output (stdout-only — handy for serverless / read-only FS)
configure_logging(level="INFO", file_output=False)

# Disable stdout (sidecar tails from disk)
configure_logging(level="INFO", stdout=False)

# Growth ceiling: each file rotates at ~10 MB, keeping 5 generations
configure_logging(level="INFO", max_bytes=10_000_000, backup_count=5)

# No rotation — when the host's logrotate (or a sidecar) owns retention
configure_logging(level="INFO", max_bytes=0)
```

!!! danger "Files rotate by default — here is why"
    A plain `FileHandler` grows without bound. On a service that logs one line
    per request, running on a long-lived host, `info.log` is what fills the
    disk — and a full disk takes the service down **along with** anything else
    sharing the partition. So the default is a `RotatingFileHandler` with
    `max_bytes=10_000_000` and `backup_count=5`: ~60 MB per level, hard cap.

    The other half of this pair already had its ceiling: `make_logs_router`
    reads at most 20k records per file, added after a service whose log
    directory had grown to gigabytes answered with a dead worker. This is the
    writing half.

    Rotated files (`info.log.1`, `info.log.2`, …) **are** read by `/logs` and
    by the `/admin/logs` page, together with the current file and inside the
    same 20k-records-per-level ceiling. Longer retention than that is a
    collector's job.

!!! warning "Don't disable both"
    `configure_logging(stdout=False, file_output=False)` raises
    `ValueError` — silencing every handler leaves the application
    blind.

!!! check "File logging is best-effort — it never crashes startup"
    If `log_dir` cannot be created or its files cannot be opened
    (read-only filesystem, missing write permission, hardened container,
    serverless, CI), the SDK **skips** the file handlers, emits a warning
    (to the logger when stdout is on, otherwise straight to `stderr`) and
    keeps running with stdout only — instead of dying at import with
    `PermissionError: [Errno 13] ... 'logs'`. Pass `file_output=False` to
    opt out of file logging explicitly.

On disk:

```text
logs/
├── debug.log      # only DEBUG records
├── info.log       # only INFO records
├── warning.log    # only WARNING records
├── error.log      # only ERROR records (a 500 lands here too)
├── critical.log   # only CRITICAL records
└── 500.log        # only uncaught-500 records (isolated)
```

!!! danger "500s are grave — that's why they get their own file"
    The catch-all handler registered by `register_exception_handlers`
    flags every uncaught exception with the `http_500=True` extra.
    `configure_logging(log_dir=...)` routes those records to a dedicated
    `500.log` **in addition** to `error.log`. The gravest failure is
    never buried among the other errors.

    That holds for `scope="root"`, the default. With `scope="logger"` the
    root is not configured, the SDK's logger sits outside the tree, and
    the record reaches neither file — pass
    `register_exception_handlers(app, logger=log.logger)` to route it.
    Measured detail in
    [Telling someone, and choosing where the record lands](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/http/bootstrap.md#telling-someone-and-choosing-where-the-record-lands).

!!! tip "Always in the logs, never in the body"
    The traceback goes to the files/terminal via logging — **not** to the
    response body. A 500 body is just the generic envelope
    (`{"detail": "Internal server error", "code": "INTERNAL_SERVER_ERROR"}`).
    See [HTTP layer](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/http.md) for the `log_traceback` /
    `include_traceback` flags.
    With `include_traceback=True` (development), the traceback of the body goes
    through the same `redact_exception` and the same `RedactionPolicy` as the
    log *(v1.15.0+)*: a value refused by a schema does not come back in the
    response.

!!! note "Files are always JSON"
    File handlers use `JSONFormatter` regardless of `json_output`, so the
    `/logs` endpoint can parse them back. `json_output` only controls the
    stdout format.

In the scaffold the directory comes from `LOG_DIR` (defaults to
`"logs"`; set it empty to disable file logging). Add `logs/` to your
`.gitignore`.

The `LogSettings` mixin models the whole configuration, rotation included, and
`logging_kwargs()` hands it over ready to splat — so the field-to-argument
translation lives in one place instead of in a hand-written call where the two
newest arguments are exactly the ones that get left out:

```python
from tempest_fastapi_sdk.core import configure_logging
from tempest_fastapi_sdk.settings import LogSettings


class Settings(LogSettings):
    """The service's configuration."""


config = Settings()
configure_logging(**config.logging_kwargs())
```

| Variable | Default | What it decides |
| --- | --- | --- |
| `LOG_LEVEL` | `INFO` | Minimum level emitted. |
| `LOG_JSON` | `True` | JSON on stdout (files are always JSON). |
| `LOG_DIR` | `logs` | Directory for the files; empty disables file logging. |
| `LOG_MAX_BYTES` | `10000000` | Size at which each file rotates; `0` disables rotation. |
| `LOG_BACKUP_COUNT` | `5` | Generations kept per level. |
| `LOG_ROTATE_WHEN` | empty | Rotate by time (`midnight`, `H`, `D`, `W0`–`W6`, `S`, `M`); empty keeps size-based rotation. |
| `LOG_ROTATE_INTERVAL` | `1` | How many `LOG_ROTATE_WHEN` units make one period. |

The disk budget is `LOG_MAX_BYTES * (LOG_BACKUP_COUNT + 1)` per level, times
the six files — under size-based rotation.

### Rotate by time — keep one week

A byte ceiling answers "how much disk", not "how much time". When the
question is "I want exactly the last week of logs", rotate by time:
`rotate_when` swaps every file handler for a `TimedRotatingFileHandler`
(always UTC), and `backup_count` starts counting **periods**.

```python
from tempest_fastapi_sdk.core import configure_logging

configure_logging(
    level="INFO",
    log_dir="logs",
    rotate_when="midnight",
    backup_count=7,
)
```

From the environment, with the `LogSettings` of the previous section:

```bash
LOG_ROTATE_WHEN=midnight
LOG_BACKUP_COUNT=7
```

At UTC midnight the day's file becomes a backup named after the period's
date, and the oldest one past the seventh is deleted:

```text
logs/
├── info.log              # today
├── info.log.2026-10-19   # yesterday
├── info.log.2026-10-18
│   ...
└── info.log.2026-10-13   # seven days ago — the eighth goes at the next rollover
```

Checked in `tests/core/test_logging_time_rotation.py`: ten rollovers in a row
with `backup_count=7` leave exactly the seven newest days.

| `rotate_when` | Period | Backup name |
| --- | --- | --- |
| `"S"` / `"M"` / `"H"` | second / minute / hour | `info.log.2026-10-20_13-05-00` / `info.log.2026-10-20_13-05` / `info.log.2026-10-20_13` |
| `"D"` | 24 h from startup | `info.log.2026-10-20` |
| `"midnight"` | day, rolling at UTC midnight | `info.log.2026-10-20` |
| `"W0"`–`"W6"` | week, rolling on that day (`W0` = Monday) | `info.log.2026-10-20` |

`rotate_interval` multiplies the unit: `rotate_when="H", rotate_interval=6`
rotates every six hours.

!!! warning "Under time-based rotation, `max_bytes` is ignored"
    A period's file is never cut by size: a burst of logging inside one day
    grows that day's file. If the volume per period is not predictable, prefer
    size-based rotation (the default) or leave retention to the host's
    `logrotate`.

!!! check "An invalid unit fails at the call, not at the first log"
    `configure_logging(rotate_when="daily")` raises `ValueError` listing the
    accepted units (`validate_rotate_when`) **before** removing the current
    handlers — and `LOG_ROTATE_WHEN=daily` fails the boot in `Settings`
    validation.

!!! info "Readers see both backup shapes"
    `read_log_entries`, `GET /logs` and the `/admin/logs` page read the current
    file and its backups — `info.log.1` or `info.log.2026-10-20` — newest
    first (`rotated_log_files`). A directory that switched modes keeps showing
    what the previous mode left behind.


## Reporting a 500 of your own — `error_500`

The SDK's catch-all handler marks every unhandled exception with
`http_500=True`, which is what `500.log` filters on. When **your** code detects
a grave failure that never becomes an exception — a wallet credit that rolled
back, a transfer stranded at the gateway — `error_500` puts the record in that
same file:

```python
from tempest_fastapi_sdk.utils import LogUtils

logger: LogUtils = LogUtils(__name__)


def settle(charge_id: str) -> None:
    """Credit a wallet, escalating a rollback to the 500 stream."""
    try:
        raise RuntimeError("commit failed")
    except RuntimeError:
        logger.error_500(
            "CRITICAL: wallet credit failed for charge %s",
            charge_id,
            charge_id=charge_id,
        )
```

The record lands in `500.log` **and** in `error.log` — the isolated file exists
so a grave failure is not buried, not to remove it from the level stream. The
traceback rides along whenever one is being handled.

!!! tip "`exc_info="auto"` for the call site that is sometimes in an `except`"
    `logger.exception(...)` requires being inside an `except`; `exc_info=True`
    outside one writes the useless `NoneType: None`. A helper called from both
    places wants the third option:

    ```python
    from tempest_fastapi_sdk.utils import LogUtils

    logger: LogUtils = LogUtils(__name__)

    logger.error("Failed to send to %s", "ana@x.com", exc_info="auto")
    ```

    The default stays `False`, so existing call sites do not change output.


## An expected 503 is not a failure — `log_level` on the exception

Every `AppException` with `status_code >= 500` lands in `500.log` with a
traceback, like a bug. Some `5xx` are **planned answers**, though: the
integration the `.env` switched off (`STORAGE_ENABLED=false`) answers
`503 INTEGRATION_DISABLED` on purpose. In a service with storage and AI switched
off, 8 of the 11 records in the panel's "500" source were that `503`, each with
the full traceback, and the one real bug sat among them.

The exception declares its own log severity in the `log_level` class
attribute:

```python
import logging
from typing import ClassVar

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import AppException, register_exception_handlers
from tempest_fastapi_sdk.exceptions import IntegrationDisabledException

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


class MaintenanceException(AppException):
    """Scheduled maintenance: an expected 503, not a failure."""

    status_code: int = 503
    message: str = "Scheduled maintenance"
    code: str = "MAINTENANCE"
    log_level: ClassVar[int | None] = logging.WARNING


app: FastAPI = FastAPI()
register_exception_handlers(app)


@app.get("/files")
async def files() -> None:
    raise IntegrationDisabledException("storage")


@app.get("/report")
async def report() -> None:
    raise MaintenanceException()


client: TestClient = TestClient(app)
print(client.get("/files").status_code)
print(client.get("/report").status_code)
```

Output (measured; the `TestClient`'s `httpx` lines are omitted):

```text
WARNING tempest_fastapi_sdk.api.handlers: AppException 503 (INTEGRATION_DISABLED) during GET /files: The storage integration is disabled in this environment
WARNING tempest_fastapi_sdk.api.handlers: AppException 503 (MAINTENANCE) during GET /report: Scheduled maintenance
503
503
```

With `log_level` declared, the handler:

- logs **at that level**, without a traceback;
- does not set the `http_500` marker, so the record stays out of `500.log` and
  the panel's "500" source (it still lands in `warning.log`);
- does not call `on_server_error`.

The status and the envelope do not change. `None`, the default, keeps the
previous rule. In the SDK, `IntegrationDisabledException` and
`EmailDeliveryException` (`503 EMAIL_UNAVAILABLE`) declare `logging.WARNING`;
for the latter, the mailer already logs the SMTP failure at `ERROR` before
raising.

!!! warning "Declare only what is planned"
    A real-failure `5xx` (the upstream went down, the database refused) keeps
    no `log_level`: that is the one that needs the traceback and `500.log`.


## The database and the validation quote the value — `redact_rejected_values`

The text of an `IntegrityError` or a validation error quotes the refused value,
and the traceback would carry it into the log. The SDK replaces that text by
default. See
[Redacting personal data in logs](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/logging/redaction.md#the-database-and-the-validation-quote-the-value-redact_rejected_values).

## Personal data out of every line — `redact=True`

`configure_logging(redact=True)` takes e-mails, `Bearer`, JWTs and sensitive
keys out of every line, including the ones you did not write. See
[Redacting personal data in logs](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/logging/redaction.md).

## `exc_info` on every level, and the name `LogRecord` will not give up

`debug`, `info`, `warning`, `error` and `critical` all take `exc_info` as a
named parameter — a `bool`, `"auto"` or the exception itself:

```python
from tempest_fastapi_sdk.utils import LogUtils

logger: LogUtils = LogUtils(__name__)


def refresh_cache(key: str) -> None:
    """Reload one entry, tolerating an unavailable cache."""
    try:
        raise ConnectionError("redis down")
    except ConnectionError:
        logger.warning("Cache miss on %s", key, exc_info="auto", op="refresh")
```

The other names `LogRecord` already uses cannot be fields:
`stack_info`, `msg`, `args`, `levelname`, `name`, `asctime` and more. A
field by one of those names is refused **at the call**, with `TypeError`,
regardless of level:

```python
from tempest_fastapi_sdk.utils import LogUtils

logger: LogUtils = LogUtils(__name__)

try:
    logger.info("order processed", levelname="FAKE")
except TypeError as error:
    print(error)
```

```text
LogUtils: reserved LogRecord attribute used as a structured field:
'levelname'. logging would raise KeyError while building the record — after
the level check, so the failure stays dormant until the verbosity goes up.
Rename the field, or pass exc_info= as the named parameter every level method
accepts.
```

The set of names is read off a real `LogRecord` rather than typed out, so it
tracks the interpreter. Measured: **22** names on 3.11, **23** on 3.12 and
3.13 — the addition is `taskName`, which does not exist on 3.11.

!!! tip "Rename the field, not the intent"
    Need a structured field with that meaning? Prefix it: `op_name` instead of
    `name`, `record_args` instead of `args`. The name `logging` reserves
    belongs to the record's machinery, not to your domain.

## After Alembic — `reinitialize_logging`

`logging.config.fileConfig()` disables, by default, every logger that already
existed. The `env.py` this SDK ships calls exactly that, so a migration run
silences the application's own loggers for the rest of the process — records
are dropped before any handler sees them, which looks like a logging
configuration problem and is not one.

```python
from tempest_fastapi_sdk.core import reinitialize_logging

reinitialize_logging()
```

Call it after any code that reconfigures Python's logging system. It re-enables
the loggers and clears the "root already configured" latch, so the next
`LogUtils(...)` installs handlers again.


## Reading logs over HTTP — `make_logs_router`

`make_logs_router` mounts `GET /logs` and `DELETE /logs` over those files,
paginated and authenticated. See
[Read and clear logs over HTTP](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/logging/http.md).

## One line per request — `AccessLogMiddleware`

`configure_logging` formats what you log and `RequestIDMiddleware` binds the
correlation id, but none of that emits the **one line per request** that makes
`make_logs_router` worth reading. That is what `AccessLogMiddleware` is for:

```python
# src/api/app.py
import logging

from fastapi import FastAPI
from tempest_fastapi_sdk.api import AccessLogMiddleware, RequestIDMiddleware

app: FastAPI = FastAPI()

app.add_middleware(AccessLogMiddleware, level=logging.INFO)
app.add_middleware(RequestIDMiddleware)
```

Every request becomes a record whose `message` is the familiar line
(`GET /api/users 200 12.4ms`) and whose details go through `extra=` as real
fields — `http_method`, `http_path`, `http_query`, `http_status`,
`duration_ms`, `client_ip`. That difference is what makes `JSONFormatter` write
keys rather than an interpolated string, and therefore what lets `GET /logs`
filter on them.

!!! info "Registration order does not matter"
    The line has the `request_id` with `AccessLogMiddleware` inside or outside
    `RequestIDMiddleware`. That includes the `500` of an exception that escaped, with
    or without `register_exception_handlers`: the line and `x-request-id` carry the same id.

    The exception is `debug=True` or an `Exception` handler of your own, without
    `register_exception_handlers`: Starlette's `ServerErrorMiddleware` answers, outside
    every middleware. The line keeps the id, the response has no header. To get both,
    use `register_exception_handlers`.

### Level: `ERROR` is where the failure is

A response below `500` is logged at the `level` you configured (`INFO` by
default). A `5xx` is logged at `ERROR` — both the one the application rendered
and the one that escaped a handler. Finding failed requests by filtering on
level is the reason to write these lines at all.

The escaping exception is the case that most needs a log line and the one
hand-written versions most often miss: the handler blew up before sending
anything, so there is no status to read. The middleware records `500`, adds an
`error` field naming the exception class, and **re-raises** — your own error
handling still decides what the client sees.

### A stream is not a one-hour request

```python
# src/api/app.py
from fastapi import FastAPI
from tempest_fastapi_sdk.api import AccessLogMiddleware

app: FastAPI = FastAPI()

app.add_middleware(
    AccessLogMiddleware,
    exempt_paths=("/api/sse", "/api/metrics"),
)
```

`exempt_paths` matches by **prefix**, so `("/api/sse",)` covers
`/api/sse/stream`. An SSE connection held open for an hour would otherwise be
logged, on close, as a request that took an hour.

### A secret in the URL is already logged

A deprecated endpoint that took a bearer-equivalent token as a path parameter
reaches the middleware with the token in the URL — refusing the request in the
handler does **not** un-log it.

The credential-bearing URLs the **SDK itself** issues are hidden by default (only in what the SDK writes — uvicorn's access log prints the whole URL, see [uvicorn's log](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/websocket.md#uvicorns-log)): the
token segment of `/activate/{token}`, `/password-reset/{token}`,
`/email-change/{token}` and `/email-verify/{token}` (the e-mailed
`AUTH_BACKEND_LINKS=True` link stays redeemable after a visit), the value of
every `signature=` or `*token=` query parameter, such as a signed URL's
`signature`, *(v1.7.0+)* the OAuth callback's `code` and `state` and *(v1.10.0+)* the SSE stream's `ticket`, under whatever name `ticket_param=` or `query_param=` gives it. The line
reads `GET /auth/password-reset/[REDACTED] 200`. This is `redact_request_url`,
on by default (`redact_capability_urls=True`); turn it off only if every log
reader may also redeem those links.

| Also redacted *(v1.7.0+)* | What is written | Turning it off |
| --- | --- | --- |
| `register_exception_handlers` (500, `AppException`, `HTTPException`, validation, a failing `on_server_error`) | the `extra=` `path` and the message, in `error.log` / `500.log` | not configurable |
| `SlowRequestMiddleware`, `LatencyMiddleware`, `setup_tracing`, `init_sentry` | `SlowRequestSample.path`; the latency exemplar `path` (kept by `RedisLatencyStore`, copied by `LatencyRollup`); the span's `http.target`, `http.url` and `url.*` attributes; Sentry spans (`before_send_span`, 3.x) and transactions (`before_send_transaction`, 2.x), with the `before_send` policy | `redact_capability_urls=False`; for `init_sentry`, pass the hook in `**options` |

A query parameter of your own that carries a credential: call `register_credential_query_keys("invite_key")` (from `tempest_fastapi_sdk.core`) once, and it reads `[REDACTED]` in all of those places. A secret in the **path** goes through `redact`, **after** this:

```python
# src/api/app.py
import re

from fastapi import FastAPI
from tempest_fastapi_sdk.api import AccessLogMiddleware

_LEGACY_TOKEN_PATH: re.Pattern[str] = re.compile(
    r"^(?P<prefix>/api)?/auth/google/[^/]+$"
)

app: FastAPI = FastAPI()


def redact_path(value: str) -> str:
    """Replace the secret segment of a legacy path before it is logged."""
    if _LEGACY_TOKEN_PATH.match(value):
        return _LEGACY_TOKEN_PATH.sub(r"\g<prefix>/auth/google/<redacted>", value)
    return value


app.add_middleware(AccessLogMiddleware, redact=redact_path)
```

### Behind a proxy

```python
# src/api/app.py
from fastapi import FastAPI
from tempest_fastapi_sdk.api import AccessLogMiddleware

app: FastAPI = FastAPI()

app.add_middleware(AccessLogMiddleware, trusted_ip_header="x-real-ip")
```

`client_ip` comes from `get_client_ip_from_scope`. Never point
`trusted_ip_header` at a bare `X-Forwarded-For`: that header is **appended** to
whatever the client sent, so its leftmost entry is attacker-chosen — and the log
would start attributing requests to whatever address they picked. See
[Security »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/security.md).

!!! check "Recap"
    - `AccessLogMiddleware` is pure ASGI: it reads the status off
      `http.response.start` and leaves the exception path untouched.
    - The `request_id` reaches the line in either registration order: from the
      context variable when inner, from the response header when outer.
    - `5xx` (rendered or escaped) is logged at `ERROR`; everything else at the
      configured `level`.
    - `exempt_paths` matches by prefix — that is what keeps SSE out of the log.
    - The SDK's capability-route tokens and `signature=` / `*token=` query
      values come out as `[REDACTED]` by default; `redact` rewrites the rest of
      path and query before the record exists.

## Recap

- `configure_logging` writes structured JSON to stdout **and** to `logs/`, one
  file per level, each file carrying only its own level.
- `500.log` is isolated on purpose: the file you open first during an incident
  does not arrive mixed with everything else.
- The request id lands on every line, so a user complaint becomes a `grep` —
  that is what separates structured logging from pretty logging.
- `make_logs_router` mounts a paginated `GET /logs` over those files, newest
  first, so you can read them without shell access to the container.
- A 5xx traceback does not carry the value the database or the validation
  refused: `redact_rejected_values` swaps it for constraint and columns, or for
  `loc`, `msg` and `type`, and `on_server_error` still receives the original exception.
- Every level takes `exc_info` (`bool` or `"auto"`); a structured field that
  collides with a `LogRecord` attribute is refused at the call, with
  `TypeError`.
- With `redact=True` (or a `RedactionPolicy`), every handler redacts e-mails,
  `Bearer`, JWTs, the SDK's capability-route tokens and sensitive keys from the message, `extra=`, traceback and
  `stack_info` before the record is written.

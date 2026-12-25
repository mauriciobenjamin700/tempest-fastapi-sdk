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
the top of every module. Since v0.280.0 it is also what the class does well.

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

!!! danger "Why this matters more than it looks"
    Through v0.279.0 the constructor called
    `configure_logging(logger_name=name)`, which sets `propagate = False` on
    that logger and gives it handlers of its own. Measured:
    **7 handlers per logger** (1 stdout + 6 files), so a service with 27
    modules opened 27 stdout and 162 file handlers, all pointed at the same
    six paths — and `RotatingFileHandler` does not coordinate
    rollover across instances: when the file hits the ceiling several of them
    try to roll the same path, and the result is lost records and interleaved
    `.1`/`.2` backups.

    Measured in a process with five instances: **7 handlers on the root**
    (1 stdout + 6 files) and zero on each module logger.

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

An `IntegrityError` nobody handled reaches the catch-all, and the traceback
that goes to the log ends in the exception's `str()`. On Postgres that text
is the server's sentence, and it **quotes the row**:

```text
sqlalchemy.exc.IntegrityError: (sqlalchemy.dialects.postgresql.asyncpg.IntegrityError) <class 'asyncpg.exceptions.UniqueViolationError'>: duplicate key value violates unique constraint "p_cpf_key"
DETAIL:  Key (cpf)=(123.456.789-00) already exists.
[SQL: INSERT INTO p (cpf) VALUES ($1)]
[SQL parameters hidden due to hide_parameters=True]
(Background on this error at: https://sqlalche.me/e/20/gkpj)
```

Look at the parameters line: `hide_parameters=True` was on. It removes
the parameter block SQLAlchemy appends, but the `DETAIL` line is the
server's text, relayed by the driver, and it stays. The CPF the client sent
went to `error.log`, `500.log`, `GET /logs` and the `/admin/logs` panel.

That is why the three 5xx handlers apply `redact_rejected_values` before
they log, by default. With the same error, the last line of the traceback
becomes:

```text
tempest_common.redaction.exceptions.RedactedError: sqlalchemy.exc.IntegrityError: unique violation; constraint=p_cpf_key; table=p; columns=cpf; driver=sqlalchemy.dialects.postgresql.asyncpg.AsyncAdapt_asyncpg_dbapi.IntegrityError; database message withheld from the log
```

Both outputs above were captured from a real Postgres 16, with the SDK's
`JSONFormatter`, under SQLAlchemy 2.0.52. Under 2.1.1 the summary is the
same except for `driver=`, which ends in
`AsyncAdapt_asyncpg_dbapi.UniqueViolationError`.

- **The frames stay.** Every `File ..., line ...` is the original error's;
  only the database error's text changes.
- **The schema names stay.** Constraint, table and columns come from
  `parse_integrity_error` — they are DDL names, not data.
- **The server's text goes entirely**, for every `DBAPIError`, not only
  `IntegrityError`: a `DataError` quotes the rejected input too. The SQL
  statement goes with it, because a `text()` built with an f-string carries
  the literal.
- **Nothing but the log changes.** The response is the same 500 envelope,
  and `on_server_error` receives the original exception — the Sentry you
  plug in there still sees everything, and what it keeps is your call.

Validation has the same problem. A schema built **inside** the server that
refuses a field is your defect: the client gets the 500 envelope, and the
exception's `str()` prints `input_value='<the password>'`. The log keeps `loc`,
`msg` and `type`; `input` and `ctx`, which carry the value, go *(v1.10.0+)*:

```text
tempest_common.redaction.exceptions.RedactedError: pydantic_core._pydantic_core.ValidationError: SignupSchema: 1 validation error; password: String should have at most 5 characters [string_too_long]
```

It covers pydantic's `ValidationError` and FastAPI's three, also in `__cause__`, `__context__`
and `ExceptionGroup`, and when the exception above copied the text (`f"failed: {error}"`). A 500 with neither logs as before.

The **handled** path had the same leak: turning the `IntegrityError` into a
`409`, `BaseRepository` wrote a `warning` with the driver's text. It now writes `IntegrityError
on User.add: unique violation; constraint=...; table=...; columns=...`, built by `describe_database_error` —
the same function behind the summary above, public for your own `except IntegrityError`.

The default of `register_exception_handlers` already protects you. To log the raw exception —
locally, reading `DETAIL` on purpose — pass `redact_exception=None`. For a
policy of your own, pass any `(BaseException) -> BaseException` callable:

```python
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import redact_rejected_values


class PaymentGatewayError(Exception):
    """Gateway error whose message carries the card number."""


def redact(error: BaseException) -> BaseException:
    """Hide the gateway on top of the database and the validation."""
    if isinstance(error, PaymentGatewayError):
        return RuntimeError("payment gateway failed; message withheld")
    return redact_rejected_values(error)


app: FastAPI = FastAPI()

register_exception_handlers(app, redact_exception=redact)
```

!!! note "What the summary leaves out"
    The driver's exception (asyncpg's `UniqueViolationError`, and SQLAlchemy's
    adapter around it) leaves the chain, because its text is the same server
    sentence. Its type stays in the summary, as `driver=...`. A message of your own validator
    that repeats a value of the input becomes `message withheld: it repeats the input`. One that
    shows only **a piece** of the value goes through: do not put the value in it.

## Personal data out of every line — `redact=True`

A service that handles personal data has to keep e-mails, tokens and
verification codes out of every log line — including the ones you did not
write: the traceback that quotes the payload, the `extra=` passed whole, the
third-party library that logs the `Authorization` header. `configure_logging`
handles it with one parameter:

```python
import logging

from tempest_fastapi_sdk.core import RedactionPolicy, configure_logging

policy: RedactionPolicy = RedactionPolicy(extra_keys={"cpf"})
configure_logging(file_output=False, redact=policy)
log: logging.Logger = logging.getLogger("app.signup")

log.info(
    "code sent to %s",
    "ana@example.com",
    extra={
        "cpf": "123.456.789-00",
        "access_token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln",
        "plan": "free",
    },
)
try:
    raise ValueError("user ana@example.com not found")
except ValueError:
    log.exception("login failed")
```

Output (captured by running the example, Python 3.11):

```text
{"timestamp": "...", "level": "INFO", "logger": "app.signup", "message": "code sent to [REDACTED]", "cpf": "[REDACTED]", "access_token": "[REDACTED]", "plan": "free"}
{"timestamp": "...", "level": "ERROR", "logger": "app.signup", "message": "login failed", "exception": "Traceback (most recent call last):\n  File \"...\", line ..., in <module>\nValueError: user [REDACTED] not found"}
```

`redact=True` uses the default policy; `RedactionPolicy(...)` adds what
belongs to your domain. What it does:

- **Sensitive keys** — every `extra=` field, and every key of a dict passed
  as an argument or nested in a value, whose name contains a fragment of
  `DEFAULT_REDACT_KEYS` (`password`, `token`, `secret`, `signature`,
  `authorization`, `cookie`, `email`, `api_key`, ...) has its whole value replaced. Matching
  is by **substring**, lower-cased with `-` turned into `_`: `access_token`,
  `X-API-Key` and `Set-Cookie` all match.
- **Text patterns** — the message, arguments, traceback (`exc_text`),
  `stack_info` and every string value go through e-mail, `Bearer
  <credential>`, JWT and the token segment of the routes the SDK itself
  mounts with a credential in the URL (`/activate/<token>`,
  `/password-reset/<token>`, `/email-change/<token>`, `/email-verify/<token>`
  — it reads `/password-reset/[REDACTED]`), plus `key=value` / `key: value` when the key is
  sensitive (`?token=abc` in a query, `{'password': 'x'}` quoted in an
  exception). The value runs to the real delimiter — whitespace, quotes,
  `,`, `;`, `&` or the end —, so a `]` inside the secret does not cut the
  redaction short: `password=ab]cdef` becomes `password=[REDACTED]`. A `]`
  that closes the surrounding structure stays outside (`[token=abc]` becomes
  `[token=[REDACTED]]`); that is why a secret ending in an unpaired `]` or
  `}` keeps that last character visible.
- **`extra_keys` / `extra_patterns`** add without restating the defaults;
  `keys` / `patterns` replace them. String patterns are compiled at
  construction.
- **`exact_keys`** compares by **equality**, for a short name a substring
  would over-match: with `RedactionPolicy(exact_keys={"code"})`,
  `"GET /invite?code=123456 status_code=200"` comes out as
  `"GET /invite?code=[REDACTED] status_code=200"` — `code` is hidden, the
  response status stays. It applies to `extra=` and nested dicts too.

The filter goes on **every handler** `configure_logging` installs — stdout
and the six files — and not on the logger: a logger's filters do not run for
records propagated from a child logger, a handler's do. A handler you attach
yourself (syslog, a sink of your own) gets the same filter like this. A
Sentry event takes another path — the exception the integration captures
goes through no log handler at all —, and what redacts it is the
`before_send` from the [Sentry recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/sentry.md).

```python
import logging
import sys

from tempest_fastapi_sdk.core import RedactionFilter, RedactionPolicy

handler: logging.Handler = logging.StreamHandler(sys.stderr)
handler.addFilter(RedactionFilter(RedactionPolicy(extra_keys={"cpf"})))
logging.getLogger().addHandler(handler)
```

!!! warning "What changes on the record"
    Redaction rewrites the `LogRecord` in place: `msg` becomes the rendered,
    redacted message and `args` is cleared. Anything that groups logs by
    template (`"code sent to %s"`) sees the final message instead. And
    substring matching errs on the side of hiding: `email_verified` and
    `token_type` come out as `[REDACTED]` too.

!!! info "Cost"
    Measured with `configure_logging(file_output=False)` writing to
    `/dev/null`, 20,000 records, best of 5 runs, Python 3.11: a line shaped
    like the `AccessLogMiddleware` one (message with 4 arguments, 7 `extra=`
    fields) went from ~13.5 µs to ~26 µs; a `logger.exception` with a short
    traceback, from ~44 µs to ~66 µs. A record is redacted once, not once per
    handler. With `redact=False` (the default) no filter is installed.

`JSONFormatter` changed for this to work: the `exception` field comes from
`record.exc_text` when an earlier step already rendered it — the same
precedence as the stdlib `logging.Formatter` — rather than from `exc_info`
again. Before, a handler filter that redacted the traceback was overwritten
with the original text. In `LogSettings`, `LOG_REDACT=true` turns the default
policy on through `logging_kwargs()`.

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

!!! danger "Up to 0.280.0 that line was a dormant `KeyError`"
    Only `error` had the parameter. On the other four levels `exc_info=` fell
    into `**fields`, became `extra=`, and `logging` refuses to overwrite a
    reserved `LogRecord` attribute — **inside `makeRecord`, after the level
    check**. Measured on 0.280.0:

    ```text
    level ERROR, warning(exc_info=...) call: does NOT raise
    level DEBUG, same call -> KeyError: "Attempt to overwrite 'exc_info'
                                         in LogRecord"
    ```

    A service running at INFO carried the failure asleep until someone raised
    the verbosity — which is to say it went off during the incident, the minute
    the log was the only tool left.

This holds for any name `LogRecord` already uses, not just `exc_info`:
`stack_info`, `msg`, `args`, `levelname`, `name`, `asctime` and more. A
field by one of those names is now refused **at the call**, with `TypeError`,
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

`make_logs_router` mounts `GET /logs`, which parses the on-disk JSON files and returns a paginated `BasePaginationSchema[LogEntrySchema]` (newest first).

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import make_logs_router

from src.core.settings import settings

app = FastAPI()


app.include_router(
    make_logs_router(log_dir="logs", token_secret=settings.TOKEN_SECRET.get_secret_value()),
)
```

!!! info "The `tempest` command needs the `[cli]` extra (or `[cli-ops]` on a server)"
    Without either, `tempest` exits with code 2 and prints how to install it.
    In development: `uv add --dev "tempest-fastapi-sdk[cli]"`. Details in
    [Installation → CLI](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/installation.md#cli).

!!! warning "An empty secret is refused"
    `GET /logs` exposes tracebacks and request metadata, and
    `DELETE /logs` truncates the files. Both require the `X-Token` header,
    compared against `token_secret` via `make_token_dependency` — or your
    own `dependencies=` (see "Behind your own auth" below). An empty (or
    whitespace-only) `token_secret` without `dependencies=` makes
    `make_logs_router` raise `ValueError` at construction: the app fails to start instead of
    starting with `/logs` open. Fill `TOKEN_SECRET` with
    `uv run tempest secrets init`.

    The service generated by `tempest new` mounts `/logs` only when
    `TOKEN_SECRET` is not empty, because its `.env.example` ships
    `TOKEN_SECRET=` blank.

For a local run nothing else can reach, the refusal is turned off by
name, where the reader of the call sees it:

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import make_logs_router

app = FastAPI()


app.include_router(
    make_logs_router(log_dir="logs", allow_unauthenticated=True),
)
```

With `token_secret` set, `allow_unauthenticated` has no effect: a request
without `X-Token` still gets `401`.

Query examples:

```bash
# Latest 20 records across every level
curl -H "X-Token: $TOKEN_SECRET" "http://localhost:8000/logs"

# Only the isolated 500s, page 1, 50 per page
curl -H "X-Token: $TOKEN_SECRET" "http://localhost:8000/logs?source=500&page_size=50"

# Errors mentioning "timeout" in a time window
curl -H "X-Token: $TOKEN_SECRET" \
  "http://localhost:8000/logs?source=error&q=timeout&start=2026-05-31T00:00:00Z"
```

Query parameters:

| Parameter | Values | Description |
| --- | --- | --- |
| `source` | `all` (default), `debug`, `info`, `warning`, `error`, `critical`, `500` | Which file to read. `all` merges every level; `500` returns only the isolated 500s. |
| `q` | text | Case-insensitive substring match on the message. |
| `start` / `end` | ISO-8601 | Limit records to a time window. A value with no offset (`2026-05-31T00:00:00`, or a bare date) is read as UTC. |
| `page` / `page_size` | integers | Pagination (1-indexed). |

!!! info "The read is bounded per file"
    Each request reads the **newest 20,000 records** of every selected level
    (`DEFAULT_MAX_RECORDS_PER_FILE`) — the current file and its rotated
    backups together, newest first — not the whole history. The endpoint sorts
    newest-first and paginates, so what was left out was unreachable anyway —
    and without the bound a multi-gigabyte log directory went into memory whole
    on every request, taking the worker down before it answered. Tune it with
    `make_logs_router(max_records_per_file=...)`; when the cap bites, a
    `WARNING` is logged naming the `source`.

!!! info "One bad line does not take the page down"
    A line that is not JSON or does not validate as a `LogEntrySchema` (no
    `logger`, a `level` that is not text) is left out of the page and of
    `total`, with one `WARNING` per request counting the skipped lines. A
    timestamp without an offset is read as UTC, and a byte that is not UTF-8
    becomes `U+FFFD` (`caf\xe9` comes out as `"caf�"`).

### Clearing — `DELETE /logs`

The same router mounts the opposite verb, behind the same `X-Token`:

```bash
# Empty one level
curl -X DELETE -H "X-Token: $TOKEN_SECRET" \
  "http://localhost:8000/logs?source=info"

# Empty everything, 500.log included
curl -X DELETE -H "X-Token: $TOKEN_SECRET" \
  "http://localhost:8000/logs"
```

The response names what it emptied:

```json
{"cleared": ["debug.log", "info.log", "warning.log", "error.log", "critical.log", "500.log"]}
```

!!! warning "`all` reaches `500.log` here; on the read, it does not"
    It is the one place the two verbs disagree, and it is deliberate. Reading
    `all` does **not** include `500.log` because every record in it is also in
    `error.log` — the page would list the same record twice. Clearing `all`
    **does** include it, because a clear that left the 500 stream behind is
    the surprising outcome.

!!! info "Truncates, never unlinks — except the backups, if you ask"
    The handlers `configure_logging` installed hold an open descriptor on each
    path. Removing the file would leave them writing to an inode nothing can
    read back — the endpoint would look like it worked exactly once. A missing
    file is created empty, so the post-condition is the same.

    Rotated backups (`info.log.1`, `info.log.2026-10-20`) are left **intact**
    by default: deleted history does not come back. Since the read includes
    them, the page keeps showing the earlier periods after a clear. To delete
    them too, ask explicitly — `DELETE /logs?delete_backups=true` or
    `clear_log_files(..., delete_backups=True)` — and they are listed in
    `cleared` right after their level's file.

!!! warning "An empty `log_dir` never becomes the current directory"
    `LOG_DIR=""` turns file logging off, but `Path("")` is `.`. So
    `make_logs_router(log_dir="")` and `clear_log_files("")` raise
    `ValueError`, the read (`read_log_entries("")`) returns nothing, and the
    `/admin/logs` page shows the empty state — none of them reads or
    truncates the `*.log` of wherever the process was started.

Anything that needs the paths outside a route — an archiving job, a collector,
a counter — uses the same resolver the router uses, instead of re-deriving the
level-to-filename map:

```python
from pathlib import Path

from tempest_fastapi_sdk.api.routers.logs import resolve_log_files

paths: list[Path] = resolve_log_files("logs", "error")
every: list[Path] = resolve_log_files("logs", "all", include_http_500=True)
```

### Behind your own auth — `dependencies=`

A service that already has its own login (an admin Bearer JWT, a role, a
session) does not need to invent a shared secret just for the logs. Pass the
dependency that already guards the rest of the panel in `dependencies=`, and
it applies to `GET` **and** `DELETE`:

```python
from fastapi import Depends, FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import make_logs_router, make_role_dependency
from tempest_fastapi_sdk.core import configure_logging
from tempest_fastapi_sdk.utils import JWTUtils

configure_logging(log_dir="logs")

tokens: JWTUtils = JWTUtils(secret="a-32-character-secret-for-tests!")
require_admin = make_role_dependency(tokens, ["admin"])

app: FastAPI = FastAPI()
register_exception_handlers(app)
app.include_router(
    make_logs_router(log_dir="logs", dependencies=[Depends(require_admin)]),
)
```

What each call gets, measured against that app:

| Request | Response |
| --- | --- |
| no `Authorization` | `401` (`UNAUTHORIZED`) |
| Bearer with `roles: ["user"]` | `403` (`FORBIDDEN`) |
| Bearer with `roles: ["admin"]` | `200`, no `X-Token` at all |

Each item takes either spelling, `Depends(require_admin)` or just
`require_admin`. A ready `Depends` is used as given, not wrapped again.

!!! info "How `dependencies=` lives with `X-Token`"
    The two pieces **add up**; neither cancels the other:

    - Only `dependencies=`: they are the whole gate. No `X-Token` is read, and
      the header does not even show up in the OpenAPI schema.
    - `token_secret` **and** `dependencies=`: the request needs the header
      **and** has to pass every dependency.
    - Neither: `ValueError` at construction, as before, unless you pass
      `allow_unauthenticated=True`. An empty list (`dependencies=[]`) does not
      count as a gate.

### Another response contract — `read_log_entries` and `clear_log_files`

The router is a shell over two public functions. When the panel needs another
response shape, call them directly instead of rewriting the read: the per-file
cap lives there, and a hand-written reader that loads each file whole works on
a fresh directory and kills the worker on a multi-gigabyte one.

Both are synchronous (file I/O). In an `async` route, run them off the event
loop with `asyncio.to_thread`:

```python
import asyncio

from fastapi import APIRouter, Depends, FastAPI
from pydantic import BaseModel

from tempest_fastapi_sdk.api import (
    LogReadResult,
    clear_log_files,
    make_role_dependency,
    read_log_entries,
)
from tempest_fastapi_sdk.utils import JWTUtils

tokens: JWTUtils = JWTUtils(secret="a-32-character-secret-for-tests!")
require_admin = make_role_dependency(tokens, ["admin"])


class AppLogsResponseSchema(BaseModel):
    messages: list[str]
    truncated: bool


router: APIRouter = APIRouter(
    prefix="/api/admin/metrics",
    dependencies=[Depends(require_admin)],
)


@router.get("/app-logs")
async def app_logs(q: str | None = None, limit: int = 100) -> AppLogsResponseSchema:
    result: LogReadResult = await asyncio.to_thread(
        read_log_entries, "logs", "error", q=q
    )
    return AppLogsResponseSchema(
        messages=[str(entry["message"]) for entry in result.entries[:limit]],
        truncated=result.truncated,
    )


@router.delete("/app-logs")
async def clear_app_logs() -> list[str]:
    return await asyncio.to_thread(clear_log_files, "logs", "error")


app: FastAPI = FastAPI()
app.include_router(router)
```

With a `logger.error("payment gateway timeout")` on disk, an admin's
`GET /api/admin/metrics/app-logs?q=timeout` answered:

```json
{"messages": ["payment gateway timeout"], "truncated": false}
```

and the `DELETE` answered `["error.log"]`.

- `read_log_entries(log_dir, source="all", *, q, start, end, max_records_per_file)`
  returns a `LogReadResult`: `entries`, already filtered and newest first,
  `truncated`, which says whether the cap cut any file, and `skipped`, how many
  lines of the files read were not a valid record and were left out. Nothing
  matched? `entries` is `[]`.
- `clear_log_files(log_dir, source="all")` truncates in place and returns the
  names it emptied. For `"all"`, `500.log` is included — the same rule as
  `DELETE /logs`.


!!! check "Recap"
    - `configure_logging(log_dir=...)` → stdout **+** one file per level.
    - Exact-level routing: each file holds only its own severity.
    - `500.log` isolates uncaught 500s (the `http_500` marker).
    - `make_logs_router` serves those files, paginated and authenticated —
      by `X-Token` or by your own auth in `dependencies=`.
    - `read_log_entries` / `clear_log_files` are the read and the clear
      without the router, for another response contract.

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

!!! info "Registration order no longer matters (since v0.277.0)"
    The `request_id` comes from two sources, because neither alone survives
    both orders: the context variable `RequestIDMiddleware` binds, and the
    header it stamps on the response. Measured:

    ```text
    AccessLogMiddleware inside RequestIDMiddleware   context variable: set
                                                     response header:  not yet written
    AccessLogMiddleware outside RequestIDMiddleware  context variable: cleared
                                                     response header:  present
    ```

    `RequestIDMiddleware` stamps the header in its own `send` wrapper, which
    an inner middleware's `send` reaches only after reading the message, so
    the inner one never sees it; and it clears the context variable as it
    unwinds, so an outer one, which writes the line after the app returned,
    finds nothing there. Reading both covers both.

    The `500` of an exception that escaped is the case neither covered alone
    (#964): without `register_exception_handlers`, Starlette's
    `ServerErrorMiddleware` answers it, outside every middleware, so no header
    ever went through the access log's `send` — and, outside
    `RequestIDMiddleware`, the line had no `request_id` and the client got the
    `500` without `x-request-id`. Now `RequestIDMiddleware` keeps the id in
    `scope["tempest.request_id"]`, which the access log reads as a third
    source, and, when the app is in Starlette's default configuration (no
    `debug`, no handler of its own for `500`/`Exception`), it sends the same
    plain-text `Internal Server Error` itself, header included, and re-raises.
    Measured with a `/boom` raising `RuntimeError`, in both orders, with and
    without `register_exception_handlers`: all eight combinations (with and
    without an inbound `X-Request-ID`) carry the same id in the header and in
    the line. With `debug=True` or an `Exception` handler of your own, the
    response still comes from `ServerErrorMiddleware` and has no header — the
    line keeps the id; for the header, use `register_exception_handlers`,
    which sends the envelope from inside the stack.

    Up to v0.276.0 this was a `!!! danger` telling you to register in the right
    order. A warning about a mechanical step with one right answer is code that
    was not written — the repository's own rule caught the SDK itself.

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

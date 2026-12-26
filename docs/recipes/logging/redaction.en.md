---
description: "Use to keep personal data and credentials out of the logs; covers `redact_rejected_values`, `describe_exception`, `safe_exc_info`, `redact=True` and `RedactionPolicy`."
---

# Redacting personal data in logs

Use to keep personal data and credentials out of the logs; covers `redact_rejected_values`, `describe_exception`, `safe_exc_info`, `redact=True` and `RedactionPolicy`.

Part of the [Logging](../logging.md) recipe.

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

### In your own `except`: `describe_exception` and `safe_exc_info`

A worker, a script and your own `except` do not go through the handlers. That
line is yours, and an `f"failed: {error}"` writes the refused password. Use both functions:

```python
from pydantic import BaseModel, Field, ValidationError

from tempest_fastapi_sdk.api import describe_exception, safe_exc_info
from tempest_fastapi_sdk.utils import LogUtils

logger: LogUtils = LogUtils(__name__)


class SignupSchema(BaseModel):
    """An imported signup."""

    password: str = Field(min_length=12)


def import_user(row: dict[str, str]) -> None:
    """Import one row, without stopping at an invalid one."""
    try:
        SignupSchema(**row)
    except ValidationError as error:
        print(describe_exception(error))
        logger.error("import failed", exc_info=safe_exc_info(error))


import_user({"password": "hunter2"})
```

The `print` shows the summary, which also ends the traceback of the log line:

```text
pydantic_core._pydantic_core.ValidationError: SignupSchema: 1 validation error; password: String should have at least 12 characters [string_too_short]
```

- `describe_exception` is the **text**: type and summary, for the message or a column.
- `safe_exc_info` is the **traceback**: the same frames with the text replaced. Pass it
  as `exc_info=`. `exception` and `error_500` attach the raw exception if you do not.
- An ordinary exception, such as `ConnectionError("redis down")`, keeps its whole message.

An exception of yours that carries data joins in with `register_exception_describer`:

```python
from tempest_fastapi_sdk.api import describe_exception, register_exception_describer


class CardRefusedError(Exception):
    """A gateway refusal whose text has the card number."""


register_exception_describer(CardRefusedError, lambda error: "card refused")

print(describe_exception(CardRefusedError("4111111111111111")))
```

```text
CardRefusedError: card refused
```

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
- **`?ticket=` and `?key=`** of a URL quoted in the text come out as
  `[REDACTED]` *(v1.15.0+)*, and so does a name given to
  `register_credential_query_keys`. Only after `?` or `&`:
  `cache miss, key=user:42` stays as it is. `code` and `state` are left out,
  because a log also quotes URLs whose `code` is an error.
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
`before_send` from the [Sentry recipe](../sentry.md).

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

In `LogSettings`, `LOG_REDACT=true` turns the default policy on through `logging_kwargs()`.

## Recap

- The value the database or the validation refused does not reach the log: on by
  default, through `redact_rejected_values`.
- `describe_exception` and `safe_exc_info` give the same safe text in your own
  `except`.
- `redact=True` covers every handler; `RedactionPolicy` adjusts keys and patterns.

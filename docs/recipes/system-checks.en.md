---
description: "Use to validate configuration before serving traffic with `tempest check-config`; covers built-in checks, writing your own, failing at startup and the `EnvironmentSettings` production guard."
---

# System checks (`tempest check-config`)

Validate configuration **before** serving traffic — empty signing
secret, CORS `*` with credentials, SQLite in production. A Django-style
check framework: functions inspect your settings and emit messages; the
CLI (or a startup hook) runs them all and fails if any is serious.

## The problem

A deploy with an empty `JWT_SECRET` boots happily and only breaks (or
worse, accepts forged tokens) in production. Config errors don't show up
in tests — they depend on the environment. There was no place to declare
"this must be true to ship".

## Running the built-in checks

The SDK ships checks for the most common slips. Run them against your
settings:

!!! info "The `tempest` command needs the `[cli]` extra (or `[cli-ops]` on a server)"
    Without either, `tempest` exits with code 2 and prints how to install it.
    In development: `uv add --dev "tempest-fastapi-sdk[cli]"`. Details in
    [Installation → CLI](../installation.md#cli).

```bash
tempest check-config
```

The CLI auto-detects the settings object at conventional locations
(`src.core.settings:settings`, `app.core.settings:settings`, …). Point it
explicitly when needed:

```bash
tempest check-config --settings src.core.settings:settings
```

Typical output:

```text
WARNING: (security.W004) JWT_SECRET still holds the default declared by its settings field — a deployment that never set it signs tokens with a value that lives in source control.
	HINT: Generate one with `tempest secrets rotate`.
INFO: (deployment.I001) SERVER_DEBUG is enabled.
	HINT: Ensure SERVER_DEBUG is off in production (it leaks internals).
2 message(s), 0 at/above ERROR.
```

It exits **non-zero** when any message reaches `--fail-level` (default
`error`) — so it doubles as a CI gate and a pre-deploy check. Raise the
bar to treat warnings as blocking:

```bash
tempest check-config --fail-level warning
```

Built-in checks (all best-effort — they skip silently when the attribute
is absent from your settings):

| id | Level | What |
|----|-------|------|
| `security.W001` / `W002` | WARNING | `JWT_SECRET` / `SECRET_KEY` / `TOKEN_SECRET` empty or < 32 chars |
| `security.W003` | WARNING | CORS `*` **with** credentials |
| `security.W004` | WARNING | secret still equal to the default declared on its own field |
| `database.W001` | WARNING | SQLite `DATABASE_URL` with debug off |
| `email.W001` | WARNING | `SMTP_HOST` pointing at a personal provider (`smtp.gmail.com`, Outlook, Yahoo, iCloud) with debug off |
| `security.W005` | WARNING | sensitive parameter (`password`, `token`, `secret`, `otp`, `code`, `api_key`, or `email` on mutating routes) in the URL path (`check_sensitive_path_params`) |
| `config.W001` / `W002` / `W003` | WARNING | spaces around `=`, outer quotes or unknown key in `.env.example` (`check_env_example`) |
| `deployment.I001` | INFO | `SERVER_DEBUG` (or `DEBUG`) on |
| `deployment.I002` | INFO | bind on `0.0.0.0` |

!!! warning "The secret that passed was the only one guaranteed to be wrong"
    Up to v0.271.0, `security.W002` only rejected a secret shorter than
    32 characters — and the placeholder the SDK itself ships in
    `JWTSettings.JWT_SECRET` is **exactly** 32. A deployment that forgot
    to set `JWT_SECRET` signed tokens with a value published in the SDK
    source, and `tempest check-config` reported everything as fine.

    `security.W004` compares the value against
    `model_fields[name].default`, never against a copy of the string —
    so it keeps holding the day the placeholder changes.

!!! note "Which field the debug check reads"
    `deployment.I001` and `database.W001` resolve debug by name
    precedence: `SERVER_DEBUG` first (the name the `ServerSettings`
    mixin declares), then `DEBUG`, so a project that declared one by
    hand keeps working. Up to v0.271.0 both read only `DEBUG` — `I001`
    never fired, and `database.W001` warned backwards, complaining
    about SQLite precisely when debug was **on**.

## Route and `.env.example` checks

Use `check_sensitive_path_params` and `check_env_example` in tests or at
startup to catch two silent failure modes:

- **Sensitive path parameters:** passwords, tokens, codes and emails (on
  mutating `POST`/`PUT`/`PATCH`/`DELETE` routes) must never travel in the
  URL — they leak into Nginx/proxy access logs and browser history, and
  break on `/`, `%`, `?` or `#`. Use `allowlist=` only while deprecating
  a legacy route.
- **Personal SMTP in production:** `SMTP_HOST=smtp.gmail.com` is acceptable
  only in development; in production it hits daily quotas, lockouts and
  spam filtering (`email.W001`).
- **`.env.example` syntax and drift:** spaces around `=` and outer quotes
  behave differently under Docker Compose `env_file`, and typos are
  silently ignored by `extra="ignore"`.

```python
from fastapi import FastAPI
from tempest_fastapi_sdk.checks import check_env_example, check_sensitive_path_params
from tempest_fastapi_sdk.settings import BaseAppSettings

app = FastAPI()
route_warnings = check_sensitive_path_params(app.routes, allowlist=())
env_warnings = check_env_example(".env.example", BaseAppSettings)
```

## Writing your own check

A check is a function that receives the context (your settings) and
returns messages. Decorate it with `@check`:

```python
from tempest_fastapi_sdk.checks import check, error, CheckMessage


@check("security")
def stripe_key_present(settings: object) -> list[CheckMessage]:
    """Fail the deploy if the Stripe key is not configured."""
    if not getattr(settings, "STRIPE_API_KEY", ""):
        return [
            error(
                "STRIPE_API_KEY is not set.",
                hint="Export it before deploying the billing service.",
                id="billing.E001",
            )
        ]
    return []
```

The `debug` / `info` / `warning` / `error` / `critical` constructors
build a `CheckMessage` at the right level. The tag (`"security"`) lets
you run a subset:

```bash
tempest check-config --tag security
```

!!! note "Checks must be imported to register"
    `@check` registers on module import. The CLI imports your settings
    (and whatever they import), so checks defined next to the settings
    load themselves. For standalone modules, use `--import`:

    ```bash
    tempest check-config --import src.checks --import src.billing.checks
    ```

## Failing fast at startup

Run the checks in the lifespan so a misconfigured deploy does **not**
serve traffic:

```python
from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator

from fastapi import FastAPI

from tempest_fastapi_sdk.checks import run_system_checks, SystemCheckError

from src.core.settings import settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    try:
        run_system_checks(settings)   # raises on ERROR+
    except SystemCheckError as exc:
        # log exc.messages and abort the boot
        raise
    yield
```

`run_system_checks` raises `SystemCheckError` when any message reaches
`fail_level` (default `ERROR`); `run_checks` does the same but only
returns the list, without raising.

## Production guard: `EnvironmentSettings`

The checks above **warn**. For what must never reach production — SQLite,
the placeholder `JWT_SECRET`, CORS `*` — a warning is not enough: the deploy
has to fail. That is what the `EnvironmentSettings` mixin does. It adds the
`ENV` field (`development`, `test` or `production`) and, with
`ENV=production`, refuses to build the settings while any composed mixin
still holds a development value:

```python
import os

from pydantic import ValidationError
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    DatabaseSettings,
    EnvironmentSettings,
    JWTSettings,
    ServerSettings,
)


class Settings(
    EnvironmentSettings,
    ServerSettings,
    DatabaseSettings,
    JWTSettings,
    BaseAppSettings,
):
    """Service settings, with the production guard."""


os.environ["ENV"] = "production"

try:
    Settings()
except ValidationError as exc:
    print(exc)
```

With neither `DATABASE_URL` nor `JWT_SECRET` in the environment, the output
lists **every** field at once — by name, never by value:

```text
1 validation error for Settings
  Value error, ENV=production refuses development values:
- DATABASE_URL: points at SQLite (the development default)
- JWT_SECRET: still the public placeholder declared by JWTSettings [type=value_error]
```

With `ENV=development` or `ENV=test`, the guard does not run.

`ENV` **has no default**. Forgetting the variable fails the boot instead of
starting as development:

```text
1 validation error for Settings
ENV
  Field required [type=missing]
```

Up to 0.341.0 the default was `development`, and a production host without
`ENV` booted with SQLite, the placeholder `JWT_SECRET` and an empty
`TOKEN_SECRET` without the guard ever running. A test suite pins its own
value (`os.environ["ENV"] = "test"` in `conftest.py`, before importing the
app).

### Production marked by another variable: `is_production()`

If the service already marks production another way, such as a `PRODUCTION: bool`,
override `is_production()` once. The SDK's gates ask it, and `EnvironmentSettings` is no
longer needed:

```python
from tempest_fastapi_sdk.settings import BackupSettings, BaseAppSettings, StorageSettings


class Settings(StorageSettings, BackupSettings, BaseAppSettings):
    """Settings of a service that uses `PRODUCTION`, not `ENV`."""

    PRODUCTION: bool = False

    def is_production(self) -> bool:
        """Tell whether the production gates apply."""
        return self.PRODUCTION
```

With `PRODUCTION=true`, these apply:

- the refusal of development values, the same list as on this page;
- `verify_storage_visibility()`, which stops the startup on an exposed private bucket;
- `verify_backup_bucket()`, which stops the startup on a backup bucket it cannot write.

Two development features are refused too, even with `ENV=development`: the Mercado Pago
simulation and the auth router that starts without e-mail delivery. With
`is_production()` false they keep reading `ENV`, and without it they count as production.

!!! warning "It has to be a method"
    A `@property` or a field named `is_production` that the service already had is not
    read by the SDK: `ENV` decides. Turn it into a method to enable the gates, and remember
    the parentheses: `if settings.is_production:` is always true with a method.

### `ENV=test` does not read the `.env`

A suite pins `ENV=test` precisely so it does not inherit the environment of
whoever runs it. So when `ENV=test` comes **from the process environment**
or from the constructor (`Settings(ENV="test")`), `EnvironmentSettings`
removes the `.env` from the sources: only what the test passed, the
exported variables and the defaults apply.

```python
import os
from pathlib import Path

from tempest_fastapi_sdk.settings import BaseAppSettings, EnvironmentSettings


class Settings(EnvironmentSettings, BaseAppSettings):
    SMTP_HOST: str = "localhost"


Path(".env").write_text("ENV=development\nSMTP_HOST=smtp.dev.example.com\n")

print(Settings().SMTP_HOST)
os.environ["ENV"] = "test"
print(Settings().SMTP_HOST)
```

```text
smtp.dev.example.com
localhost
```

The first `Settings()` reads `ENV` and `SMTP_HOST` from the `.env`; the
second, with `ENV=test` exported, does not open the file.

!!! note "`ENV=test` written only in the `.env` does not discard the `.env`"
    The decision looks only at the constructor and the process environment.
    An `ENV=test` that lives **inside** the `.env` is read like any other
    value, and the rest of the file applies with it: the file cannot be the
    reason it is ignored. For an isolated suite, export `ENV=test` in
    `conftest.py`, before importing the app.

!!! tip "Overrode `settings_customise_sources`?"
    The discard lives in that hook. A `Settings` that overrides it calls
    `super().settings_customise_sources(...)` to keep the behaviour.

### What each mixin refuses

The guard only looks at the mixins you compose. Each one declares its own
rules in its `production_violations()` method:

| Mixin | Refused in production |
| --- | --- |
| `ServerSettings` | `SERVER_DEBUG=true`, `SERVER_RELOAD=true` |
| `DatabaseSettings` | a `DATABASE_URL` with a `sqlite` dialect |
| `JWTSettings` | `JWT_SECRET` equal to the default the mixin declares |
| `CORSSettings` | `"*"` in `CORS_ORIGINS`; with `CORS_ALLOW_CREDENTIALS=true`, also `"null"` in `CORS_ORIGINS` and a `CORS_ORIGIN_REGEX` that accepts a probe origin: a reserved `.invalid` one, `https://evil.com` and a subdomain of it, and, for each listed origin, a look-alike with a suffix appended (`https://app.example.com.evil.net`), a prefix glued to the domain (`https://evilexample.com`) or the TLD swapped (`https://app.example.evil`). They catch `.*`, `https://.*\.com`, `https://app\.example\.com.*` and `https://.*example\.com`; the message names the probe that got through. No end anchor (`$`) is required: Starlette applies the regex with `fullmatch` (from 1.6.0, the floor of `fastapi>=0.166.0`, to 1.10.0), so `https://([a-z]+\.)?example\.com` already rejects the look-alikes. A shared-hosting suffix (`https://.*\.vercel\.app`) passes — Starlette echoes the caller's own `Origin` with `Access-Control-Allow-Credentials: true` |
| `TokenSettings` | an empty `TOKEN_SECRET` (the `X-Token` gate would only pass with `allow_unauthenticated=True`) |
| `TaskIQSettings` | an empty `TASKIQ_BROKER_URL` (falls back to the in-memory broker) |
| `KafkaSettings` | `KAFKA_SECURITY_PROTOCOL=SASL_PLAINTEXT` with the `PLAIN` mechanism (the password crosses the network unencrypted); an empty `KAFKA_SASL_PASSWORD` under a `SASL_*` protocol |
| `StorageSettings` | the default `minioadmin` keys, `STORAGE_SECURE=false` (except a private bucket behind an HTTPS public endpoint — see [Storage](storage.md#private-bucket-behind-https)), an explicit `STORAGE_PUBLIC_SECURE=false` |
| `EmailSettings` | a `mailpit`/`mailhog` host, loopback on port `1025`, the default `SMTP_HOST` with no `SMTP_USERNAME`, the default `SMTP_FROM_ADDR` or one on a reserved domain |
| `RevenueCatSettings` | both webhook secrets empty |
| `AuthSettings` | `AUTH_AUTO_ACTIVATE=true` and `AUTH_RETURN_TOKEN_IN_RESPONSE=true` (always); an e-mail link template (`AUTH_*_URL_TEMPLATE`) on a local/reserved host or plain `http://` (with e-mail on) |

!!! info "The placeholder comes from the mixin, not from a literal"
    `JWT_SECRET` is compared with `JWTSettings.model_fields["JWT_SECRET"].default`.
    If the default changes, the check follows it.

### Adding (or waiving) a rule

`production_violations()` is cooperative: override it on your `Settings`,
call `super()` and work on the list. That is how you add a rule of the
service — or drop one you accepted on purpose, like SQLite on a single-node
service:

```python
import os

from pydantic import Field, ValidationError
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    DatabaseSettings,
    EnvironmentSettings,
)


class Settings(EnvironmentSettings, DatabaseSettings, BaseAppSettings):
    """Single-node service: SQLite in production is a decision already made."""

    PUBLIC_URL: str = Field(default="http://localhost:8000")

    def production_violations(self) -> list[str]:
        """Accept SQLite and require HTTPS on the public URL.

        Returns:
            list[str]: The mixins' violations, minus SQLite, plus the
            service's own rule.
        """
        violations: list[str] = [
            entry
            for entry in super().production_violations()
            if not entry.startswith("DATABASE_URL:")
        ]
        if not self.PUBLIC_URL.startswith("https://"):
            violations.append("PUBLIC_URL: not HTTPS")
        return violations


os.environ["ENV"] = "production"

try:
    Settings()
except ValidationError as exc:
    print(exc)

os.environ["PUBLIC_URL"] = "https://api.example.com"
print(Settings().ENV)
```

```text
1 validation error for Settings
  Value error, ENV=production refuses development values:
- PUBLIC_URL: not HTTPS [type=value_error]
production
```

!!! tip "A validation error does not print the environment"
    `BaseAppSettings` now sets `hide_input_in_errors=True`. On a
    `BaseSettings` the *input* of an error is the whole environment — a
    missing required field used to print `input_value={'JWT_SECRET': ...}`
    into the boot traceback. Now the message carries only the field and the
    reason. Set `hide_input_in_errors` in your own `model_config` to get the
    input back.

### Switching integrations on and off (phased deploys)

Not every service reaches production with everything ready. The database
and the JWT are configured, but the S3 bucket, SMTP and the Firebase
account arrive in a later phase. Left alone, the guard refuses the boot
over integrations you **don't even use yet** — and the temptation is to
fill in fake values just to get past it, which is exactly what the guard
exists to prevent.

The explicit way out is one switch per integration:

| Mixin | Switch | Default |
| --- | --- | --- |
| `StorageSettings` | `STORAGE_ENABLED` | `true` |
| `EmailSettings` | `EMAIL_ENABLED` | `true` |
| `FirebaseSettings` | `FIREBASE_ENABLED` | `true` |
| `RevenueCatSettings` | `REVENUECAT_ENABLED` | `true` |

With a switch set to `false`, three things happen, always together:

1. The guard **skips** that mixin's rules — the boot succeeds.
2. The integration's name shows up in `settings.disabled_integrations()`,
   for you to log at boot or show in readiness. Switching off is never
   invisible.
3. The client built from the same settings **refuses every call** with
   `503 INTEGRATION_DISABLED`, instead of trying to reach the development
   default.

A production `.env` with the database and JWT ready, and the rest off:

```text
ENV=production
DATABASE_URL=postgresql+asyncpg://app:s3nha@db:5432/app
JWT_SECRET=replace-with-a-real-long-secret-0123456789abcdef
STORAGE_ENABLED=false
EMAIL_ENABLED=false
FIREBASE_ENABLED=false
```

And the service, without a single `if` on the switches — the same
construction line as always:

```python
import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient
from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    DatabaseSettings,
    EmailSettings,
    EnvironmentSettings,
    FirebaseSettings,
    JWTSettings,
    StorageSettings,
)
from tempest_fastapi_sdk.storage import AsyncS3Client
from tempest_fastapi_sdk.utils import EmailUtils

logger = logging.getLogger("app")


class Settings(
    EnvironmentSettings,
    DatabaseSettings,
    JWTSettings,
    StorageSettings,
    EmailSettings,
    FirebaseSettings,
    BaseAppSettings,
):
    """Service settings: database and JWT ready, the rest not yet."""


settings = Settings()
print("disabled:", sorted(settings.disabled_integrations()))
print("mobile push:", settings.firebase_enabled)

storage = AsyncS3Client(**settings.storage_kwargs())
mailer = EmailUtils(**settings.email_kwargs())

app = FastAPI()
register_exception_handlers(app)


@app.post("/avatar")
async def upload_avatar() -> dict[str, str]:
    """Store the avatar in the bucket."""
    await storage.put_object("avatar.png", b"\x89PNG")
    return {"status": "ok"}


response = TestClient(app).post("/avatar")
print(response.status_code, response.json())
```

The boot succeeds, and the route that uses the bucket answers `503`
naming the integration:

```text
disabled: ['email', 'firebase', 'storage']
mobile push: False
503 {'detail': 'The storage integration is disabled in this environment', 'code': 'INTEGRATION_DISABLED', 'details': {'integration': 'storage'}}
```

Flip `STORAGE_ENABLED=false` to `true` without configuring the bucket,
and the boot fails again, as before:

```text
- STORAGE_ACCESS_KEY: still the MinIO default credential
- STORAGE_SECRET_KEY: still the MinIO default credential
- STORAGE_SECURE: storage traffic over plain HTTP (allowed only for a private STORAGE_ENDPOINT behind an HTTPS STORAGE_PUBLIC_ENDPOINT) [type=value_error]
```

What each integration does when switched off:

| Integration | Construction | In use |
| --- | --- | --- |
| `storage` | `AsyncS3Client(**settings.storage_kwargs())` receives `enabled=False`; no `minio` client is created (or imported) | every operation — the `client` attribute included — raises `IntegrationDisabledException`; a `SubjectObjectStorage` on top inherits the refusal |
| `email` | `EmailUtils(**settings.email_kwargs())` receives `enabled=False`; the `[email]` extra is not required | `send` and `send_many` raise `IntegrationDisabledException` before building the message; `render_template` keeps working |
| `firebase` | `settings.firebase_enabled` (and `PushSettings.mobile_enabled`) becomes `False`; `firebase_kwargs()` returns only `{"enabled": False}` | `FirebaseAuth` initializes no app and answers `503` from `verify` and the dependencies; an `FCMTransport` on top claims no platform: mobile push is **discarded** (the `DeviceService` skips the device) and the transport logs one warning when built |
| `revenuecat` | only the guard and `disabled_integrations()` change | the webhook keeps reading its own secrets: with both empty it keeps refusing every delivery with `401` |

!!! info "The `enabled` key only appears with the integration off"
    `storage_kwargs()` and `email_kwargs()` add `enabled=False` **only**
    when the switch is `false`. With the default the dictionary is exactly
    what it was — code that splats it into its own class does not break
    on upgrade.

!!! warning "E-mail switched on gained a production rule"
    With `EMAIL_ENABLED=true` and `ENV=production`, the guard now refuses
    what can only be a development setup: an `SMTP_HOST` whose first label
    is `mailpit` or `mailhog`; `SMTP_PORT=1025` together with a loopback
    host (`localhost`, `127.0.0.1`, `::1`) — the port Mailpit publishes and
    the one `tempest new` writes; `SMTP_HOST` still at its declared default
    (`localhost`) with no `SMTP_USERNAME`; and an `SMTP_FROM_ADDR` equal to
    the declared default, empty,
    has no `@`, or uses a reserved domain (`example.com`, `example.net`,
    `example.org`, `localhost` and their subdomains, or anything under `.example`, `.invalid`,
    `.localhost`, `.test`). The default `noreply@example.com` is on that
    list. A local relay (Postfix forwarding to the provider) keeps
    booting with `SMTP_USERNAME` set, or addressed as `127.0.0.1` on a port
    other than `1025`. Gmail (`smtp.gmail.com:587`, STARTTLS, an app
    password in `SMTP_USERNAME`/`SMTP_PASSWORD`, a real sender) passes with
    no violation. A
    service that composes `EmailSettings` without configuring SMTP now
    needs `EMAIL_ENABLED=false` to boot in production.

The auth flow honours the e-mail switch too: with `EmailUtils(enabled=False)`
wired into `UserAuthService`, every `make_auth_router` route that would
send a link answers `503 INTEGRATION_DISABLED` **before** writing
anything — see [Auth flow](auth-flow/email-failures.md#email-disabled).

## Recap

- `tempest check-config` runs the checks against your settings; exits
  non-zero at `--fail-level` (default `error`).
- Built-ins cover secret, CORS, SQLite-in-prod, DEBUG, bind.
- `@check("tag")` registers your own; `debug`/`info`/`warning`/`error`/
  `critical` build the message.
- `run_system_checks(settings)` in the lifespan aborts a misconfigured boot.
- `EnvironmentSettings` with `ENV=production` **stops** the boot while a
  composed mixin still holds a development value, listing the fields
  without printing values; `production_violations()` + `super()` adds or
  waives a rule.
- `STORAGE_ENABLED`, `EMAIL_ENABLED`, `FIREBASE_ENABLED` and
  `REVENUECAT_ENABLED` set to `false` switch the integration off: the
  guard skips it, `disabled_integrations()` names it, and the client built
  from the settings answers `503 INTEGRATION_DISABLED` on every call.

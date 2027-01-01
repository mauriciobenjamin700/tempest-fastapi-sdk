# Safe deploys (migrations + graceful shutdown)

Two classic deploy risks: a migration that **deletes data** by accident,
and a rollout that **severs in-flight requests** when the old pod dies.
This recipe covers the two defenses the SDK ships.

## Safe migrations: `safe_upgrade`

`AlembicHelper.safe_upgrade()` runs the upgrade **only if** no pending
migration is destructive. It parses each pending revision's `def upgrade()` AST
for data-deleting calls (`drop_table`, `drop_column`, `drop_constraint` — on any
alias, with whitespace before `(`, or imported directly) and destructive DDL in
`execute(...)` (`DROP TABLE`, `DROP COLUMN`, `DROP CONSTRAINT`, `TRUNCATE`, as a
string literal or `sa.text(...)`). If it finds an unapproved one, it raises
`DestructiveMigrationError` **without touching the database**, naming the
revision and line number. `tempest db upgrade` enforces the same guard and
accepts `--force`. `sync_schema()` uses it too, except on an empty database (no
stamp and no application table), where there is no data to lose and the whole
tree runs — see [Migrations](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/migrations.md#the-three-states-it-tells-apart).

```python
from tempest_fastapi_sdk.db import AlembicHelper, DestructiveMigrationError


def deploy_migrations() -> None:
    """Apply migrations on deploy, blocking accidental DROPs."""
    helper: AlembicHelper = AlembicHelper(db_url="postgresql+asyncpg://...")
    try:
        helper.safe_upgrade("head")
    except DestructiveMigrationError as exc:
        # CI/CD fails here — someone must review and unblock with force.
        for revision, op in exc.offences:
            print(f"blocked: {revision} → {op}")
        raise
```

The scan looks at the migration **code**, not the generated SQL — so it
never false-positives on the table rebuild SQLite does in batch mode. A
`drop_*` in `downgrade()` (the normal, expected path) is ignored.

### Allowing an intentional DROP

When a DROP is intentional and reviewed, prefer **approving only that revision**
by declaring the reason at module level inside the migration file:

```python
destructive: str = (
    "rows copied to new_events by a1b2c3d4e5f6; nothing reads legacy_events"
)
```

`pending_destructive_ops()`, `safe_upgrade()`, and `tempest db upgrade` allow
only the revision carrying a non-empty string in `destructive`, keeping the
guard on for every future revision. The reason goes through code review and is
logged at `INFO` when applied.

To bypass the guard for **every** pending destructive operation in a single run
(after a backup and review), pass `force=True` or `--force` on the CLI:

```python
from tempest_fastapi_sdk.db import AlembicHelper

helper: AlembicHelper = AlembicHelper(db_url="postgresql+asyncpg://...")
helper.safe_upgrade("head", force=True)  # I know what I'm doing
```

!!! tip "Inspect only"
    `helper.pending_destructive_ops("head")` returns the list of
    `(revision, operation)` without running anything — handy for a CI step
    that only reports.

!!! danger "force=True deletes data"
    `DROP COLUMN` / `DROP TABLE` are irreversible. Only use `force=True`
    after a backup and human review.

## Back up before migrating (`DatabaseBackup`)

`safe_upgrade` refuses the destructive migration, but sometimes the DROP is
intentional. The right order then is backup → `force=True` → verify.
`DatabaseBackup` dumps from the very same `DATABASE_URL` the service uses:

```python
# scripts/deploy.py
from pathlib import Path

from tempest_fastapi_sdk.db import DatabaseBackup

from src.core.settings import settings

backup: DatabaseBackup = DatabaseBackup(settings.DATABASE_URL)
written: Path = backup.backup()
print(f"dump written to {written}")
```

The `+asyncpg` / `+aiosqlite` suffix is stripped for you — you pass the
application URL and keep no second variable just for backups. Without
`output=`, the file lands in `backups/<db>_<YYYYMMDD-HHMMSS>.<ext>`.

A dump is a full copy of the database, so only its owner can read it: the
file is created with mode `0600` (whatever the umask) and a directory
`backup()` creates gets `0700`. A `tempest new` project already lists
`backups/`, `*.dump` and `*.sqlite` in `.gitignore` and `.dockerignore`; in
an older project, add those lines to both files.

| Backend | `backup()` uses | Format |
| --- | --- | --- |
| `postgresql` | `pg_dump` | custom (`-Fc`) by default; a `.sql` `output` (or `plain=True`) writes a text dump |
| `sqlite` | file copy | the `.sqlite` file itself |

Restoring mirrors it — the format comes from the extension:

```python
from pathlib import Path

from tempest_fastapi_sdk.db import DatabaseBackup

from src.core.settings import settings

backup = DatabaseBackup(settings.DATABASE_URL)


backup.restore(Path("backups/app_20260727-104500.dump"))
```

`clean=True` (default) drops existing objects before recreating, so the restore
is a faithful copy: `pg_restore --clean --if-exists` for the custom format,
`DROP SCHEMA public CASCADE` ahead of `psql -f` for plain, file overwrite for
SQLite. Pass `clean=False` to restore **on top of** an existing database.

### Database in a container: `docker_container=`

When Postgres runs in its own container, installing `postgresql-client` in the
application image — and keeping it on a version compatible with the server — is
dead weight carried for a nightly job. The database image already ships the
`pg_dump` that matches it exactly:

```python
from pathlib import Path

from tempest_fastapi_sdk.db import DatabaseBackup

from src.core.settings import settings

backup = DatabaseBackup(settings.DATABASE_URL, docker_container="app-db")

written: Path = backup.backup(Path("backups/app.dump"))
backup.restore(written)
```

With `docker_container` set, `pg_dump` runs **inside** the container and the
dump comes back over stdout into the local file; restore goes the other way,
with the file fed to `pg_restore`/`psql` on stdin. Without it, nothing changes.

!!! note "Three details that make this mode work"
    - **`-h`/`-p` are dropped.** The URL's host and port describe how the
      *application* reaches the database from outside; inside the container that
      route does not exist. User and database still come from the URL.
    - **The password crosses by name.** The command carries `-e PGPASSWORD`
      with no value: Docker copies it from the calling process's environment.
      Spelling it `-e PGPASSWORD=…` would put the password in the container's
      command line, where any `ps` on the host reads it.
    - **Nothing is copied in.** Restore streams over stdin instead of
      `docker cp`, so no temporary file is left inside the container and there
      is no window where one sits there half written.

    What the mode does require is `docker` on the caller's `PATH` — and that is
    what `BackupToolMissingError` checks here, in place of `pg_dump`.

!!! warning "The two errors you will hit first"
    - `BackupToolMissingError` — `pg_dump` / `pg_restore` / `psql` (or `docker`,
      in the mode above) is not on `PATH`. An app container rarely ships the
      Postgres client; install `postgresql-client` in the image that runs the
      deploy, use `docker_container=`, or run the backup elsewhere.
    - `UnsupportedBackupBackendError` — a dialect with no strategy (MySQL, SQL
      Server). Only Postgres and SQLite are covered.

    Both are raised **before** `backups/` is created, so a failure never leaves
    an empty directory behind for someone to mistake for a finished backup.

### The nightly job: uploads folder and retention

The dump holds the database, not the files it points at. `backup_dir` packs a
folder into a `.tar.gz` beside the dumps, and `prune` deletes what is past its
retention:

```python
# scripts/nightly_backup.py
from pathlib import Path

from tempest_fastapi_sdk.db import DatabaseBackup

from src.core.settings import settings

backup: DatabaseBackup = DatabaseBackup(settings.DATABASE_URL)
print(f"dump: {backup.backup()}")
print(f"uploads: {backup.backup_dir(Path('var/uploads'))}")
for removed in backup.prune(retention_days=14):
    print(f"removed: {removed}")
```

```text
dump: backups/app_20261224-141003.sqlite
uploads: backups/app.uploads_20261224-141003.tar.gz
removed: backups/app.uploads_20260101-030000.tar.gz
removed: backups/app_20260101-030000.sqlite
```

`prune` only looks at the names this class writes on its own: the database's dumps
(`<db>_<date>`) and the `backup_dir` archives (`<db>.<folder>_<date>.tar.gz`).
The dump of a database with another name in the same folder, and a file you named
by hand, stay where they are. The age comes from the date **in the name**, in UTC,
so copying the backups to another disk does not make them young again.

The most recent one of each kind always stays, however old: if the job stopped
running a month ago, the last good copy is still there. An empty file does not
count as a copy. The backup is written to `<name>.partial` and only takes its final
name when it is complete, so a process killed half way does not count either;
`prune` deletes that leftover once it is past the retention and a day old.

Two folders of the same name need a label each. Without one, `prune` treats them as
one, and the second archived in the same second fails with `FileExistsError`,
because `backup_dir` never overwrites:

```python
from pathlib import Path

from tempest_fastapi_sdk.db import DatabaseBackup

from src.core.settings import settings

backup: DatabaseBackup = DatabaseBackup(settings.DATABASE_URL)
backup.backup_dir(Path("customers/uploads"), label="uploads-customers")
backup.backup_dir(Path("drivers/uploads"), label="uploads-drivers")
```

!!! warning "Two databases of the same name, a folder each"
    `prune` recognizes the files by the database's name. Two services with a SQLite
    `app.db` each, writing to the same folder, would delete each other's backups.

The `.tar.gz` is also created `0600`, and `tar -xzf` recreates the folder by its
own name. If a file disappears while being read, `backup_dir` raises `OSError` and
deletes the partial archive; run it again, or pause writes to the folder. Writing
the archive inside the folder itself is refused with `ValueError`, otherwise each
run would pack the ones before it.

!!! info "Synchronous on purpose"
    `pg_dump` is a process and a file copy is disk I/O — neither gains anything
    from `async`. Call these from a CLI command or a deploy script; from async
    code, use `asyncio.to_thread(backup.backup)`.

### A copy off the server (`BackupSettings`)

A backup on the database's own disk goes with it. With a bucket configured, the whole
nightly job becomes one call: dump, folders, upload and retention on both sides.

```python
# src/core/settings.py
from tempest_fastapi_sdk.settings import (
    BackupSettings,
    BaseAppSettings,
    DatabaseSettings,
    EnvironmentSettings,
    StorageSettings,
)


class Settings(
    EnvironmentSettings,
    DatabaseSettings,
    BackupSettings,
    StorageSettings,
    BaseAppSettings,
):
    """Database, backup and the store that keeps the copy."""


settings: Settings = Settings()
```

```bash
# .env
ENV=production
BACKUP_ENABLED=true
BACKUP_BUCKET=app-backups
BACKUP_PREFIX=prod/
BACKUP_RETENTION_DAYS=7
BACKUP_REMOTE_RETENTION_DAYS=90
```

```python
# scripts/nightly_backup.py
import asyncio
from pathlib import Path

from tempest_fastapi_sdk.db import run_scheduled_backup

from src.core.settings import settings


async def main() -> None:
    """Run the backup, and fail the job when any step failed."""
    summary = await run_scheduled_backup(
        settings, settings.DATABASE_URL, dirs=[Path("var/uploads")]
    )
    summary.raise_for_failures()


asyncio.run(main())
```

Schedule the script from the project's root, with `-m` so `src` is found. In the
server's cron, every day at 3 am:

```text
0 3 * * * cd /srv/app && .venv/bin/python -m scripts.nightly_backup
```

With PostgreSQL, `pg_dump` has to exist where the script runs. When only the database's
container has it, pass `docker_container="<name>"` to `run_scheduled_backup`.

- **`BACKUP_ENABLED` starts `false`**: the call writes one log line and does nothing.
  Turn it on only where the backup should run.
- **The bucket uses the `STORAGE_*` credentials**, its own key in
  `STORAGE_BUCKET_CREDENTIALS` included. Use a bucket just for this, and private: one
  listed in `STORAGE_PUBLIC_BUCKETS` is refused, because a dump holds password hashes.
- **`BACKUP_KEEP_LOCAL=false`** deletes the local file once the bucket confirms an
  object of the same size. An upload that fails keeps the file.
- **A step that fails does not stop the others.** It is logged at `ERROR` and returned
  in `summary.failures`. Without `raise_for_failures()` the job still ends in success.
- **Retention waits for the new copy.** The local one only runs after a dump that
  worked; a folder or an upload that failed does not hold it. The bucket's only runs
  when no earlier step failed. On both sides the rules of `prune` apply: only names
  the SDK writes, and the newest of each kind stays.

!!! danger "One `BACKUP_PREFIX` per database"
    The SDK recognizes the copies by the **database's name**. Production and staging
    with an `app` database each, in the same bucket and prefix, are one to the
    retention: the job of one deletes the copies of the other. Use `prod/` and
    `staging/`, or a bucket each. A key that already exists is refused, but two uploads
    at the same instant can still overwrite each other.

!!! warning "A failed upload is not sent again"
    The next run sends its own dump, not the one left behind. That one stays in the
    local folder until it is past `BACKUP_RETENTION_DAYS`.

Check the bucket when the app starts, before the first night finds out:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from src.core.settings import settings


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Refuse to start in production with a backup bucket that takes no writes."""
    await settings.verify_backup_bucket()
    yield
```

It writes, lists, reads and deletes a small object, in at most 10 seconds: the four
permissions the credential needs. A bucket that is missing or not writable stops the
startup with `ENV=production`; elsewhere it is only logged. `ENV` comes from
`EnvironmentSettings`: without it, and without an overridden
[`is_production()`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/system-checks.md#production-marked-by-another-variable-is_production),
the startup is never stopped. To know
whether an outsider can **read** the bucket, use the
[visibility check](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/storage-visibility.md).

The S3 client does not interrupt a connection in progress, so the process can take
longer than that to end when the store does not answer.

From the command line:

```bash
tempest db backup --ship                # dump now, and upload
tempest db backups --remote             # list the bucket's copies
tempest db restore --from-bucket prod/app_20260727-104500.dump --yes
```

`--ship` uploads even with `BACKUP_ENABLED=false`. With `-o`, the file you named is
never deleted and goes to the bucket under the default name.

!!! danger "The dump carries no encryption of its own"
    Whoever reads the bucket reads the database, password hashes included. Keep the
    bucket private and its credential restricted to this service.

**Recap:** compose `BackupSettings`, give each database a private bucket and a
`BACKUP_PREFIX`, schedule `run_scheduled_backup` with `raise_for_failures()` and check the
bucket at startup. Now and then, restore a copy into a test database with
`tempest db restore --from-bucket`.

## Graceful shutdown: drain in-flight requests

On rollout, the orchestrator sends `SIGTERM` and, after a while, `SIGKILL`.
If a request is still running when the worker dies, it is severed — an
intermittent 502. `GracefulShutdownMiddleware`:

1. Once **draining**, replies `503` + `Retry-After` to new requests —
   including the health endpoint, which is what makes the load balancer stop
   routing to this pod.
2. **Counts** in-flight requests; `wait_drained()` waits for them to finish
   (with a timeout).

### What uvicorn already does on its own on `SIGTERM`

Before choosing where to trigger draining, look at what happens under
uvicorn. Measured with uvicorn in a subprocess, a 3 s request in flight and
`SIGTERM` 0.5 s later:

```text
after SIGTERM: /health ConnectError
in-flight /slow: 200
LIFESPAN-SHUTDOWN in_flight=0
LIFESPAN-DRAINED True
```

uvicorn **closes the listener right away** (the new request does not even
connect), **waits itself** for the in-flight request to finish, and only
**then** runs the lifespan shutdown. So a `begin_drain()` in the lifespan
shutdown arrives when no request is left — it never emits a `503`, and
`wait_drained()` returns `True` immediately. Under uvicorn, the wait for
in-flight requests is uvicorn's own, bounded by
`--timeout-graceful-shutdown`.

### Drain **before** `SIGTERM`

The `503` is only useful if it goes out while the listener still accepts
connections — that is, before `SIGTERM`. On Kubernetes that moment is the
`preStop` hook, which runs before the signal. Bind draining to a signal
uvicorn does **not** use (`SIGUSR1`) and send it from `preStop`:

```python
import signal

from fastapi import FastAPI

from tempest_fastapi_sdk.api import GracefulShutdownMiddleware

shutdown: GracefulShutdownMiddleware = GracefulShutdownMiddleware(drain_timeout=25.0)

app: FastAPI = FastAPI()
app.add_middleware(shutdown.wrap)
shutdown.install_signal_handlers((signal.SIGUSR1,))


@app.get("/health")
async def health() -> dict[str, str]:
    """Readiness: answers 503 as soon as draining starts."""
    return {"status": "ok"}
```

```yaml
lifecycle:
  preStop:
    exec:
      command: ["sh", "-c", "kill -USR1 1 && sleep 15"]
```

!!! info "`wrap` is pure ASGI; `dispatch` still works"
    `app.add_middleware(shutdown.wrap)` registers the layer as pure ASGI: a
    request counts as in flight until its last body chunk is sent, streamed
    responses included. The older wiring,
    `app.add_middleware(BaseHTTPMiddleware, dispatch=shutdown.dispatch)`, is
    still accepted, but pays `BaseHTTPMiddleware`'s per-request cost and
    releases the count as soon as the headers are ready.

Measured with the same app, sending `SIGUSR1` before `SIGTERM`:

```text
after SIGUSR1: /health 503 Retry-After= 5
after SIGTERM: /health ConnectError
in-flight /slow: 200
```

After `SIGUSR1`, every new request gets `503` with `Retry-After` — the
readiness probe fails and the pod leaves the load balancer — while the
in-flight request finishes with `200`. The `preStop` `sleep` gives that time
to happen; `SIGTERM` arrives afterwards, and uvicorn waits for whatever is
still in flight.

!!! warning "One process per pod"
    `kill -USR1 1` reaches the container's PID 1 — your `python main.py`
    when `CMD` uses the exec form. With `uvicorn --workers N`, PID 1 is the
    supervisor and the signal never reaches the workers; in that case run
    one worker per pod, or signal each worker.

!!! info "`install_signal_handlers` needs the main thread"
    `signal.signal` only works on the main thread; elsewhere the method does
    nothing. The measurement above calls the method at module level in a
    `main.py` started with `uvicorn.run(app)`. Do not pass `SIGTERM` or
    `SIGINT`: those belong to uvicorn.

Set the orchestrator's grace period (`terminationGracePeriodSeconds`) above
the `preStop` `sleep` plus uvicorn's `--timeout-graceful-shutdown`.

## Recap

- `AlembicHelper.safe_upgrade()` refuses destructive migrations
  (`DestructiveMigrationError`); `force=True` allows them;
  `pending_destructive_ops()` only inspects.
- `DatabaseBackup(url).backup()` / `.restore(path)` — per-dialect dump and
  restore (Postgres via `pg_dump`/`pg_restore`, SQLite by file copy) off the
  service's own `DATABASE_URL`.
- `.backup_dir(folder, label=...)` packs local uploads and `.prune(retention_days)` deletes this
  database's old backups, always keeping the most recent of each kind.
- `GracefulShutdownMiddleware` replies `503` while draining and
  `wait_drained()` waits for in-flight requests. Under uvicorn, trigger
  draining **before** `SIGTERM` (`install_signal_handlers((signal.SIGUSR1,))`
  + `preStop`): by the lifespan shutdown the listener is already closed and
  there is no request left to refuse.

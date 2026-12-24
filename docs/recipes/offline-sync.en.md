---
description: "Use to sync offline-first mobile apps or PWAs by delta, deletions included; covers `OwnedSyncService` (idempotent push with an owner), `make_sync_router`, pull and the watermark protocol."
---

# Offline-first sync (delta)

Mobile apps and PWAs work offline: they capture data with no network and sync
when the connection returns. The backend only has to answer one question —
*"what changed since the last time we talked?"* — and that includes **deleted
records**, otherwise they stay orphaned on the device forever.

This recipe wires that bidirectional flow (push + pull) with `OwnedSyncService`
and `make_sync_router`. You declare the table and the fields; the SDK takes care
of retries, ownership and deletion.

## The problem

The client stores data locally (IndexedDB, SQLite) and keeps a **watermark**:
the instant of the last successful sync. On the next sync it wants to:

1. **Push** — send what it created/edited offline. Since it may resend (retry,
   flaky network), the write must be **idempotent**.
2. **Pull** — receive everything that changed on the server since the
   watermark, including deletions, to mirror locally.

## The whole example

Copy this into `main.py`:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID

from fastapi import FastAPI, Header
from sqlalchemy import Index, String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    BaseRepository,
    BaseResponseSchema,
    BaseSchema,
    register_exception_handlers,
)
from tempest_fastapi_sdk.db import BaseUserModel, SoftDeleteMixin, user_id_column
from tempest_fastapi_sdk.sync import OwnedSyncService, make_sync_router


class UserModel(BaseUserModel):
    __tablename__ = "users"


class AnalysisModel(BaseModel, SoftDeleteMixin):
    __tablename__ = "analyses"
    __table_args__ = (
        Index("ix_analyses_user_id_updated_at", "user_id", "updated_at"),
    )

    user_id: Mapped[UUID] = user_id_column("users", index=False)
    animal: Mapped[str] = mapped_column(String(120), nullable=False)
    notes: Mapped[str] = mapped_column(String(2000), nullable=False, default="")


class AnalysisUpsertSchema(BaseSchema):
    animal: str
    notes: str = ""


class AnalysisResponseSchema(BaseResponseSchema):
    animal: str
    notes: str
    deleted_at: datetime | None


class AnalysisRepository(BaseRepository[AnalysisModel]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, model=AnalysisModel)


class AnalysisService(
    OwnedSyncService[
        AnalysisRepository,
        AnalysisModel,
        AnalysisUpsertSchema,
        AnalysisResponseSchema,
    ]
):
    response_schema = AnalysisResponseSchema
    writable_fields = ("animal", "notes")


db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")


def build_analyses(session: AsyncSession) -> AnalysisService:
    return AnalysisService(AnalysisRepository(session))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await db.connect()
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    yield
    await db.disconnect()


async def get_session() -> AsyncIterator[AsyncSession]:
    async with db.get_session_context() as session:
        yield session


async def current_user_id(x_user_id: UUID = Header()) -> UUID:
    return x_user_id


app = FastAPI(lifespan=lifespan)
register_exception_handlers(app)
app.include_router(
    make_sync_router(
        service_factory=build_analyses,
        session_factory=get_session,
        current_user_id=current_user_id,
        upsert_schema=AnalysisUpsertSchema,
        response_schema=AnalysisResponseSchema,
        prefix="/api/analyses",
    )
)


@app.post("/demo/users")
async def create_user(email: str) -> dict[str, UUID]:
    async with db.get_session_context() as session:
        user = UserModel(email=email, hashed_password="demo")
        session.add(user)
        await session.flush()
        user_id: UUID = user.id
    return {"id": user_id}
```

What each part does:

- **`SoftDeleteMixin`** brings `deleted_at`. Deleting marks the row instead of
  removing it, and the pull delivers that mark (the **tombstone**) to the other
  devices. Without the mixin, the service is not even built.
- **`writable_fields`** are the only fields copied from the payload. A `user_id`
  or an `is_active` sent by the client never reaches the database.
- **`deleted_at` in the response** is how the client recognizes a tombstone.
- **`owner_column`** is `"user_id"` by default. If your column is called
  `owner_id`, declare `owner_column = "owner_id"` on the class.

!!! tip "Integer keys"
    If your user's `id` is an integer, pass `int` as the fifth argument:
    `OwnedSyncService[Repo, Model, Upsert, Response, int]`.

## The push

Run it, create a user and send a record with an `id` generated by the client:

```bash
uv run uvicorn main:app

curl -X POST "localhost:8000/demo/users?email=ana@example.com"
# {"id":"2f1b..."}

curl -X PUT localhost:8000/api/analyses/0b7c1a52-6f0e-4a55-9a43-1a2f4f0f6f11 \
  -H "X-User-Id: 2f1b..." -H "Content-Type: application/json" \
  -d '{"animal": "Mimosa"}'
```

```json
{
  "id": "0b7c1a52-6f0e-4a55-9a43-1a2f4f0f6f11",
  "is_active": true,
  "created_at": "2026-12-24T15:00:51.697083Z",
  "updated_at": "2026-12-24T15:00:51.697088Z",
  "animal": "Mimosa",
  "notes": "",
  "deleted_at": null
}
```

Repeat the same `PUT` as many times as you like: it is still one row.

| Route | What it does |
| --- | --- |
| `GET /api/analyses/changes` | what changed since `since` |
| `PUT /api/analyses/{record_id}` | creates or replaces |
| `GET /api/analyses/{record_id}` | reads a live record |
| `DELETE /api/analyses/{record_id}` | leaves a tombstone |

What happens in each case:

| Situation | Answer |
| --- | --- |
| The same record sent again | `200`, with no duplicate |
| `PUT` on a deleted record | `200`, and it comes back |
| An `id` of another account, on any route | `404`, the same as an `id` that does not exist |
| `DELETE` repeated | `204`, and nothing changes |
| Two `PUT` at the same time with the same new `id` | one row; the last one wins |
| The same, from different accounts | one row, of the first; the second gets `404` |
| A text longer than the column or with a `NUL`, an integer out of range | `422`, with the field and the limit |

The two simultaneous cases are guaranteed by the database: the push is an
`INSERT … ON CONFLICT (id) DO UPDATE … WHERE user_id = :owner`. The second write
waits for the first to finish, on PostgreSQL and on SQLite
(`tests/sync/test_concurrency.py`).

!!! tip "What the client does with each answer"
    `5xx` and a dropped network are for trying again. So are `401`, `408` and `429`:
    refresh the token or honour `Retry-After` first. The other `4xx`, such as `404`
    and `422`, always get the same answer: take the record out of the queue and show
    the error, or it blocks the ones behind it.

!!! note "The `PUT` replaces"
    An optional field the client did not send gets the schema's default, not the
    old value. Always send the whole record. When you add a field, remember that
    an outdated app will not send it.

## Rules and side effects

The schema does not know whether the herd in the payload belongs to the same
account. Neither does the database: the foreign key only proves the row exists.
There are two hooks for that:

```python
from uuid import UUID

from tempest_fastapi_sdk.sync import OwnedSyncService

from src.db.models import AnalysisModel, HerdModel, OutboxModel
from src.db.repositories import AnalysisRepository
from src.schemas import AnalysisResponseSchema, AnalysisUpsertSchema


class AnalysisService(
    OwnedSyncService[
        AnalysisRepository,
        AnalysisModel,
        AnalysisUpsertSchema,
        AnalysisResponseSchema,
    ]
):
    response_schema = AnalysisResponseSchema
    writable_fields = ("animal", "notes", "herd_id")

    async def _validate(
        self, user_id: UUID, record_id: UUID, data: AnalysisUpsertSchema
    ) -> None:
        await self._require_owned(user_id, HerdModel, data.herd_id, field="herd_id")

    async def _after_save(
        self, user_id: UUID, record: AnalysisModel, data: AnalysisUpsertSchema
    ) -> None:
        self.repository.session.add(
            OutboxModel(topic="analysis.saved", payload={"id": str(record.id)})
        )
```

**`_validate`** runs after the ownership check and before the write.
`_require_owned` refuses a herd that belongs to another account, was deleted or
does not exist with the same `404`, saying which field is wrong:

```json
{
  "detail": "Resource not found",
  "code": "NOT_FOUND",
  "details": {},
  "field": "herd_id"
}
```

**`_after_save`** runs in the record's transaction. If it fails, the record is not
saved either. That is why the example writes an event to the
[outbox](outbox.md) instead of calling another service in there.

!!! warning "Repository signals do not fire on push"
    The push is a single statement that does not go through SQLAlchemy's unit of
    work. `POST_SAVE` and the others do not run; use `_after_save`.

## The migration

`tempest db revision -m "analyses"` generates this from your model:

```python
import sqlalchemy as sa
from alembic import op

from tempest_fastapi_sdk.db import UtcDateTime


def upgrade() -> None:
    """Create the synced table."""
    op.create_table(
        "analyses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            UtcDateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            UtcDateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("deleted_at", UtcDateTime(timezone=True), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("animal", sa.String(length=120), nullable=False),
        sa.Column("notes", sa.String(length=2000), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_analyses"),
    )
    op.create_index(
        "ix_analyses_user_id_updated_at", "analyses", ["user_id", "updated_at"]
    )


def downgrade() -> None:
    """Drop the table."""
    op.drop_table("analyses")
```

The index on owner and `updated_at` is the one the pull uses.

## The pull underneath

`GET /changes` calls `BaseRepository.changes_since`, which returns only what
changed after the watermark, in ascending `updated_at` order, paginated by cursor,
**with the tombstones**. You can use it directly when the table has no owner or
the scope is another one:

```python
from datetime import datetime
from uuid import UUID

from tempest_fastapi_sdk.db import ChangesPageDict

from src.db.models import AnalysisModel
from src.db.repositories import AnalysisRepository


async def pull_changes(
    repository: AnalysisRepository,
    *,
    user_id: UUID,
    since: datetime | None,
    cursor: str | None = None,
) -> ChangesPageDict[AnalysisModel]:
    """Return what changed since the client's watermark."""
    return await repository.changes_since(
        since,
        filters={"user_id": user_id},
        cursor=cursor,
        limit=100,
    )
```

!!! danger "On its own, it does not filter by owner"
    `OwnedSyncService` already passes the owner. When you call `changes_since` by
    hand, always pass `filters={"user_id": user_id}` (or the tenant scope),
    otherwise a client pulls the whole world's delta.

## The watermark protocol

This is the part that usually breaks. Follow it exactly:

1. **First sync:** call with `since=None`. Drain every page via `next_cursor`
   until `has_more` is `False`.
2. **Store the response's `server_time`** as the next `since` — do **not** use
   the max `updated_at` of the items, nor the device clock.
3. **Next sync:** send that `server_time` as `since`. The filter is
   `updated_at > since` (strict).

!!! tip "Why `server_time` and not the client clock"
    `server_time` is captured on the server **before** the query runs, by the
    same application-process `utcnow()` that stamps `updated_at` on the ORM
    `flush`. Both come from the application server's clock — not the
    database's, and not the device's —, so device clock skew does not enter
    the picture: a row stamped after the marker has a larger `updated_at` and
    surfaces on the next pull.

!!! check "The marker sits 5 seconds back"
    `updated_at` is stamped on `flush`, not on `commit`. A write that flushes
    before the pull and only commits after it carries an `updated_at` older
    than the pull: invisible to it (not yet committed) and, with the marker
    at "now", outside every later pull. So `server_time` is set
    `watermark_lag` behind the query start — `DEFAULT_SYNC_WATERMARK_LAG`,
    5 seconds — and the next pull re-reads that window. Measured with two
    sessions on a file-backed SQLite (flush in the first, pull in the
    second, commit, pull from the marker):

    | `watermark_lag` | pull during | next pull |
    | --- | --- | --- |
    | `timedelta(0)` | empty | empty — the row is lost |
    | default (5 s) | empty | `['straddler']` |

    The price is that a row changed inside the window arrives **twice**:
    apply items by upsert on `id`, as the push section already does. A
    write transaction longer than 5 seconds needs a larger
    `watermark_lag`.

!!! warning "What the window does not cover"
    - **A transaction longer than the window.** It falls outside again;
      raise `watermark_lag` or give the client a periodic resync with
      `since=None`.
    - **Several replicas.** Each process stamps with its own clock; skew
      between application servers larger than the window enters
      `updated_at`.
    - **Hand-written SQL** (`text(...)`, `psql`, another language). Such an
      `INSERT` falls back to `server_default=NOW()` — the database clock —,
      and such an `UPDATE` does not touch `updated_at`.

!!! warning "Tombstones are not optional"
    Keep `include_deleted=True` (the default). A pull that hides deleted rows
    leaves them stranded on the device forever, because the client never learns
    they are gone.

## Comparison filters

`changes_since` is sugar over a more general feature: the `<column>__<op>`
suffix on any `filters`. Available in `list`, `paginate`, `cursor_paginate`,
`count` and so on.

```python
import asyncio
from datetime import datetime, timedelta, timezone
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.db.repositories import AnalysisRepository

# In a service the session comes from `db.get_session_context()`; here, SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

repo = AnalysisRepository(session)

watermark = datetime.now(timezone.utc) - timedelta(hours=1)


async def main() -> None:
    """Run this example."""
    # updated_at > watermark (timestamp precision)
    await repo.list(filters={"updated_at__gt": watermark})

    # range: 1 <= value <= 10
    await repo.list(filters={"value__gte": 1, "value__lte": 10})

    # not equal
    await repo.list(filters={"status__ne": "archived"})


asyncio.run(main())
```

Operators: `gt`, `gte`, `lt`, `lte`, `ne`. On `ne`, a `None` value becomes
`col IS NOT NULL`. On the other four `None` has no reading at all, so the
condition is dropped — with a `DroppedFilterWarning` naming the key, so the
filter does not vanish in silence and hand the query more rows than you
asked for.

!!! note "Different from `start_in` / `end_in`"
    `start_in` / `end_in` filter by **whole day** over `created_at`. The `__gt`
    operators are by **timestamp**, on any column — which is what the sync
    watermark needs.

## Recap

- Use the **client id as the PK**: the push becomes an idempotent upsert.
- Mix in **`SoftDeleteMixin`**: deletions become tombstones the pull delivers.
- **`OwnedSyncService`** writes only the `writable_fields`, answers `404` for what
  belongs to another account and brings back what was deleted.
- **`make_sync_router`** mounts the four routes; call it once per resource.
- Rules go in **`_validate`**, effects in the same transaction in
  **`_after_save`**.
- Persist the response's **`server_time`** as the next `since`, not the device
  clock.
- Underneath, the **`__gt/gte/lt/lte/ne`** operators work in any `filters`.

Full reference at
[`tempest_fastapi_sdk.sync`](../../../reference/admin-data-api/sync/).

---
description: "Use to write many rows at once through the repository, keeping or bypassing the unit of work, including idempotent inserts with ON CONFLICT DO NOTHING."
---

# 5. Bulk operations

Use to write many rows at once, keeping or bypassing the unit of work, including idempotent inserts (ON CONFLICT DO NOTHING).

Part of the [Database](../database.md) recipe.

For volume, row-by-row ORM is expensive. The repository offers two
families: those that **keep** the unit-of-work (instances refreshed back)
and those that **bypass** it (a single statement, no refresh).

```python
import asyncio

from tempest_fastapi_sdk import BaseRepository

from db_setup import db
from src.db.models import UserModel


async def main() -> None:
    """Run this example."""
    m1, m2, m3 = (UserModel(name=n, email=f"{n}@x.com") for n in "abc")
    async with db.get_session_context() as session:
        repository = BaseRepository(session, model=UserModel)
        # Keeps the UoW — attached, refreshed instances
        created = await repository.add_all([m1, m2, m3])      # several INSERTs, 1 tx
        u1, u2 = created[0], created[1]
        updated = await repository.update_many([u1, u2])      # several UPDATEs, 1 tx

        # Bypasses the UoW — one statement, scales better (>= 50 rows)
        n = await repository.bulk_create_values([
            {"name": "A", "email": "a@x.com", "password_hash": "..."},
            {"name": "B", "email": "b@x.com", "password_hash": "..."},
        ])  # INSERT ... VALUES (...), (...) — returns row count

        n = await repository.bulk_update(
            filters={"is_active": False},
            values={"is_active": True},
        )  # UPDATE ... WHERE — returns affected row count

        n = await repository.bulk_upsert(
            rows=[{"sku": "ABC", "price": 10}, {"sku": "DEF", "price": 20}],
            conflict_columns=["sku"],          # requires a UNIQUE index
            update_columns=["price"],          # None = update everything but PK + conflict
        )  # INSERT ... ON CONFLICT DO UPDATE — Postgres and SQLite


asyncio.run(main())
```

!!! warning "`bulk_update` refuses an empty filter"
    Passing `filters={}` raises `ValueError` — it's the guard against an
    accidental table-wide UPDATE. To genuinely update every row, pass an
    explicit always-true condition.

!!! danger "`bulk_*` does not refresh the session"
    `bulk_create_values`, `bulk_update` and `bulk_upsert` emit a raw
    statement and do **not** refresh or attach instances to the session.
    Use them when you don't need the ORM objects back. If you need the
    instances, use `add_all` / `update_many`.

!!! note "`bulk_upsert` is dialect-specific"
    Postgres and SQLite have native upsert. Other dialects raise
    `NotImplementedError` — fall back to a `SELECT FOR UPDATE` + `UPDATE`
    loop.

## Idempotent insert (ON CONFLICT DO NOTHING)

Sometimes the conflict **is the expected case**. Picture a routine that
materializes a task's occurrences (`unique(task, occurs_on)`), called by
the route and by a sweep, sometimes at the same time: every round tries to
insert the same rows, and what you want is to create only the missing
ones — no duplicates, no failure, and no rollback of the caller's
transaction.

`on_conflict="nothing"` emits `INSERT ... ON CONFLICT (...) DO NOTHING`:
the existing row stays untouched and the database itself drops the new
one.

```python
import asyncio
from datetime import date
from uuid import UUID

from sqlalchemy import Date, String, UniqueConstraint
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.pool import StaticPool
from tempest_fastapi_sdk import BaseModel, BaseRepository


class OccurrenceModel(BaseModel):
    """One occurrence of a task on a given day."""

    __tablename__ = "occurrences"
    __table_args__ = (UniqueConstraint("task", "occurs_on"),)

    task: Mapped[str] = mapped_column(String(32))
    occurs_on: Mapped[date] = mapped_column(Date)


def occurrences(*days: int) -> list[dict[str, object]]:
    """Build one row per day of October 2026 for the task ``math``."""
    return [{"task": "math", "occurs_on": date(2026, 10, day)} for day in days]


async def main() -> None:
    """Materialize the same occurrences twice and see what each call created."""
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)

    async with AsyncSession(engine) as session:
        repository = BaseRepository(session, model=OccurrenceModel)

        created: int = await repository.bulk_upsert(
            occurrences(1, 2, 3),
            conflict_columns=["task", "occurs_on"],
            on_conflict="nothing",
        )
        print("first round:", created)

        again: int = await repository.bulk_upsert(
            occurrences(1, 2, 3),
            conflict_columns=["task", "occurs_on"],
            on_conflict="nothing",
        )
        print("same rows again:", again)

        new_ids: list[UUID] = await repository.bulk_upsert(
            occurrences(3, 4, 5),
            conflict_columns=["task", "occurs_on"],
            on_conflict="nothing",
            returning_ids=True,
        )
        print("ids created:", len(new_ids))
        print("rows in the table:", await repository.count())

    await engine.dispose()


asyncio.run(main())
```

Running it prints:

```text
first round: 3
same rows again: 0
ids created: 2
rows in the table: 5
```

Piece by piece:

* **The return value is the number of rows actually inserted.** It comes
  from `RETURNING` the primary key, not from the driver's `rowcount`, so
  the second round really returns `0`.
* **`returning_ids=True` returns the created `id`s** (`list[UUID]`)
  instead of the count. Use it to publish one event per new row: only the
  rows this call created show up, never the ones that already existed. The
  order is the database's, not the order of `rows`.
* **No rollback.** The database resolves the conflict without an
  exception, so a surrounding `repository.transaction()` stays intact.
* **Concurrency.** Two sessions inserting the same keys neither duplicate
  nor fail: the second waits for the first one's `COMMIT` and skips the
  keys it created. Measured on PostgreSQL 16 and SQLite 3.47
  (`tests/db/test_bulk_upsert_conflict.py`).

!!! warning "Only the conflict on `conflict_columns` is skipped"
    A violation of **another** constraint (another unique index, a foreign
    key, `NOT NULL`) still raises the repository's conflict exception, as
    `bulk_create_values` does.

!!! note "`update_columns` does not go with `on_conflict='nothing'`"
    A non-empty `update_columns` with `on_conflict="nothing"` raises
    `ValueError`: the list would be ignored, and it is almost always a
    mistaken call. The reverse too: `on_conflict="update"` with no column
    to update (`update_columns=[]`) raises `ValueError` pointing to
    `"nothing"`.

??? info "What the number means in each mode"
    | Call | Returns |
    | --- | --- |
    | `on_conflict="update"` (default) | the driver's `rowcount`: inserted **+** updated (on PostgreSQL and SQLite a conflicting row counts once) |
    | `on_conflict="nothing"` | inserted rows only, counted from `RETURNING` (`0` when all already existed) |
    | `returning_ids=True` with `"nothing"` | the created `id`s |
    | `returning_ids=True` with `"update"` | the `id`s inserted **or** updated — neither dialect tells the two apart portably |

    `bulk_create_values` returns the driver's `rowcount`. A real `0` comes
    back as `0`; only a driver that answers `-1` (count unknown) falls back
    to `len(rows)`.

## Upsert with expressions, rows back and inside a transaction

Use when copying the incoming value is not enough: a counter that adds up,
a level that escalates, the updated row back, or the upsert as one step of
a larger transaction.

- `set_` replaces `update_columns` and accepts SQL expressions. When the
  expression needs the incoming value, pass a function: it receives
  `excluded` and returns the mapping.
- `returning="rows"` returns the model instances, inserted **or** updated.
  `"ids"` and `"count"` are the modes that already existed
  (`returning_ids=True`/`False`).
- `commit=False` only flushes, and the caller commits.
- `dialect_insert(session, Model)` is PostgreSQL's or SQLite's `insert`,
  picked from the session's dialect. Use it for what `bulk_upsert` does not
  cover, such as a single-row `ON CONFLICT DO NOTHING` with `RETURNING` to
  tell whether it was inserted.

```python
import asyncio

from typing import Any

from sqlalchemy import String, case
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.pool import StaticPool
from sqlalchemy.sql.base import ReadOnlyColumnCollection
from tempest_fastapi_sdk import BaseModel, BaseRepository
from tempest_fastapi_sdk.db import dialect_insert


class ErrorCountModel(BaseModel):
    """How many times an error fingerprint was seen."""

    __tablename__ = "error_counts"

    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    occurrences: Mapped[int] = mapped_column(default=1)
    level: Mapped[str] = mapped_column(String(16), default="warning")


def bump(excluded: ReadOnlyColumnCollection[str, Any]) -> dict[str, object]:
    """Add the incoming count and escalate to ``error`` from the third hit."""
    return {
        "occurrences": ErrorCountModel.occurrences + excluded.occurrences,
        "level": case(
            (ErrorCountModel.occurrences >= 2, "error"),
            else_=ErrorCountModel.level,
        ),
    }


async def main() -> None:
    """Count the same error three times, then insert one inside a transaction."""
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)

    async with AsyncSession(engine) as session:
        repository = BaseRepository(session, model=ErrorCountModel)

        for _ in range(3):
            rows: list[ErrorCountModel] = await repository.bulk_upsert(
                [{"fingerprint": "boom", "occurrences": 1}],
                conflict_columns=["fingerprint"],
                set_=bump,
                returning="rows",
            )
        print("after three hits:", rows[0].occurrences, rows[0].level)


    async with AsyncSession(engine) as session, session.begin():
        repository = BaseRepository(session, model=ErrorCountModel)
        await repository.bulk_upsert(
            [{"fingerprint": "quiet"}],
            conflict_columns=["fingerprint"],
            on_conflict="nothing",
            commit=False,
        )
        stmt = (
            dialect_insert(session, ErrorCountModel)
            .values(fingerprint="quiet")
            .on_conflict_do_nothing(index_elements=["fingerprint"])
            .returning(ErrorCountModel.id)
        )
        inserted = (await session.execute(stmt)).scalar_one_or_none()
        print("second insert of 'quiet' created a row:", inserted is not None)
        print("rows inside the transaction:", await repository.count())

    await engine.dispose()


asyncio.run(main())
```

Running it prints:

```text
after three hits: 3 error
second insert of 'quiet' created a row: False
rows inside the transaction: 2
```

Piece by piece:

* **The `set_` function runs once, with the statement's `excluded`.**
  `ErrorCountModel.occurrences` is the value in the table, and
  `excluded.occurrences` is the incoming one. The `case` reads the value
  before the update, so the level becomes `error` on the third hit.
* **`returning="rows"` returns the row already updated.** An instance
  already in the session gets the new values (`populate_existing`). After
  the commit, which expires the instances, they are reloaded with a single
  `SELECT ... IN`, so reading `rows[0].occurrences` outside it does not
  raise `MissingGreenlet`.
* **`commit=False` joins the caller's transaction.** The surrounding
  `session.begin()` commits (or rolls back). It behaves like a repository
  built with `autocommit=False`, for this call only.
* **`dialect_insert` executes nothing.** You build the statement with
  `on_conflict_do_nothing`/`on_conflict_do_update` and `.returning(...)`,
  which both dialects have, and execute it on the session. The same code was
  measured on PostgreSQL 16 and SQLite (`tests/db/test_dialect_insert.py`).
  Any other dialect raises `NotImplementedError`.

!!! note "`set_` does not combine with `update_columns` or `"nothing"`"
    Passing both raises `ValueError`, and so does `returning` together
    with `returning_ids=True`.

**Recap:** `add_all`/`update_many` when you want the instances back;
`bulk_*` when you want throughput. An empty filter on `bulk_update` is a
deliberate error. An expected conflict is
`bulk_upsert(on_conflict="nothing")`, with `returning_ids=True` when you
need to know which rows were created. Counters and escalation are `set_`
with expressions; `returning="rows"` brings the updated row back;
`commit=False` puts the upsert in your transaction; and `dialect_insert`
covers the `ON CONFLICT` that `bulk_upsert` does not build.

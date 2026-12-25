# Deletion impact

Use this when a screen has to say, **before** confirming, "deletes 3 items and
detaches 1 note" or "cannot be deleted: there is 1 shipment".

Part of the [Database](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database.md) recipe.

Counting that by hand takes one query per child table, and the table created
next month is left out with no warning. `deletion_impact` reads the foreign keys
of the `MetaData` and the model's `relationship()`s: a new table with a key to
the record joins the count by itself, with or without a mapped model.

## An example that runs

Use this block to see the whole answer. Save it as `impact.py`, install with
`uv add "tempest-fastapi-sdk[sqlite]"` and run `uv run python impact.py`.

```python
# impact.py

import asyncio
from uuid import UUID

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.db import DeletionImpact, deletion_impact


class OrderModel(BaseModel):
    """The order the screen wants to delete."""

    __tablename__ = "orders"


class OrderItemModel(BaseModel):
    """Goes with the order."""

    __tablename__ = "order_items"

    order_id: Mapped[UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE")
    )


class NoteModel(BaseModel):
    """Stays, without the order."""

    __tablename__ = "notes"

    order_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("orders.id", ondelete="SET NULL")
    )


class ShipmentModel(BaseModel):
    """Prevents the delete."""

    __tablename__ = "shipments"

    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"))


async def main() -> None:
    """Create an order with children and show the impact of deleting it."""
    db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables(BaseModel.metadata)
    async with db.get_session_context() as session:
        order: OrderModel = OrderModel()
        session.add(order)
        await session.flush()
        session.add_all([OrderItemModel(order_id=order.id) for _ in range(3)])
        session.add_all([NoteModel(order_id=order.id), ShipmentModel(order_id=order.id)])
        await session.commit()

        impact: DeletionImpact = await deletion_impact(session, OrderModel, order.id)
        print(impact.deleted)
        print(impact.detached)
        print(impact.blocking)
        print(impact.blocked)
    await db.disconnect()


asyncio.run(main())
```

```text
{'order_items': 3}
{'notes': 1}
{'shipments': 1}
True
```

- **`deleted`**: rows that go along. The record itself is not counted.
- **`detached`**: rows that stay and lose the reference.
- **`blocking`**: rows that make the delete fail. `blocked` is `True` when there
  is any, and then nothing is deleted: `deleted` and `detached` say what would
  happen once those rows were out of the way.

Each row is counted **once**. If one path detaches it and another deletes it, it
is in `deleted`; if it blocks, it is only in `blocking`. The key is the table
name: the label on the screen ("items", "notes") belongs to your service.

A record that does not exist raises `NotFoundException` (404). A composite
primary key goes as a tuple: `deletion_impact(session, SeatModel, (1, 12))`.

## Say how you delete

Use this section to choose `orm_cascade`: the two ways of deleting **do not
reach the same rows**.

| You delete with | Pass | What counts |
| --- | --- | --- |
| `repository.delete`, `delete_batch`, `delete_many` | nothing (`orm_cascade=False`) | only the `ON DELETE` of each key |
| `session.delete(instance)`, `repository.delete_audited` | `orm_cascade=True` | the `relationship()`s first, the keys on what is left |

`repository.delete` runs a plain `DELETE`, and SQLAlchemy does not apply
`relationship(cascade=...)` to it. With `cascade="all, delete-orphan"` and a key
without `ondelete`, the same child blocks one way and goes along the other:

```python
from uuid import UUID

from sqlalchemy import ForeignKey
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.db import DeletionImpact, deletion_impact


class ShelfModel(BaseModel):
    """A shelf that owns its books only in the mapper."""

    __tablename__ = "shelves"

    books: Mapped[list["BookModel"]] = relationship(cascade="all, delete-orphan")


class BookModel(BaseModel):
    """A book whose key declares no `ondelete`."""

    __tablename__ = "books"

    shelf_id: Mapped[UUID] = mapped_column(ForeignKey("shelves.id"))


async def compare(session: AsyncSession, shelf_id: UUID) -> None:
    """Show both answers for a shelf with 2 books."""
    by_statement: DeletionImpact = await deletion_impact(session, ShelfModel, shelf_id)
    by_session: DeletionImpact = await deletion_impact(
        session, ShelfModel, shelf_id, orm_cascade=True
    )
    print(by_statement.blocking)  # {'books': 2}
    print(by_session.deleted)  # {'books': 2}
```

With `orm_cascade=True`, these combinations tend to surprise:

| `relationship()` | Key | Result |
| --- | --- | --- |
| no `cascade`, no `passive_deletes` | `CASCADE`, nullable column | **detaches**: the ORM writes `NULL` before the `DELETE` |
| no `cascade`, no `passive_deletes` | `CASCADE`, `NOT NULL` column | **blocks**: the `NULL` is refused |
| `passive_deletes=True` or `"all"` | any | the key decides |
| `viewonly=True` | any | the key decides |

## What the count includes

Use this section to check that the number on the screen is the one you expect.

- **Soft-deleted rows count.** A physical delete also reaches what already had
  `deleted_at` or `is_active=False`, so it is in the number. There is no
  separate count.
- **What is pending in the session does not count.** The read neither triggers a
  `flush` nor loads an entity. If you have just called `session.add(...)`, run
  `await session.flush()` first.
- **An already loaded collection is not looked at.** With
  `passive_deletes=True` and a `cascade`, the ORM also deletes the children that were in memory;
  the prediction assumes the collection is not loaded.
- **The tenant is not checked.** In a multi-tenant service, fetch the record
  through `TenantScopedRepository` first: the function counts for any `id` that
  exists.
- **Your own triggers do not count**, nor does a key that exists in the database
  and not in the `MetaData`.

!!! warning "It is a prediction, not a lock"
    Between the count and the delete, another transaction may create a child.
    Handle the database's refusal too, with the `delete_conflict_exception` of
    the [repository](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/repository.md).

## When the database's order decides

Use this section if `blocking` brought a row you expected in `deleted`.

A row may go along through one key and prevent the delete through another: the
item that goes with the order and points at a product, when order and product
both go with the company. If the item is already gone when the database checks
the product, the delete goes through; if not, it is refused. The order is the
one the keys were created in, and `deletion_impact` reads it from the catalog:

| Key holding the row | PostgreSQL | SQLite |
| --- | --- | --- |
| `RESTRICT` | depends on the order | depends on the order |
| no `ondelete` (`NO ACTION`) | depends on the order | checked when the statement ends: goes through |
| `NO ACTION` with `DEFERRABLE INITIALLY DEFERRED` | checked at `COMMIT`: goes through | checked at `COMMIT`: goes through |

!!! tip "Not to depend on the order"
    Declare `ondelete="CASCADE"` on the second key too, or give it
    `deferrable=True, initially="DEFERRED"`.

With `orm_cascade=True`, SQLAlchemy orders the `DELETE`s by `relationship()`, not
by key. Two children deleted by the ORM and linked to each other only by a key,
with no `relationship()`, go to `blocking` even when the order would have worked
out. Declaring the `relationship()` fixes both.

## Cost

Use this section before calling this in a listing.

It reads in blocks, primary keys only: up to 5,000 parameters per statement.
Every row reached takes one key in memory, so a record with hundreds of
thousands of children costs seconds. Call it on the confirmation screen of
**one** record, not for each row of a list.

Only PostgreSQL and SQLite are tested. SQLite needs its foreign keys on, which is
the default of `AsyncDatabaseManager`.

## Recap

- `deletion_impact(session, Model, id)` returns `deleted`, `detached`,
  `blocking` and `blocked`, per table, writing nothing.
- Pass `orm_cascade=True` if the delete is a `session.delete` or
  `delete_audited`; the default is what `repository.delete` does.
- Soft-deleted rows are in the count; what is pending in the session is not.
- To export or erase the data of a data subject (LGPD), use
  [`SubjectGraph`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/subject-data.md).

---
description: "Use to adopt the SDK on a database already in production: integer keys, naive UTC timestamps and tables without is_active, composing BaseModel's mixins."
---

# Adopt an existing schema

Use when the database already exists and its tables do not have
`BaseModel`'s shape: integer keys, `TIMESTAMP WITHOUT TIME ZONE` or an
`is_active` with a different meaning.

Part of the [Database](../database.md) recipe.

`BaseModel` fixes three choices: a UUID `id`, `is_active` defaulting to
`True`, and timezone-aware `created_at`/`updated_at`. On a new service that
is what you want. On a service with dozens of integer-keyed tables in production,
changing the key means migrating every FK and invalidating every token that
carries the `id` in `sub`.

So `BaseModel` is a composition of mixins, and you can assemble only the
columns your table actually has:

| Mixin | Columns | Database type |
| --- | --- | --- |
| `UUIDPrimaryKeyMixin` | `id: UUID` | `UUID` (PostgreSQL), `CHAR(32)` (SQLite) |
| `IntegerPrimaryKeyMixin` | `id: int` | `SERIAL` (PostgreSQL), `INTEGER` (SQLite) |
| `ActiveFlagMixin` | `is_active: bool` | `BOOLEAN`, default `True` |
| `TimestampMixin` | `created_at`, `updated_at` | `TIMESTAMP WITH TIME ZONE` (`UtcDateTime`) |
| `NaiveTimestampMixin` | `created_at`, `updated_at` | `TIMESTAMP WITHOUT TIME ZONE` (`NaiveUtcDateTime`) |

`BaseModel` is `UUIDPrimaryKeyMixin + ActiveFlagMixin + TimestampMixin` over
`AsyncAttrs` and `DeclarativeBase`. The DDL it emits did not change.

## Integer key and naive timestamps

Use when tables have `id SERIAL` and store UTC in a column without timezone.

```python
# src/db/models/order.py

from sqlalchemy import String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tempest_fastapi_sdk.db import IntegerPrimaryKeyMixin, NaiveTimestampMixin


class Base(DeclarativeBase):
    """The service's declarative base, which predates the SDK."""


class OrderModel(IntegerPrimaryKeyMixin, NaiveTimestampMixin, Base):
    """An order in a table that is already in production."""

    __tablename__ = "orders"

    code: Mapped[str] = mapped_column(String(32), nullable=False)
```

On PostgreSQL this table comes out as:

```sql
CREATE TABLE orders (
	code VARCHAR(32) NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT timezone('utc', now()) NOT NULL,
	updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT timezone('utc', now()) NOT NULL,
	PRIMARY KEY (id)
)
```

What each piece does:

- **`IntegerPrimaryKeyMixin`** declares `id: Mapped[int]` with
  `autoincrement=True`. The type-checker sees `int` (measured with mypy
  `--strict` and pyright).
- **`NaiveTimestampMixin`** uses `NaiveUtcDateTime`. A UTC-aware value
  (`datetime.UTC`, `timezone.utc`) is stored without the zone; a naive value
  passes as is; reads always return a naive `datetime`.
- **The server default is UTC even outside UTC.** `now()` on a column
  without timezone stores the wall clock of the session `TimeZone`. So
  PostgreSQL gets `timezone('utc', now())`: with the session on
  `America/Sao_Paulo`, a raw `INSERT` stored `17:37` while
  `now()::timestamp` returned `14:37` (PostgreSQL 16, asyncpg). On SQLite
  the default is `CURRENT_TIMESTAMP`, which is already UTC.

!!! warning "A non-UTC offset is refused"
    `NaiveUtcDateTime` does not convert `-03:00` to UTC for you: it raises
    `ValueError` (wrapped in `StatementError` at flush), with the message
    `NaiveUtcDateTime only accepts naive or UTC datetimes`. Converting
    silently would hide the bug of whoever built the value in the wrong zone.

## Table without `is_active`

Use when the table has no `is_active`, or has one with another default.
Leave `ActiveFlagMixin` out and declare the column as it is:

```python
# src/db/models/coupon.py

from sqlalchemy import Boolean
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tempest_fastapi_sdk.db import IntegerPrimaryKeyMixin, NaiveTimestampMixin


class Base(DeclarativeBase):
    """The service's declarative base."""


class CouponModel(IntegerPrimaryKeyMixin, NaiveTimestampMixin, Base):
    """A coupon that starts inactive until the campaign begins."""

    __tablename__ = "coupons"

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
```

`SoftDeleteMixin` (the `deleted_at` column) stays independent and composes
with any of these.

## The response schema

Use `BaseResponseSchema[int]` when the key is an integer. Unsubscripted,
`BaseResponseSchema` keeps `id: UUID`:

```python
# src/schemas/order.py

from tempest_fastapi_sdk.schemas import (
    BaseResponseSchema,
    PrimaryKeySchemaMixin,
    TimestampSchemaMixin,
)


class CouponResponseSchema(BaseResponseSchema[int]):
    """A coupon response: integer id, is_active and timestamps."""

    code: str


class OrderResponseSchema(PrimaryKeySchemaMixin[int], TimestampSchemaMixin):
    """An order response, whose table has no is_active."""

    code: str
```

`TimestampSchemaMixin` normalizes to aware UTC after validation. So the
naive value coming out of the column goes on the wire with `Z`:
`OrderResponseSchema(id=1, code="A1", created_at=datetime(2024, 1, 1), ...)`
serializes `"created_at":"2024-01-01T00:00:00Z"`.

| Schema mixin | Field |
| --- | --- |
| `PrimaryKeySchemaMixin[IdT]` | `id: IdT` (`UUID` unsubscripted) |
| `ActiveFlagSchemaMixin` | `is_active: bool` |
| `TimestampSchemaMixin` | `created_at`, `updated_at`, normalized to UTC |

## Migrations

The Alembic `render_enum_types` hook writes `NaiveUtcDateTime` as
`sa.TIMESTAMP(timezone=False)`, the same way it already wrote `UtcDateTime`
as `sa.TIMESTAMP(timezone=True)`. The generated migration imports nothing
from the SDK.

## Recap

- `BaseModel` did not change: it is the composition of
  `UUIDPrimaryKeyMixin`, `ActiveFlagMixin` and `TimestampMixin`.
- An existing database composes only what it has: `IntegerPrimaryKeyMixin`
  for `SERIAL`, `NaiveTimestampMixin` for `TIMESTAMP WITHOUT TIME ZONE`, and
  `is_active` declared by hand when its meaning differs.
- `NaiveUtcDateTime` stores naive UTC, reads naive, and refuses other zones.
- `BaseResponseSchema[int]` for integer keys; the schema mixins for tables
  without `is_active`.

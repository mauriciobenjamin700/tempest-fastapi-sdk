---
description: "Use to give percentage or fixed discounts by coupon, with a window and total and per-user limits; covers quoting, claiming under concurrency, release and migration."
---

# Discount coupons

The customer types `WELCOME10` and expects 10% off. The arithmetic is simple;
the limit is the hard part. If you check "any use left?" and only then write, two
customers in the same second take the last use.

The `tempest_fastapi_sdk.coupons` module splits the job:

- **`evaluate`** answers the screen: how much comes off, or why it does not apply.
  It spends nothing and never raises for a business rule;
- **`claim`** spends the use, inside the purchase's transaction, with the coupon's
  row locked and every rule checked again;
- **`release`** gives the use back when the purchase expires or is cancelled.

!!! info "No extra"
    The module uses only the SDK core. Money is whole cents and a percentage is
    basis points: `1000` is 10%.

## The whole example

Copy it into `main.py`. It uses SQLite, creates the tables and one coupon, and
takes the user from a header.

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import FastAPI, Header
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    BaseRepository,
    register_exception_handlers,
)
from tempest_fastapi_sdk.coupons import (
    BaseCouponModel,
    CouponDiscountKindEnum,
    CouponService,
    make_coupon_model,
    make_coupon_redemption_model,
    make_coupons_router,
)
from tempest_fastapi_sdk.db import BaseUserModel, transaction


class UserModel(BaseUserModel):
    __tablename__ = "users"


CouponModel = make_coupon_model()
CouponRedemptionModel = make_coupon_redemption_model()

db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")


def build_coupons(session: AsyncSession) -> CouponService[BaseCouponModel]:
    return CouponService(
        coupons=BaseRepository(session, model=CouponModel),
        redemptions=BaseRepository(session, model=CouponRedemptionModel),
    )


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
    make_coupons_router(
        service_factory=build_coupons,
        session_factory=get_session,
        current_user_id=current_user_id,
    )
)


@app.post("/demo/setup")
async def setup() -> dict[str, UUID]:
    async with db.get_session_context() as session:
        user = UserModel(email=f"{uuid4()}@example.com", hashed_password="demo")
        session.add(user)
        session.add(
            CouponModel(
                code="WELCOME10",
                discount_kind=CouponDiscountKindEnum.PERCENT.value,
                discount_value=1000,
                max_redemptions=100,
                max_redemptions_per_user=1,
            )
        )
        await session.flush()
        user_id: UUID = user.id
    return {"user_id": user_id}


@app.post("/demo/orders")
async def buy(user_id: UUID, code: str) -> dict[str, UUID | int]:
    order_id = uuid4()
    price_cents = 5000
    async with db.get_session_context() as session, transaction(session):
        redemption = await build_coupons(session).claim(
            code,
            user_id=user_id,
            reference_id=order_id,
            amount_cents=price_cents,
        )
        total_cents: int = redemption.total_cents
    return {"order_id": order_id, "total_cents": total_cents}
```

Run it and try:

```bash
uv run uvicorn main:app

curl -X POST localhost:8000/demo/setup
# {"user_id":"2f1b..."}

curl -X POST localhost:8000/api/coupons/quote \
  -H "X-User-Id: 2f1b..." -H "Content-Type: application/json" \
  -d '{"code": "welcome10", "amount_cents": 5000}'
```

```json
{
  "code": "WELCOME10",
  "amount_cents": 5000,
  "discount_cents": 500,
  "total_cents": 4500,
  "currency": "BRL",
  "rejection": null
}
```

Buy with `POST /demo/orders?user_id=2f1b...&code=WELCOME10` and quote again: the
answer is still `200`, now with `"rejection": "USER_LIMIT_REACHED"` and no
discount. The screen shows the reason next to the field. Trying to buy once more
returns `409` with the same reason in `details`.

!!! warning "A quote does not reserve"
    Between the quote and the purchase, somebody else may take the last use. That
    is why `claim` checks everything again, and why the price it takes is the one
    the server computed, never the one the client sent.

## Spending the use with the purchase

`claim` joins the caller's transaction. If the order fails later, the use comes
back by itself. If the coupon is refused, only the `claim` is undone, so you can
catch it and sell at full price in the same block:

```python
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.db import transaction
from tempest_fastapi_sdk.exceptions import CouponRejectedException

from src.api.dependencies.services import build_coupons
from src.db.models import OrderModel


async def create_order(
    session: AsyncSession, user_id: UUID, price_cents: int, code: str | None
) -> OrderModel:
    """Create the order, with the discount when the coupon still applies."""
    orders = BaseRepository(session, model=OrderModel)
    async with transaction(session):
        order = await orders.add(OrderModel(user_id=user_id, total_cents=price_cents))
        if code is not None:
            try:
                redemption = await build_coupons(session).claim(
                    code,
                    user_id=user_id,
                    reference_id=order.id,
                    amount_cents=price_cents,
                )
                order.total_cents = redemption.total_cents
            except CouponRejectedException:
                order.coupon_refused = True
    return order


async def cancel_order(session: AsyncSession, order: OrderModel) -> None:
    """Cancel the order and give the coupon use back."""
    async with transaction(session):
        order.is_active = False
        await build_coupons(session).release(order.id)
```

`reference_id` is your purchase, and it is what makes the calls repeatable:

- `claim` again for the same purchase returns the first redemption and spends no
  other use;
- `release` again returns `False` and does not give back two uses;
- a purchase holds **one** coupon at a time. Changing the coupon, or the price,
  takes a `release` first; without it `claim` raises
  `CouponReferenceConflictException`.

!!! tip "Claim near the end of the transaction"
    The coupon's row stays locked until the transaction ends. Two purchases with
    the same coupon wait for each other, so do not call a payment gateway between
    the `claim` and the commit.

## Creating coupons

A coupon is a row in your table. The admin panel or a route of yours creates it:

```python
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.coupons import CouponDiscountKindEnum

from src.db.models import CouponModel


async def create_campaign(session: AsyncSession) -> None:
    """Create a percentage coupon and a fixed one."""
    coupons = BaseRepository(session, model=CouponModel)
    await coupons.add(
        CouponModel(
            code="XMAS",
            discount_kind=CouponDiscountKindEnum.PERCENT.value,
            discount_value=1250,
            starts_at=datetime(2026, 12, 1, tzinfo=UTC),
            ends_at=datetime(2026, 12, 26, tzinfo=UTC),
            max_redemptions=500,
            max_redemptions_per_user=1,
        )
    )
    await coupons.add(
        CouponModel(
            code="MINUS15",
            discount_kind=CouponDiscountKindEnum.FIXED.value,
            discount_value=1500,
        )
    )
```

| Column | Effect |
| --- | --- |
| `code` | stored without surrounding spaces and upper-cased; the lookup does the same |
| `discount_value` | basis points on `PERCENT`, cents on `FIXED` |
| `currency` | only matters for `FIXED`; the default is `BRL` |
| `starts_at`, `ends_at` | the coupon is valid from the first and **before** the second |
| `max_redemptions`, `max_redemptions_per_user` | `None` is unlimited |
| `redeemed_count` | uses spent now; the service writes it |
| `is_active` | turns the coupon off without losing its history |

A percentage rounds down: 10% of 99 cents is 9. The discount never passes the
price, and the database has a `CHECK` for the percentage range and for the
discount against the price.

## What the coupon covers

Product, plan, event, first purchase: that is your domain. Pass a rule, which runs
last, on the quote and again on the claim:

```python
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.coupons import (
    BaseCouponModel,
    CouponPurchase,
    CouponRejectionEnum,
    CouponService,
    make_coupon_redemption_model,
)


class PlanCouponModel(BaseCouponModel):
    """A coupon restricted to one plan."""

    __tablename__ = "coupons"

    plan: Mapped[str | None] = mapped_column(String(32), default=None)


PlanRedemptionModel = make_coupon_redemption_model()


async def covers_plan(
    session: AsyncSession, coupon: PlanCouponModel, purchase: CouponPurchase, /
) -> str | None:
    """Refuse a coupon of another plan."""
    if coupon.plan in (None, purchase.context.get("plan")):
        return None
    return CouponRejectionEnum.OUT_OF_SCOPE


def build_coupons(session: AsyncSession) -> CouponService[PlanCouponModel]:
    """Build the service with the project's rule."""
    return CouponService(
        coupons=BaseRepository(session, model=PlanCouponModel),
        redemptions=BaseRepository(session, model=PlanRedemptionModel),
        rule=covers_plan,
    )
```

`context` is what you pass about the purchase:
`claim(..., context={"plan": "annual"})`. The rule returns `None` when the coupon
applies, or the reason. The reason may be a word of your own, and it arrives
unchanged in `rejection`.

!!! danger "Limit attempts on the quote route"
    The answer tells whether a code exists. Without a limit, somebody tries codes
    until one works. Mount the route behind the SDK's [rate limit](http.md).

## What the tests prove

The concurrency tests are in `tests/coupons/test_concurrency.py`: twelve buyers,
each on their own connection, compete for the last use. Run
`uv run pytest tests/coupons -m docker` to see them against a real PostgreSQL,
where one gets it and eleven are refused. The same file has a control that checks
first and writes later: there the last use is sold more than once.

!!! warning "SQLite does not prove the concurrency"
    SQLite lets one writer in at a time over the whole file and has no row lock.
    The test passes on it, but that says nothing about PostgreSQL's lock. If your
    service runs on PostgreSQL, test the race on PostgreSQL.

## The migration

There are two tables. `tempest db revision -m "coupons"` generates this from your
models:

```python
from typing import Any

import sqlalchemy as sa
from alembic import op

from tempest_fastapi_sdk.db import UtcDateTime


def _base_columns() -> list[sa.Column[Any]]:
    """Return the columns every BaseModel table has."""
    return [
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
    ]


def upgrade() -> None:
    """Create the coupons and their redemptions."""
    op.create_table(
        "coupons",
        *_base_columns(),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("discount_kind", sa.String(length=16), nullable=False),
        sa.Column("discount_value", sa.Integer(), nullable=False),
        sa.Column(
            "currency", sa.String(length=3), server_default="BRL", nullable=False
        ),
        sa.Column("starts_at", UtcDateTime(timezone=True), nullable=True),
        sa.Column("ends_at", UtcDateTime(timezone=True), nullable=True),
        sa.Column("max_redemptions", sa.Integer(), nullable=True),
        sa.Column("max_redemptions_per_user", sa.Integer(), nullable=True),
        sa.Column(
            "redeemed_count", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.CheckConstraint(
            "discount_value > 0 AND "
            "(discount_kind <> 'percent' OR discount_value <= 10000)",
            name="ck_coupons_discount_value_range",
        ),
        sa.CheckConstraint(
            "redeemed_count >= 0", name="ck_coupons_redeemed_count_positive"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_coupons"),
        sa.UniqueConstraint("code", name="uq_coupons_code"),
    )
    op.create_table(
        "coupon_redemptions",
        *_base_columns(),
        sa.Column("coupon_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("reference_id", sa.String(length=64), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("discount_cents", sa.Integer(), nullable=False),
        sa.Column("released_at", UtcDateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "discount_cents >= 0 AND discount_cents <= amount_cents",
            name="ck_coupon_redemptions_discount_within_amount",
        ),
        sa.ForeignKeyConstraint(["coupon_id"], ["coupons.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_coupon_redemptions"),
    )
    op.create_index(
        "uq_coupon_redemptions_live_reference_id",
        "coupon_redemptions",
        ["reference_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
        sqlite_where=sa.text("released_at IS NULL"),
    )
    op.create_index(
        "ix_coupon_redemptions_coupon_id_user_id",
        "coupon_redemptions",
        ["coupon_id", "user_id"],
    )
    op.create_index(
        "ix_coupon_redemptions_user_id", "coupon_redemptions", ["user_id"]
    )


def downgrade() -> None:
    """Drop both tables."""
    op.drop_table("coupon_redemptions")
    op.drop_table("coupons")
```

!!! tip "Integer keys"
    If your user's `id` is an integer, pass `user_id_type=int` to
    `make_coupon_redemption_model`.

## Recap

- `evaluate` for the screen, `claim` for the purchase, `release` for the
  cancellation.
- The limit is checked with the row locked, in the caller's transaction.
- `reference_id` lets `claim` and `release` be repeated.
- The scope is a function of yours; its reason reaches the client.

Full reference at
[`tempest_fastapi_sdk.coupons`](../../../reference/integrations-payments/coupons/).

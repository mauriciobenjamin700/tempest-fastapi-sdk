"""Tables, seeds and a service shared by the coupon tests."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Integer, String, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository
from tempest_fastapi_sdk.coupons import (
    BaseCouponModel,
    CouponDiscountKindEnum,
    CouponRule,
    CouponService,
    make_coupon_redemption_model,
)
from tempest_fastapi_sdk.db import BaseUserModel


class CouponUser(BaseUserModel):
    """UUID-keyed buyer."""

    __tablename__ = "coupon_users"


class CouponIntUser(BaseModel):
    """Integer-keyed buyer."""

    __tablename__ = "coupon_int_users"

    id: Mapped[int] = mapped_column(  # type: ignore[assignment]
        Integer, primary_key=True, autoincrement=True
    )


class Coupon(BaseCouponModel):
    """A coupon with one column of the project's own."""

    __tablename__ = "t_coupons"

    plan: Mapped[str | None] = mapped_column(String(16), default=None)


Redemption = make_coupon_redemption_model(
    user_table="coupon_users",
    coupon_table="t_coupons",
    tablename="t_coupon_redemptions",
    class_name="Redemption",
)
IntRedemption = make_coupon_redemption_model(
    user_table="coupon_int_users",
    coupon_table="t_coupons",
    tablename="t_coupon_int_redemptions",
    class_name="IntRedemption",
    user_id_type=int,
)


class Order(BaseModel):
    """The purchase the caller writes in its own transaction."""

    __tablename__ = "coupon_orders"

    total_cents: Mapped[int] = mapped_column(Integer)


TABLES: list[Any] = [
    model.__table__
    for model in (CouponUser, CouponIntUser, Coupon, Redemption, IntRedemption, Order)
]
"""Every table above, parents first."""


def service_for(
    session: AsyncSession,
    *,
    rule: CouponRule[Coupon] | None = None,
    redemption: Any = Redemption,
) -> CouponService[Coupon]:
    """Build a service on a session.

    Args:
        session (AsyncSession): The session.
        rule (CouponRule[Coupon] | None): The project's condition.
        redemption (Any): The redemption table.

    Returns:
        CouponService[Coupon]: The service under test.
    """
    return CouponService(
        coupons=BaseRepository(session, model=Coupon),
        redemptions=BaseRepository(session, model=redemption),
        rule=rule,
    )


async def add_coupon(db: AsyncDatabaseManager, **fields: Any) -> None:
    """Store a coupon, 10% off by default.

    Args:
        db (AsyncDatabaseManager): The test database.
        **fields (Any): Columns to replace.
    """
    values: dict[str, Any] = {
        "code": "TEN",
        "discount_kind": CouponDiscountKindEnum.PERCENT.value,
        "discount_value": 1000,
    }
    async with db.get_session_context() as session:
        session.add(Coupon(**(values | fields)))


async def add_users(db: AsyncDatabaseManager, how_many: int = 1) -> list[Any]:
    """Create UUID-keyed buyers.

    Args:
        db (AsyncDatabaseManager): The test database.
        how_many (int): How many.

    Returns:
        list[Any]: Their ids.
    """
    async with db.get_session_context() as session:
        users = [
            CouponUser(email=f"buyer{index}@example.com", hashed_password="x")
            for index in range(how_many)
        ]
        session.add_all(users)
        await session.flush()
        return [user.id for user in users]


async def spent(db: AsyncDatabaseManager, code: str = "TEN") -> int:
    """Read the uses a coupon counts as spent.

    Args:
        db (AsyncDatabaseManager): The test database.
        code (str): The coupon.

    Returns:
        int: ``redeemed_count``.
    """
    async with db.get_session_context() as session:
        count = await session.scalar(
            select(Coupon.redeemed_count).where(Coupon.code == code)
        )
        assert count is not None
        return count


async def live_redemptions(db: AsyncDatabaseManager, model: Any = Redemption) -> int:
    """Count the redemptions that were not released.

    Args:
        db (AsyncDatabaseManager): The test database.
        model (Any): The redemption table.

    Returns:
        int: How many.
    """
    async with db.get_session_context() as session:
        rows = await session.scalars(select(model).where(model.released_at.is_(None)))
        return len(list(rows))

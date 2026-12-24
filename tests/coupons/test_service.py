"""The rules of a coupon, one sale at a time."""

from __future__ import annotations

from datetime import timedelta
from enum import Enum
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import insert, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseRepository
from tempest_fastapi_sdk.coupons import (
    CouponPurchase,
    CouponRejectionEnum,
    CouponService,
    coupon_discount_cents,
)
from tempest_fastapi_sdk.db import transaction
from tempest_fastapi_sdk.exceptions import (
    CouponReferenceConflictException,
    CouponRejectedException,
)
from tempest_fastapi_sdk.utils.datetime import utcnow
from tests.coupons._app import (
    Coupon,
    CouponIntUser,
    IntRedemption,
    Order,
    Redemption,
    add_coupon,
    add_users,
    first_purchase,
    live_redemptions,
    service_for,
    spent,
)


class TestDiscount:
    @pytest.mark.parametrize(
        ("kind", "value", "amount", "expected"),
        [
            ("percent", 1000, 5000, 500),
            ("percent", 1000, 99, 9),
            ("percent", 1250, 1000, 125),
            ("percent", 10_000, 777, 777),
            ("fixed", 1500, 5000, 1500),
            ("fixed", 1500, 900, 900),
            ("fixed", 1500, 0, 0),
        ],
    )
    def test_whole_cents_never_above_the_price(
        self, kind: str, value: int, amount: int, expected: int
    ) -> None:
        """A percentage rounds down and a fixed discount stops at the price."""
        assert coupon_discount_cents(kind, value, amount) == expected

    @pytest.mark.parametrize("kind", ["PERCENT", "percentual", ""])
    def test_an_unknown_kind_is_not_a_fixed_discount(self, kind: str) -> None:
        """``PERCENT`` with 5000 took 50.00 off instead of half the price."""
        with pytest.raises(ValueError, match="CouponDiscountKindEnum"):
            coupon_discount_cents(kind, 5000, 6000)
        with pytest.raises(ValueError, match="CouponDiscountKindEnum"):
            Coupon(code="HALF", discount_kind=kind, discount_value=5000)


class TestEvaluate:
    @pytest.mark.parametrize(
        ("fields", "amount", "currency", "rejection"),
        [
            ({}, 5000, "BRL", None),
            ({"is_active": False}, 5000, "BRL", "INACTIVE"),
            ({"starts_at": utcnow() + timedelta(days=1)}, 5000, "BRL", "NOT_STARTED"),
            ({"ends_at": utcnow() - timedelta(days=1)}, 5000, "BRL", "EXPIRED"),
            ({"max_redemptions": 0}, 5000, "BRL", "EXHAUSTED"),
            ({"max_redemptions_per_user": 0}, 5000, "BRL", "USER_LIMIT_REACHED"),
            (
                {"discount_kind": "fixed", "discount_value": 100},
                5000,
                "USD",
                "CURRENCY_MISMATCH",
            ),
            ({}, 5000, "USD", None),
            ({}, 5, "BRL", "NOTHING_TO_DISCOUNT"),
            ({}, 0, "BRL", "NOTHING_TO_DISCOUNT"),
        ],
    )
    async def test_reports_the_reason_and_never_raises(
        self,
        db: AsyncDatabaseManager,
        fields: dict[str, Any],
        amount: int,
        currency: str,
        rejection: str | None,
    ) -> None:
        """Every refusal is a value, with nothing taken off."""
        (user_id,) = await add_users(db)
        await add_coupon(db, **fields)

        async with db.get_session_context() as session:
            quote = await service_for(session).evaluate(
                " ten ", user_id=user_id, amount_cents=amount, currency=currency
            )

        assert (quote.code, quote.rejection) == ("TEN", rejection)
        expected = 0 if rejection else 500
        assert (quote.discount_cents, quote.total_cents) == (
            expected,
            amount - expected,
        )
        assert await spent(db) == 0

    async def test_unknown_code(self, db: AsyncDatabaseManager) -> None:
        """A code that does not exist is a refusal like the others."""
        async with db.get_session_context() as session:
            quote = await service_for(session).evaluate(
                "nope", user_id=uuid4(), amount_cents=100
            )
        assert quote.rejection == CouponRejectionEnum.NOT_FOUND

    async def test_the_projects_rule_has_the_last_word(
        self, db: AsyncDatabaseManager
    ) -> None:
        """It sees the project's own column and what is being bought."""

        async def only_its_plan(
            session: AsyncSession, coupon: Coupon, purchase: CouponPurchase, /
        ) -> str | None:
            if coupon.plan in (None, purchase.context.get("plan")):
                return None
            return CouponRejectionEnum.OUT_OF_SCOPE

        (user_id,) = await add_users(db)
        await add_coupon(db, plan="annual")
        async with db.get_session_context() as session:
            coupons = service_for(session, rule=only_its_plan)
            monthly = await coupons.evaluate(
                "TEN", user_id=user_id, amount_cents=5000, context={"plan": "monthly"}
            )
            with pytest.raises(CouponRejectedException) as raised:
                await coupons.claim(
                    "TEN",
                    user_id=user_id,
                    reference_id="order-1",
                    amount_cents=5000,
                    context={"plan": "monthly"},
                )
            annual = await coupons.evaluate(
                "TEN", user_id=user_id, amount_cents=5000, context={"plan": "annual"}
            )
        assert monthly.rejection == raised.value.details["rejection"] == "OUT_OF_SCOPE"
        assert annual.rejection is None

    async def test_a_reason_of_the_projects_own_enum_is_its_value(
        self, db: AsyncDatabaseManager
    ) -> None:
        """``str()`` of a ``(str, Enum)`` member is ``Class.MEMBER``."""

        class _Refusal(str, Enum):  # noqa: UP042
            """How a service of ours declares its reasons."""

            BLOCKED = "BUYER_BLOCKED"

        async def refuse(
            session: AsyncSession, coupon: Coupon, purchase: CouponPurchase, /
        ) -> str | None:
            return _Refusal.BLOCKED

        (user_id,) = await add_users(db)
        await add_coupon(db)
        async with db.get_session_context() as session:
            quote = await service_for(session, rule=refuse).evaluate(
                "TEN", user_id=user_id, amount_cents=5000
            )
        assert quote.rejection == "BUYER_BLOCKED"

    async def test_a_first_purchase_rule_ignores_the_order_being_paid(
        self, db: AsyncDatabaseManager
    ) -> None:
        """The order is written before the claim, so the rule must see its id."""
        (user_id,) = await add_users(db)
        await add_coupon(db)
        async with db.get_session_context() as session:
            coupons = service_for(session, rule=first_purchase)
            quote = await coupons.evaluate("TEN", user_id=user_id, amount_cents=5000)
            assert quote.rejection is None
            async with transaction(session):
                order = Order(total_cents=5000, user_id=user_id)
                session.add(order)
                await session.flush()
                claimed = await coupons.claim(
                    "TEN", user_id=user_id, reference_id=order.id, amount_cents=5000
                )
            assert claimed.discount_cents == 500
            again = await coupons.evaluate("TEN", user_id=user_id, amount_cents=5000)
        assert again.rejection == "NOT_FIRST_PURCHASE"

    @pytest.mark.parametrize(
        ("amount", "currency", "message"),
        [
            (-1, "BRL", "amount_cents"),
            (100, "REAL", "currency"),
            (100, "R$", "currency"),
        ],
    )
    async def test_a_nonsense_price_is_a_bug(
        self, db: AsyncDatabaseManager, amount: int, currency: str, message: str
    ) -> None:
        """Not a business rule, so it does raise."""
        async with db.get_session_context() as session:
            with pytest.raises(ValueError, match=message):
                await service_for(session).evaluate(
                    "TEN", user_id=uuid4(), amount_cents=amount, currency=currency
                )


class TestClaim:
    async def test_repeating_it_spends_once(self, db: AsyncDatabaseManager) -> None:
        """The retry gets the first redemption, even with no use left."""
        (user_id,) = await add_users(db)
        await add_coupon(db, max_redemptions=1, max_redemptions_per_user=1)
        order = uuid4()

        claims = []
        for _ in range(3):
            async with db.get_session_context() as session:
                claims.append(
                    await service_for(session).claim(
                        "ten", user_id=user_id, reference_id=order, amount_cents=5000
                    )
                )

        assert claims[0] == claims[1] == claims[2]
        assert (claims[0].discount_cents, claims[0].total_cents) == (500, 4500)
        assert (await spent(db), await live_redemptions(db)) == (1, 1)

    async def test_the_same_purchase_with_something_else(
        self, db: AsyncDatabaseManager
    ) -> None:
        """Another coupon or another price needs a release first."""
        (user_id,) = await add_users(db)
        await add_coupon(db)
        await add_coupon(db, code="OTHER")
        async with db.get_session_context() as session:
            coupons = service_for(session)
            await coupons.claim(
                "TEN", user_id=user_id, reference_id="o1", amount_cents=5000
            )
            for code, amount in (("OTHER", 5000), ("TEN", 100), ("NOPE", 5000)):
                with pytest.raises(CouponReferenceConflictException):
                    await coupons.claim(
                        code, user_id=user_id, reference_id="o1", amount_cents=amount
                    )
            assert await coupons.release("o1") is True
            again = await coupons.claim(
                "OTHER", user_id=user_id, reference_id="o1", amount_cents=100
            )
        assert again.discount_cents == 10
        assert (await spent(db), await spent(db, "OTHER")) == (0, 1)

    async def test_the_same_purchase_in_another_currency(
        self, db: AsyncDatabaseManager
    ) -> None:
        """15.00 off in BRL must not become 15.00 off in USD."""
        (user_id,) = await add_users(db)
        await add_coupon(db, discount_kind="fixed", discount_value=1500)
        async with db.get_session_context() as session:
            coupons = service_for(session)
            first = await coupons.claim(
                "TEN", user_id=user_id, reference_id="o1", amount_cents=5000
            )
            again = await coupons.claim(
                "TEN",
                user_id=user_id,
                reference_id="o1",
                amount_cents=5000,
                currency="brl",
            )
            with pytest.raises(CouponReferenceConflictException):
                await coupons.claim(
                    "TEN",
                    user_id=user_id,
                    reference_id="o1",
                    amount_cents=5000,
                    currency="USD",
                )
        assert first == again
        assert first.currency == "BRL"

    async def test_an_amount_above_32_bits(self, db: AsyncDatabaseManager) -> None:
        """PostgreSQL refused what SQLite took; the wallet's cents are 64 bits."""
        (user_id,) = await add_users(db)
        await add_coupon(db)
        async with db.get_session_context() as session:
            claimed = await service_for(session).claim(
                "TEN", user_id=user_id, reference_id="o1", amount_cents=3_000_000_000
            )
        assert claimed.discount_cents == 300_000_000

    async def test_a_reference_too_long_is_refused_on_both_databases(
        self, db: AsyncDatabaseManager
    ) -> None:
        """SQLite stored 65 characters and PostgreSQL answered an error."""
        (user_id,) = await add_users(db)
        await add_coupon(db)
        async with db.get_session_context() as session:
            coupons = service_for(session)
            await coupons.claim(
                "TEN", user_id=user_id, reference_id="x" * 64, amount_cents=5000
            )
            with pytest.raises(ValueError, match="reference_id"):
                await coupons.claim(
                    "TEN", user_id=user_id, reference_id="x" * 65, amount_cents=5000
                )
        assert await spent(db) == 1

    async def test_a_sale_is_not_an_edit_of_the_coupon(
        self, db: AsyncDatabaseManager
    ) -> None:
        """``updated_at`` is the version the admin checks before saving."""
        (user_id,) = await add_users(db)
        await add_coupon(db)

        async def version() -> Any:
            async with db.get_session_context() as session:
                return await session.scalar(select(Coupon.updated_at))

        before = await version()
        async with db.get_session_context() as session:
            await service_for(session).claim(
                "TEN", user_id=user_id, reference_id="o1", amount_cents=5000
            )
        assert await version() == before
        async with db.get_session_context() as session:
            assert await service_for(session).release("o1") is True
        assert await version() == before

    async def test_rolls_back_with_the_caller(self, db: AsyncDatabaseManager) -> None:
        """An order that fails after the claim spends nothing."""
        (user_id,) = await add_users(db)
        await add_coupon(db)

        async with db.get_session_context() as session:
            with pytest.raises(RuntimeError, match="payment"):
                async with transaction(session):
                    await service_for(session).claim(
                        "TEN", user_id=user_id, reference_id="o1", amount_cents=5000
                    )
                    raise RuntimeError("payment refused")

        assert (await spent(db), await live_redemptions(db)) == (0, 0)

    async def test_a_refusal_does_not_poison_the_order(
        self, db: AsyncDatabaseManager
    ) -> None:
        """The caller catches it and sells at full price, in the same block."""
        (user_id,) = await add_users(db)
        await add_coupon(db, max_redemptions=0)

        async with (
            db.get_session_context() as session,
            transaction(session),
        ):
            session.add(Order(total_cents=5000))
            with pytest.raises(CouponRejectedException) as raised:
                await service_for(session).claim(
                    "TEN", user_id=user_id, reference_id="o1", amount_cents=5000
                )

        assert raised.value.status_code == 409
        assert raised.value.details == {"code": "TEN", "rejection": "EXHAUSTED"}
        async with db.get_session_context() as session:
            assert len(list(await session.scalars(select(Order)))) == 1
        assert await spent(db) == 0

    async def test_integer_keyed_buyers(self, db: AsyncDatabaseManager) -> None:
        """The per-user limit counts an integer key too."""
        await add_coupon(db, max_redemptions_per_user=1)
        async with db.get_session_context() as session:
            user = CouponIntUser()
            session.add(user)
            await session.flush()
            user_id = user.id
        async with db.get_session_context() as session:
            coupons = service_for(session, redemption=IntRedemption)
            claimed = await coupons.claim(
                "TEN", user_id=user_id, reference_id="o1", amount_cents=5000
            )
            quote = await coupons.evaluate("TEN", user_id=user_id, amount_cents=5000)
        assert claimed.user_id == user_id
        assert quote.rejection == "USER_LIMIT_REACHED"


class TestRelease:
    async def test_gives_back_once(self, db: AsyncDatabaseManager) -> None:
        """The second call finds nothing, and the history stays."""
        (user_id,) = await add_users(db)
        await add_coupon(db, max_redemptions=1)
        async with db.get_session_context() as session:
            coupons = service_for(session)
            await coupons.claim(
                "TEN", user_id=user_id, reference_id="o1", amount_cents=5000
            )
            assert [await coupons.release("o1") for _ in range(3)] == [
                True,
                False,
                False,
            ]
            assert await coupons.release("never-claimed") is False

        assert (await spent(db), await live_redemptions(db)) == (0, 0)
        async with db.get_session_context() as session:
            (row,) = await session.scalars(select(Redemption))
            assert row.released_at is not None


class TestTables:
    @pytest.mark.parametrize(
        "fields",
        [
            {"discount_value": 10_001},
            {"discount_value": 0},
            {"redeemed_count": -1},
        ],
    )
    async def test_the_database_refuses_a_nonsense_coupon(
        self, db: AsyncDatabaseManager, fields: dict[str, Any]
    ) -> None:
        """120% off is refused even for a row written outside the service."""
        with pytest.raises(IntegrityError):
            await add_coupon(db, **fields)

    async def test_and_a_kind_nobody_defined(self, db: AsyncDatabaseManager) -> None:
        """A row written in SQL cannot turn 50% into 50.00 either."""
        await add_coupon(db)
        with pytest.raises(DBAPIError):
            async with db.get_session_context() as session:
                await session.execute(
                    text("UPDATE t_coupons SET discount_kind = 'PERCENT'")
                )

    async def test_and_a_discount_above_the_price(
        self, db: AsyncDatabaseManager
    ) -> None:
        """The last line of defence against a negative total."""
        (user_id,) = await add_users(db)
        await add_coupon(db)
        async with db.get_session_context() as session:
            coupon_id = await session.scalar(select(Coupon.id))
        with pytest.raises(IntegrityError):
            async with db.get_session_context() as session:
                await session.execute(
                    insert(Redemption).values(
                        coupon_id=coupon_id,
                        user_id=user_id,
                        reference_id="o1",
                        amount_cents=100,
                        discount_cents=101,
                        currency="BRL",
                    )
                )

    async def test_currency_defaults_to_brl(self, db: AsyncDatabaseManager) -> None:
        """And a lower-case one is stored as ISO 4217 writes it."""
        await add_coupon(db)
        await add_coupon(db, code="USD5", currency="usd")
        async with db.get_session_context() as session:
            rows = await session.execute(select(Coupon.code, Coupon.currency))
            assert dict(rows.tuples().all()) == {"TEN": "BRL", "USD5": "USD"}


async def test_the_repositories_share_a_session(db: AsyncDatabaseManager) -> None:
    """Two sessions would commit the count and the redemption apart."""
    async with db.get_session_context() as one, db.get_session_context() as two:
        with pytest.raises(ValueError, match="one session"):
            CouponService(
                coupons=BaseRepository(one, model=Coupon),
                redemptions=BaseRepository(two, model=Redemption),
            )

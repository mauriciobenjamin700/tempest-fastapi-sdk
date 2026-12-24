"""Buyers competing for the same coupon, each on its own connection.

The proof is the PostgreSQL run (``uv run pytest tests/coupons -m docker``),
where statements of different sessions really interleave. SQLite runs the
same scenarios and shows less: it lets one writer in at a time over the
whole file and has no row lock, so it says nothing about which row
PostgreSQL would lock, or about two different coupons not waiting for each
other.

``test_the_naive_check_oversells`` is what keeps the rest honest. The same
harness, with the limit read first and written later, sells the last use
more than once. Without that contention the other tests would prove
nothing.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import select, update

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.coupons import CouponRedemptionSchema
from tempest_fastapi_sdk.db import transaction
from tempest_fastapi_sdk.exceptions import CouponRejectedException
from tests.coupons._app import (
    Coupon,
    add_coupon,
    add_users,
    live_redemptions,
    service_for,
    spent,
)

BUYERS: int = 12


async def _claim(
    db: AsyncDatabaseManager, start: asyncio.Event, user_id: Any, reference: str
) -> CouponRedemptionSchema | str:
    """Claim on a session of its own, holding the lock for a moment.

    Args:
        db (AsyncDatabaseManager): The database.
        start (asyncio.Event): Releases every buyer together.
        user_id (Any): The buyer.
        reference (str): The purchase.

    Returns:
        CouponRedemptionSchema | str: The redemption, or the rejection.
    """
    async with db.get_session_context() as session:
        await start.wait()
        try:
            async with transaction(session):
                claimed = await service_for(session).claim(
                    "TEN", user_id=user_id, reference_id=reference, amount_cents=5000
                )
                await asyncio.sleep(0.01)
                return claimed
        except CouponRejectedException as refused:
            return str(refused.details["rejection"])


async def _race(*claims: Any, start: asyncio.Event) -> list[Any]:
    """Start every claim at once and collect the answers.

    Args:
        *claims (Any): Coroutines waiting on ``start``.
        start (asyncio.Event): The starting signal.

    Returns:
        list[Any]: The answers, in order.
    """
    running = asyncio.gather(*claims)
    await asyncio.sleep(0.05)
    start.set()
    return await running


async def test_the_last_use_goes_to_one_buyer(db: AsyncDatabaseManager) -> None:
    """Twelve buyers, one use: one sale and eleven refusals."""
    users = await add_users(db, BUYERS)
    await add_coupon(db, max_redemptions=1)
    start = asyncio.Event()

    answers = await _race(
        *(_claim(db, start, user, f"o{i}") for i, user in enumerate(users)),
        start=start,
    )

    sold = [item for item in answers if isinstance(item, CouponRedemptionSchema)]
    assert len(sold) == 1
    assert answers.count("EXHAUSTED") == BUYERS - 1
    assert (await spent(db), await live_redemptions(db)) == (1, 1)


async def test_the_per_user_limit_holds(db: AsyncDatabaseManager) -> None:
    """One person with twelve open tabs uses the coupon twice, not more."""
    (user_id,) = await add_users(db)
    await add_coupon(db, max_redemptions_per_user=2)
    start = asyncio.Event()

    answers = await _race(
        *(_claim(db, start, user_id, f"o{i}") for i in range(BUYERS)), start=start
    )

    assert answers.count("USER_LIMIT_REACHED") == BUYERS - 2
    assert (await spent(db), await live_redemptions(db)) == (2, 2)


async def test_a_double_click_spends_once(db: AsyncDatabaseManager) -> None:
    """The same purchase claimed at the same time gets one redemption."""
    (user_id,) = await add_users(db)
    await add_coupon(db)
    start = asyncio.Event()

    answers = await _race(
        *(_claim(db, start, user_id, "same-order") for _ in range(BUYERS)),
        start=start,
    )

    assert len({item.id for item in answers}) == 1
    assert (await spent(db), await live_redemptions(db)) == (1, 1)


async def test_a_double_release_gives_back_once(db: AsyncDatabaseManager) -> None:
    """The expiry job and the cancel button at the same time."""
    users = await add_users(db, 2)
    await add_coupon(db)
    async with db.get_session_context() as session:
        for index, user_id in enumerate(users):
            await service_for(session).claim(
                "TEN", user_id=user_id, reference_id=f"o{index}", amount_cents=5000
            )
    start = asyncio.Event()

    async def release() -> bool:
        async with db.get_session_context() as session:
            await start.wait()
            return await service_for(session).release("o0")

    answers = await _race(*(release() for _ in range(BUYERS)), start=start)

    assert answers.count(True) == 1
    assert (await spent(db), await live_redemptions(db)) == (1, 1)


@pytest.mark.parametrize("db", ["postgres"], indirect=True)
@pytest.mark.docker
async def test_the_naive_check_oversells(db: AsyncDatabaseManager) -> None:
    """Reading the limit first and writing later loses the race."""
    await add_coupon(db, max_redemptions=1)
    start = asyncio.Event()

    async def naive() -> bool:
        async with db.get_session_context() as session:
            await start.wait()
            used = await session.scalar(select(Coupon.redeemed_count))
            if used is None or used >= 1:
                return False
            await session.execute(
                update(Coupon).values(redeemed_count=Coupon.redeemed_count + 1)
            )
            return True

    answers = await _race(*(naive() for _ in range(BUYERS)), start=start)

    assert answers.count(True) > 1

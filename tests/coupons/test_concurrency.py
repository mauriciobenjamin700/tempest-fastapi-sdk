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
    Order,
    add_coupon,
    add_users,
    first_purchase,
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


async def test_cancelling_while_the_price_changes(db: AsyncDatabaseManager) -> None:
    """The cancel waits for the new redemption and gives that one back.

    The re-price replaces the live row, so the cancel wakes up on a row that
    is no longer live. It answered ``False`` and the use was never returned.
    """
    (user_id,) = await add_users(db)
    await add_coupon(db)
    async with db.get_session_context() as session:
        await service_for(session).claim(
            "TEN", user_id=user_id, reference_id="o1", amount_cents=5000
        )
    replaced = asyncio.Event()

    async def reprice() -> bool:
        async with db.get_session_context() as session, transaction(session):
            coupons = service_for(session)
            released = await coupons.release("o1")
            await coupons.claim(
                "TEN", user_id=user_id, reference_id="o1", amount_cents=4000
            )
            replaced.set()
            await asyncio.sleep(0.2)
            return released

    async def cancel() -> bool:
        await replaced.wait()
        async with db.get_session_context() as session:
            return await service_for(session).release("o1")

    released, cancelled = await asyncio.gather(reprice(), cancel())

    assert (released, cancelled) == (True, True)
    assert (await spent(db), await live_redemptions(db)) == (0, 0)


@pytest.mark.parametrize("db", ["postgres"], indirect=True)
@pytest.mark.docker
async def test_a_retry_racing_the_release(
    db: AsyncDatabaseManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The retry answers with the redemption it read under the lock.

    The release is let in at the only moment it can hurt: after the retry
    has read the redemption, blocked on the coupon until the retry's
    savepoint is undone. A second read then found nothing, and a private
    exception reached the caller.
    """
    (user_id,) = await add_users(db)
    await add_coupon(db)
    async with db.get_session_context() as session:
        first = await service_for(session).claim(
            "TEN", user_id=user_id, reference_id="o1", amount_cents=5000
        )

    async def release() -> bool:
        async with db.get_session_context() as other:
            return await service_for(other).release("o1")

    async with db.get_session_context() as session:
        coupons = service_for(session)
        read = coupons._held
        releasing: list[asyncio.Task[bool]] = []

        async def read_with_a_release_waiting(
            reference: str,
        ) -> CouponRedemptionSchema | None:
            if releasing:
                await releasing[0]
                return await read(reference)
            found = await read(reference)
            releasing.append(asyncio.create_task(release()))
            await asyncio.sleep(0.1)
            assert not releasing[0].done()
            return found

        monkeypatch.setattr(coupons, "_held", read_with_a_release_waiting)
        again = await coupons.claim(
            "TEN", user_id=user_id, reference_id="o1", amount_cents=5000
        )

    assert again == first
    assert await releasing[0] is True
    assert (await spent(db), await live_redemptions(db)) == (0, 0)


@pytest.mark.parametrize("db", ["postgres"], indirect=True)
@pytest.mark.docker
async def test_a_first_purchase_rule_across_two_coupons(
    db: AsyncDatabaseManager,
) -> None:
    """Two tabs, two coupons: the coupon's lock does not make them wait.

    The rule locks the buyer itself. Without that both read no other order
    and both get the discount.
    """
    (user_id,) = await add_users(db)
    await add_coupon(db)
    await add_coupon(db, code="OTHER")
    start = asyncio.Event()

    async def buy(code: str) -> str | None:
        async with db.get_session_context() as session:
            await start.wait()
            try:
                async with transaction(session):
                    order = Order(total_cents=5000, user_id=user_id)
                    session.add(order)
                    await session.flush()
                    await service_for(session, rule=first_purchase).claim(
                        code, user_id=user_id, reference_id=order.id, amount_cents=5000
                    )
                    await asyncio.sleep(0.05)
                    return None
            except CouponRejectedException as refused:
                return str(refused.details["rejection"])

    answers = await _race(buy("TEN"), buy("OTHER"), start=start)

    assert sorted(map(str, answers)) == ["NOT_FIRST_PURCHASE", "None"]


@pytest.mark.parametrize("db", ["postgres"], indirect=True)
@pytest.mark.docker
async def test_the_naive_check_oversells(db: AsyncDatabaseManager) -> None:
    """Reading the limit first and writing later loses the race.

    The barrier holds both buyers between the read and the write, so the
    race happens on every run.
    """
    await add_coupon(db, max_redemptions=1)
    start = asyncio.Event()
    both_read = asyncio.Barrier(2)

    async def naive() -> bool:
        async with db.get_session_context() as session:
            await start.wait()
            used = await session.scalar(select(Coupon.redeemed_count))
            await both_read.wait()
            if used is None or used >= 1:
                return False
            await session.execute(
                update(Coupon).values(redeemed_count=Coupon.redeemed_count + 1)
            )
            return True

    answers = await _race(naive(), naive(), start=start)

    assert answers == [True, True]

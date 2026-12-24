"""Creating and editing a coupon through the panel the recipe recommends."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.admin import (
    AdminModel,
    AdminSite,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.testing import admin_csrf_token, admin_login
from tests.coupons._app import (
    Coupon,
    CouponUser,
    add_coupon,
    add_users,
    live_redemptions,
    service_for,
    spent,
)

PAGES: str = "/admin/m/t_coupons"


@asynccontextmanager
async def _panel(db: AsyncDatabaseManager) -> AsyncIterator[AsyncClient]:
    """Mount the panel with no option at all and sign in.

    Args:
        db (AsyncDatabaseManager): The database.

    Yields:
        AsyncClient: The signed-in client.
    """
    async with db.get_session_context() as session:
        operator = CouponUser(email="op@example.com", hashed_password="", is_admin=True)
        operator.set_password("hunter2")
        session.add(operator)
    site = AdminSite(title="Coupons")
    site.register(AdminModel(Coupon))
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(CouponUser),
            secret_key="c" * 48,
            cookie_secure=False,
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        await admin_login(client, "op@example.com", "hunter2")
        yield client


async def _coupon(db: AsyncDatabaseManager) -> Any:
    """Read the only coupon, if there is one.

    Args:
        db (AsyncDatabaseManager): The database.

    Returns:
        Any: The row, or ``None``.
    """
    async with db.get_session_context() as session:
        return await session.scalar(select(Coupon))


@pytest.mark.parametrize("kind", ["PERCENT", "percentual", ""])
async def test_the_kind_is_picked_from_a_list(
    db: AsyncDatabaseManager, kind: str
) -> None:
    """A typed ``PERCENT`` made 50% off take 50.00 off.

    The list opens on no kind: with the first one already chosen, whoever
    forgets the field makes the same mistake.
    """
    (user_id,) = await add_users(db)
    async with _panel(db) as client:
        page = await client.get(f"{PAGES}/new")
        select_box = re.search(
            r'<select[^>]*name="discount_kind".*?</select>', page.text, re.DOTALL
        )
        assert select_box is not None
        options = re.findall(r'<option value="(\w*)"', select_box.group(0))
        assert options == ["", "fixed", "percent"]
        assert "required" in select_box.group(0)
        form = {
            "csrf_token": admin_csrf_token(page.text),
            "code": "half",
            "discount_value": "5000",
            "is_active": "on",
        }
        refused = await client.post(f"{PAGES}/new", data=form | {"discount_kind": kind})
        assert refused.status_code == 400
        assert await _coupon(db) is None
        saved = await client.post(
            f"{PAGES}/new", data=form | {"discount_kind": "percent"}
        )
        assert saved.status_code == 303

    async with db.get_session_context() as session:
        claimed = await service_for(session).claim(
            "HALF", user_id=user_id, reference_id="o1", amount_cents=6000
        )
    assert claimed.discount_cents == 3000


async def test_editing_a_coupon_that_is_selling(db: AsyncDatabaseManager) -> None:
    """A sale between opening the form and saving it changes neither.

    The sale moved the row's version, so turning the coupon off was refused,
    and saving again wrote the counter the form had been opened with: one
    use counted with two sold, and a cancellation that broke the ``CHECK``.
    """
    (user_id,) = await add_users(db)
    await add_coupon(db)

    async def sell(reference: str) -> None:
        async with db.get_session_context() as session:
            await service_for(session).claim(
                "TEN", user_id=user_id, reference_id=reference, amount_cents=5000
            )

    await sell("o1")
    async with _panel(db) as client:
        address = f"{PAGES}/{(await _coupon(db)).id}/edit"
        page = await client.get(address)
        assert 'name="redeemed_count"' not in page.text
        version = re.search(r'name="_row_version" value="([^"]+)"', page.text)
        assert version is not None
        await sell("o2")
        saved = await client.post(
            address,
            data={
                "csrf_token": admin_csrf_token(page.text),
                "_row_version": version.group(1),
                "code": "TEN",
                "discount_kind": "percent",
                "discount_value": "1000",
                "currency": "BRL",
                "redeemed_count": "1",
            },
        )
        assert saved.status_code == 303

    assert (await _coupon(db)).is_active is False
    assert (await spent(db), await live_redemptions(db)) == (2, 2)
    for reference in ("o1", "o2"):
        async with db.get_session_context() as session:
            assert await service_for(session).release(reference) is True
    assert await spent(db) == 0

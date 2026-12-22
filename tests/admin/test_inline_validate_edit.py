"""The inline formset runs the child admin's ``validate_edit``.

``edit_submit`` and bulk edit both refuse a save that ``validate_edit``
rejects, but the parent's editable inline wrote the same change to the
child row without asking. A frozen child row is now refused through the
formset too, and nothing is written.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Mapping
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import ForeignKey, Integer, String, Uuid, select
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.admin import (
    AdminModel,
    AdminSite,
    Inline,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.testing import admin_login

SECRET: str = "y" * 48
FROZEN: str = "final lines cannot change"


class FrozenInlineUser(BaseUserModel):
    __tablename__ = "admin_frozen_inline_users"


class FrozenOrder(BaseModel):
    __tablename__ = "admin_frozen_inline_order"
    ref: Mapped[str] = mapped_column(String(32), nullable=False)


class FrozenLine(BaseModel):
    __tablename__ = "admin_frozen_inline_line"
    sku: Mapped[str] = mapped_column(String(32), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    qty: Mapped[int] = mapped_column(Integer(), nullable=False)
    order_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("admin_frozen_inline_order.id"), nullable=False
    )


def _freeze_final(row: Any, form: Mapping[str, Any]) -> Mapping[str, str]:
    """Refuse any edit of a final line.

    Args:
        row (Any): The stored line.
        form (Mapping[str, Any]): The posted values.

    Returns:
        Mapping[str, str]: ``{"qty": FROZEN}`` when the line is final.
    """
    return {"qty": FROZEN} if row.state == "final" else {}


@pytest.fixture
async def world() -> AsyncIterator[tuple[FastAPI, AsyncDatabaseManager, str, str, str]]:
    """Mount an order with one final and one open line, inline-editable.

    Yields:
        tuple[FastAPI, AsyncDatabaseManager, str, str, str]: The app, the
        database, the order id, the final line id and the open line id.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        user = FrozenInlineUser(
            email="root@example.com", hashed_password="", is_admin=True
        )
        user.set_password("hunter2")
        order = FrozenOrder(ref="O-1")
        session.add_all([user, order])
        await session.commit()
        await session.refresh(order)
        final = FrozenLine(sku="L1", state="final", qty=5, order_id=order.id)
        open_line = FrozenLine(sku="L2", state="open", qty=1, order_id=order.id)
        session.add_all([final, open_line])
        await session.commit()
        ids = (str(order.id), str(final.id), str(open_line.id))

    site = AdminSite(title="Frozen Inline Admin")
    site.register(
        AdminModel(
            model=FrozenOrder,
            inlines=[Inline(FrozenLine, FrozenLine.order_id, editable=True)],
        )
    )
    site.register(AdminModel(model=FrozenLine, validate_edit=_freeze_final))
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(FrozenInlineUser),
            secret_key=SECRET,
            cookie_secure=False,
        )
    )
    yield app, db, *ids
    await db.drop_tables()
    await db.disconnect()


async def _qty(db: AsyncDatabaseManager, line_id: str) -> int:
    async with db.get_session_context() as session:
        result = await session.execute(
            select(FrozenLine.qty).where(FrozenLine.id == UUID(line_id))
        )
        return int(result.scalar_one())


async def _post(app: FastAPI, order_id: str, fields: dict[str, str]) -> tuple[int, str]:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        await admin_login(client, "root@example.com", "hunter2")
        detail = await client.get(f"/admin/m/{FrozenOrder.__tablename__}/{order_id}")
        match = re.search(r'name="csrf_token" value="([^"]+)"', detail.text)
        assert match is not None
        response = await client.post(
            f"/admin/m/{FrozenOrder.__tablename__}/{order_id}/inlines/"
            f"{FrozenLine.__tablename__}",
            data={"csrf_token": match.group(1), **fields},
        )
    return response.status_code, response.text


@pytest.mark.asyncio
async def test_a_refused_row_is_not_written(
    world: tuple[FastAPI, AsyncDatabaseManager, str, str, str],
) -> None:
    app, db, order_id, final_id, _open_id = world
    status_code, body = await _post(
        app,
        order_id,
        {
            f"row.{final_id}.sku": "L1",
            f"row.{final_id}.state": "final",
            f"row.{final_id}.qty": "900",
        },
    )
    assert status_code == 400
    assert FROZEN in body
    assert await _qty(db, final_id) == 5


@pytest.mark.asyncio
async def test_an_accepted_row_is_still_written(
    world: tuple[FastAPI, AsyncDatabaseManager, str, str, str],
) -> None:
    app, db, order_id, _final_id, open_id = world
    status_code, _body = await _post(
        app,
        order_id,
        {
            f"row.{open_id}.sku": "L2",
            f"row.{open_id}.state": "open",
            f"row.{open_id}.qty": "7",
        },
    )
    assert status_code == 303
    assert await _qty(db, open_id) == 7

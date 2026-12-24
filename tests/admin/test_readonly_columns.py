"""``__readonly_columns__`` keeps a counter out of every form of the panel.

A form holds the value from when the page opened. Saving a counter through
one writes that value back and undoes what the application counted since.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import ClassVar

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Integer, String, select, update
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.admin import (
    AdminModel,
    AdminSite,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.testing import admin_csrf_token, admin_login


class ReadonlyOperator(BaseUserModel):
    """Who signs in."""

    __tablename__ = "admin_readonly_operators"


class CountedModel(BaseModel):
    """A base that declares its own counter."""

    __abstract__ = True
    __readonly_columns__: ClassVar[frozenset[str]] = frozenset({"uses"})

    uses: Mapped[int] = mapped_column(Integer, default=0)


class ReadonlyItem(CountedModel):
    """A subclass that adds another one."""

    __tablename__ = "admin_readonly_items"
    __readonly_columns__: ClassVar[frozenset[str]] = frozenset({"views"})

    name: Mapped[str] = mapped_column(String(32))
    views: Mapped[int] = mapped_column(Integer, default=0)


PAGES: str = "/admin/m/admin_readonly_items"


@pytest.fixture
async def world() -> AsyncIterator[tuple[AsyncClient, AsyncDatabaseManager]]:
    """Mount the panel over the item, with no option set, and sign in.

    Yields:
        tuple[AsyncClient, AsyncDatabaseManager]: The client and database.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        operator = ReadonlyOperator(
            email="op@example.com", hashed_password="", is_admin=True
        )
        operator.set_password("hunter2")
        session.add(operator)
    site = AdminSite(title="Readonly")
    site.register(AdminModel(ReadonlyItem))
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(ReadonlyOperator),
            secret_key="c" * 48,
            cookie_secure=False,
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        await admin_login(client, "op@example.com", "hunter2")
        yield client, db
    await db.drop_tables()
    await db.disconnect()


def test_a_subclass_adds_to_its_base() -> None:
    """Declaring its own does not drop the inherited one."""
    assert ReadonlyItem.get_readonly_columns() == {"uses", "views"}
    assert BaseModel.get_readonly_columns() == frozenset()


def test_every_form_leaves_them_out() -> None:
    """Create, edit, import and restore read these lists."""
    admin = AdminModel(ReadonlyItem, readonly_fields=["is_active"])
    row = ReadonlyItem(name="a")

    assert admin.editable_field_names() == ["name"]
    assert admin.editable_field_names(creating=True) == ["name"]
    assert admin.editable_field_names(instance=row) == ["name"]
    assert admin.readonly_field_names_for(row) == {"is_active", "uses", "views"}
    with pytest.raises(ValueError, match="uses"):
        AdminModel(ReadonlyItem, bulk_edit_fields=["uses"])
    assert AdminModel(ReadonlyItem, exclude_fields=["uses"]).exclude_fields == ["uses"]


async def test_a_posted_value_is_ignored(
    world: tuple[AsyncClient, AsyncDatabaseManager],
) -> None:
    """Not on create, not on edit; the detail page still shows it."""
    client, db = world
    page = await client.get(f"{PAGES}/new")
    assert 'name="uses"' not in page.text
    created = await client.post(
        f"{PAGES}/new",
        data={"csrf_token": admin_csrf_token(page.text), "name": "a", "uses": "9"},
    )
    assert created.status_code == 303
    async with db.get_session_context() as session:
        item = await session.scalar(select(ReadonlyItem))
        assert item is not None
        assert item.uses == 0
        await session.execute(update(ReadonlyItem).values(uses=4321))

    page = await client.get(f"{PAGES}/{item.id}/edit")
    assert 'name="uses"' not in page.text
    saved = await client.post(
        f"{PAGES}/{item.id}/edit",
        data={"csrf_token": admin_csrf_token(page.text), "name": "b", "uses": "1"},
    )
    assert saved.status_code == 303
    async with db.get_session_context() as session:
        stored = await session.scalar(select(ReadonlyItem))
        assert stored is not None
        assert (stored.name, stored.uses) == ("b", 4321)
    assert "4321" in (await client.get(f"{PAGES}/{item.id}")).text

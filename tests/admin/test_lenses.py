"""End-to-end tests for admin lenses (saved list-view presets)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.admin import (
    AdminModel,
    AdminSite,
    Lens,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.testing import admin_login


class LensUser(BaseUserModel):
    __tablename__ = "admin_lens_users"


class Ticket(BaseModel):
    __tablename__ = "admin_lens_ticket"
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)


SECRET = "x" * 48
_SLUG = Ticket.__tablename__


@pytest.fixture
async def app_lens() -> AsyncIterator[FastAPI]:
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        user = LensUser(email="root@x.com", hashed_password="", is_admin=True)
        user.set_password("pw")
        session.add(user)
        session.add_all(
            [
                Ticket(name="alpha", status="open"),
                Ticket(name="bravo", status="open"),
                Ticket(name="charlie", status="closed"),
            ]
        )
        await session.commit()

    site = AdminSite(title="Lens Admin")
    site.register(
        AdminModel(
            model=Ticket,
            lenses=[
                Lens("Open", filters={"status": "open"}),
                Lens("Closed", filters={"status": "closed"}, order_by="-created_at"),
            ],
        )
    )
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(LensUser),
            secret_key=SECRET,
            cookie_secure=False,
        )
    )
    yield app
    await db.drop_tables()
    await db.disconnect()


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _login(client: AsyncClient) -> None:
    await admin_login(client, "root@x.com", "pw")


@pytest.mark.asyncio
async def test_no_lens_shows_all(app_lens: FastAPI) -> None:
    async with _client(app_lens) as client:
        await _login(client)
        resp = await client.get(f"/admin/m/{_SLUG}/")
    assert resp.status_code == 200
    body = resp.text
    assert "alpha" in body and "bravo" in body and "charlie" in body
    # Tabs rendered.
    assert "tempest-admin-lenses" in body
    assert ">Open<" in body
    assert ">Closed<" in body


@pytest.mark.asyncio
async def test_lens_filters_rows(app_lens: FastAPI) -> None:
    async with _client(app_lens) as client:
        await _login(client)
        resp = await client.get(f"/admin/m/{_SLUG}/?lens=open")
    assert resp.status_code == 200
    body = resp.text
    assert "alpha" in body and "bravo" in body
    assert "charlie" not in body
    # The Open tab is marked active.
    assert "tempest-admin-lens--active" in body


@pytest.mark.asyncio
async def test_closed_lens(app_lens: FastAPI) -> None:
    async with _client(app_lens) as client:
        await _login(client)
        resp = await client.get(f"/admin/m/{_SLUG}/?lens=closed")
    body = resp.text
    assert "charlie" in body
    assert "alpha" not in body and "bravo" not in body


@pytest.mark.asyncio
async def test_unknown_lens_shows_all(app_lens: FastAPI) -> None:
    async with _client(app_lens) as client:
        await _login(client)
        resp = await client.get(f"/admin/m/{_SLUG}/?lens=nope")
    assert resp.status_code == 200
    body = resp.text
    assert "alpha" in body and "charlie" in body


def test_lens_slug() -> None:
    assert Lens("Open Tickets").slug() == "open-tickets"
    assert Lens("High-Priority!").slug() == "high-priority"


class TestFilterKeysCheckedAtConstruction:
    """A filter key the repository would refuse fails at boot (#465)."""

    def test_lens_with_unknown_column_is_refused(self) -> None:
        """A lens typo names the lens and the key."""
        with pytest.raises(ValueError, match=r"lens 'Open'.*stauts"):
            AdminModel(model=Ticket, lenses=[Lens("Open", filters={"stauts": "open"})])

    def test_lens_with_unknown_operator_is_refused(self) -> None:
        """An unknown suffix on a real column is refused the same way."""
        with pytest.raises(ValueError, match="status__bogus"):
            AdminModel(
                model=Ticket,
                lenses=[Lens("Open", filters={"status__bogus": "open"})],
            )

    def test_list_filter_and_search_fields_are_checked(self) -> None:
        """Both options end up as ``filters`` keys, so both are checked."""
        with pytest.raises(ValueError, match=r"`list_filter`.*stauts"):
            AdminModel(model=Ticket, list_filter=["stauts"])
        with pytest.raises(ValueError, match=r"`search_fields`.*nmae"):
            AdminModel(model=Ticket, search_fields=["nmae"])

    def test_known_keys_and_range_sugar_pass(self) -> None:
        """Operators, real columns and ``start_in`` / ``end_in`` are accepted."""
        admin = AdminModel(
            model=Ticket,
            list_filter=["status"],
            search_fields=["name"],
            lenses=[
                Lens(
                    "Recent open",
                    filters={"status__in": ["open"], "start_in": None, "end_in": None},
                ),
            ],
        )
        assert admin.lenses[0].name == "Recent open"

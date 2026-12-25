"""The create form and the blank inline row start from the column defaults.

A checkbox used to come unchecked whatever the default, and an unchecked box
posts nothing, which is ``False``: a row created without touching the form was
inactive. The other columns come blank, and a blank box takes the default.
"""

from __future__ import annotations

import enum
import html
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.admin import (
    AdminModel,
    AdminSite,
    Inline,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.db import BaseUserModel, EnumList
from tempest_fastapi_sdk.testing import admin_login


class ToneEnum(enum.Enum):
    """A plain enum."""

    SOFT = "soft"
    LOUD = "loud"


class DefaultsUser(BaseUserModel):
    """The operator."""

    __tablename__ = "admin_defaults_users"


class DefaultsBoard(BaseModel):
    """The parent of the inline formset."""

    __tablename__ = "admin_defaults_board"

    name: Mapped[str] = mapped_column(String(32))


class DefaultsCard(BaseModel):
    """The administered model."""

    __tablename__ = "admin_defaults_card"

    title: Mapped[str] = mapped_column(String(32), default="untitled")
    listed: Mapped[bool] = mapped_column(default=True)
    hidden: Mapped[bool] = mapped_column(default=False)
    by_server: Mapped[bool] = mapped_column(server_default=sa.true())
    by_text: Mapped[bool] = mapped_column(server_default=sa.text("1"))
    by_call: Mapped[bool] = mapped_column(default=lambda: True)
    required_qty: Mapped[int] = mapped_column(default=3)
    qty: Mapped[int | None] = mapped_column(default=7)
    tone: Mapped[ToneEnum | None] = mapped_column(default=ToneEnum.LOUD)
    tones: Mapped[list[ToneEnum] | None] = mapped_column(
        EnumList(ToneEnum), default=[ToneEnum.SOFT]
    )
    board_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(DefaultsBoard.id))


BASE: str = f"/admin/m/{DefaultsCard.__tablename__}"
BOARD: str = f"/admin/m/{DefaultsBoard.__tablename__}"
CHECKED: set[str] = {"is_active", "listed", "by_server", "by_text"}


def posted_by_a_browser(page: str, action: str | None = None) -> dict[str, str]:
    """Collect what a browser submits for a form nobody touched.

    Args:
        page (str): The page.
        action (str | None): The form's ``action``; ``None`` takes the page.

    Returns:
        dict[str, str]: Every control, unchecked boxes left out.
    """
    if action is not None:
        page = page.partition(f'action="{action}"')[2].partition("</form>")[0]
    values: dict[str, str] = {}
    for tag in re.findall(r"<input[^>]*>", page):
        name = re.search(r'name="([^"]+)"', tag)
        value = re.search(r'value="([^"]*)"', tag)
        if name is None or ('type="checkbox"' in tag and "checked" not in tag):
            continue
        values[name.group(1)] = html.unescape(value.group(1)) if value else ""
    for name_, body in re.findall(
        r'<textarea name="([^"]+)"[^>]*>(.*?)</textarea>', page, re.S
    ):
        values[name_] = html.unescape(body)
    for name_, body in re.findall(
        r'<select name="([^"]+)"[^>]*>(.*?)</select>', page, re.S
    ):
        chosen = re.search(r'value="([^"]*)" selected', body)
        values[name_] = html.unescape(chosen.group(1)) if chosen else ""
    return values


@dataclass
class World:
    """A signed-in client over one board."""

    client: AsyncClient
    db: AsyncDatabaseManager
    board_id: uuid.UUID

    async def cards(self) -> list[DefaultsCard]:
        """Read every card.

        Returns:
            list[DefaultsCard]: Oldest first.
        """
        async with self.db.get_session_context() as session:
            statement = sa.select(DefaultsCard).order_by(DefaultsCard.created_at)
            return list((await session.scalars(statement)).all())

    async def create(
        self, *without: str, query: str = "", **changes: str
    ) -> tuple[Response, DefaultsCard | None]:
        """Submit the create form as the browser shows it.

        Args:
            *without (str): Boxes to uncheck.
            query (str): The query string of the form page.
            **changes (str): Values typed over.

        Returns:
            tuple[Response, DefaultsCard | None]: The answer and the row.
        """
        page = (await self.client.get(f"{BASE}/new{query}")).text
        values = posted_by_a_browser(page) | changes
        for name in without:
            del values[name]
        answer = await self.client.post(f"{BASE}/new", data=values)
        rows = await self.cards()
        return answer, rows[-1] if rows else None


@pytest.fixture
async def world() -> AsyncIterator[World]:
    """Mount the admin over one board and sign in.

    Yields:
        World: The signed-in world.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        user = DefaultsUser(email="op@example.com", hashed_password="", is_admin=True)
        user.set_password("hunter2")
        board = DefaultsBoard(name="Main")
        session.add_all([user, board])
        await session.commit()
        board_id = board.id
    site = AdminSite(title="Cards")
    site.register(AdminModel(model=DefaultsCard, bulk_edit_fields=["listed"]))
    site.register(
        AdminModel(
            model=DefaultsBoard,
            inlines=[Inline(DefaultsCard, fk_field="board_id", editable=True)],
        )
    )
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(DefaultsUser),
            secret_key="x" * 48,
            cookie_secure=False,
        )
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await admin_login(client, "op@example.com", "hunter2")
        yield World(client, db, board_id)
    await db.disconnect()


@pytest.mark.parametrize("prefilled", [False, True])
async def test_an_untouched_form_stores_the_defaults(
    world: World, prefilled: bool
) -> None:
    """Also when the page opens from an "Add" link that seeds a column."""
    query = f"?board_id={world.board_id}" if prefilled else ""
    answer, card = await world.create(query=query)
    assert answer.status_code == 303, answer.text
    assert card is not None
    assert {name for name in CHECKED if getattr(card, name)} == CHECKED
    assert card.hidden is False
    assert (card.title, card.required_qty) == ("untitled", 3)
    assert (card.qty, card.tone, card.tones) == (7, ToneEnum.LOUD, [ToneEnum.SOFT])
    assert card.board_id == (world.board_id if prefilled else None)


async def test_the_operator_still_chooses(world: World) -> None:
    """An unchecked box is ``False``, whatever the default."""
    answer, card = await world.create("is_active", "listed", "by_server")
    assert answer.status_code == 303, answer.text
    assert card is not None
    assert (card.is_active, card.listed, card.by_server) == (False, False, False)


async def test_the_query_string_wins(world: World) -> None:
    """A link can open the form with the box unchecked."""
    page = (await world.client.get(f"{BASE}/new?listed=false&qty=1")).text
    values = posted_by_a_browser(page)
    assert "listed" not in values and "is_active" in values
    assert values["qty"] == "1"


async def test_a_refused_form_keeps_what_was_chosen(world: World) -> None:
    """The re-render does not check the boxes again."""
    answer, card = await world.create("listed", qty="abc")
    assert answer.status_code == 400 and card is None
    values = posted_by_a_browser(answer.text)
    assert "listed" not in values and "is_active" in values


async def test_edit_and_bulk_edit_do_not_change(world: World) -> None:
    """They show the row, or nothing, never the default."""
    _, card = await world.create("listed")
    assert card is not None
    page = (await world.client.get(f"{BASE}/{card.id}/edit")).text
    values = posted_by_a_browser(page)
    assert "listed" not in values and "is_active" in values
    listing = (await world.client.get(f"{BASE}/")).text
    token = re.search(r'name="csrf_token" value="([^"]+)"', listing)
    assert token is not None
    step = await world.client.post(
        f"{BASE}/bulk",
        data={
            "csrf_token": token.group(1),
            "action": "bulk_edit",
            "ids": str(card.id),
        },
    )
    assert "listed" not in posted_by_a_browser(step.text)


async def test_the_blank_inline_row(world: World) -> None:
    """Untouched it adds nothing; with a title it stores the defaults."""
    url = f"{BOARD}/{world.board_id}"
    action = f"{url}/inlines/{DefaultsCard.__tablename__}"
    page = (await world.client.get(url)).text
    values = posted_by_a_browser(page, action)
    assert values["row.new0.is_active"] == "true"
    assert (await world.client.post(action, data=values)).status_code == 303
    assert await world.cards() == []
    added = await world.client.post(action, data={**values, "row.new0.title": "One"})
    assert added.status_code == 303, added.text
    (card,) = await world.cards()
    assert (card.is_active, card.listed, card.qty) == (True, True, 7)
    assert card.tones == [ToneEnum.SOFT]
    del values["row.new0.listed"]
    await world.client.post(action, data={**values, "row.new0.title": "Two"})
    assert [card.listed for card in await world.cards()] == [True, False]

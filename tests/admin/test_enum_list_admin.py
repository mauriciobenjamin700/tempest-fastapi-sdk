"""An ``EnumList`` column through the admin pages (#1283).

The form edits it as the JSON array the column stores, refuses a value
outside the enum with a field error, and the list, the detail page, the
exports, the import and the audit restore read it as members.
"""

from __future__ import annotations

import csv
import enum
import html
import io
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import String, select
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository
from tempest_fastapi_sdk.admin import (
    AdminModel,
    AdminSite,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.db import BaseAuditLogModel, BaseUserModel, EnumList
from tempest_fastapi_sdk.testing import admin_login


class LevelEnum(enum.Enum):
    """A plain enum: ``json.dumps`` cannot serialize its members."""

    READ_ONLY = "read"
    FULL = "full"


class EnumListUser(BaseUserModel):
    """The operator."""

    __tablename__ = "admin_enum_list_users"


class EnumListPlan(BaseModel):
    """The administered model."""

    __tablename__ = "admin_enum_list_plan"

    name: Mapped[str] = mapped_column(String(64))
    levels: Mapped[list[LevelEnum]] = mapped_column(EnumList(LevelEnum), default=list)


class EnumListAudit(BaseAuditLogModel):
    """Audit table of :class:`EnumListPlan`."""

    __tablename__ = "admin_enum_list_audit"


ACCEPTED: str = 'Accepted values: "read", "full".'
"""The end of every error the form gives for ``levels``."""

BASE: str = f"/admin/m/{EnumListPlan.__tablename__}"


@dataclass
class World:
    """A signed-in client, the database and one row."""

    client: AsyncClient
    db: AsyncDatabaseManager
    plan_id: uuid.UUID

    async def levels(self, name: str) -> list[LevelEnum]:
        """Read the stored list of the plan called ``name``.

        Args:
            name (str): The plan's name.

        Returns:
            list[LevelEnum]: Its levels.
        """
        async with self.db.get_session_context() as session:
            plan = await session.scalar(
                select(EnumListPlan).where(EnumListPlan.name == name)
            )
            assert plan is not None
            return list(plan.levels)

    async def fields(self, url: str) -> dict[str, str]:
        """Open a form page and return its hidden and text values.

        Args:
            url (str): The page.

        Returns:
            dict[str, str]: Field name to value, the ``levels`` box included.
        """
        page = (await self.client.get(url)).text
        fields = dict(re.findall(r'name="(\w+)" value="([^"]*)"', page))
        box = re.search(r'<textarea name="levels"[^>]*>(.*?)</textarea>', page, re.S)
        assert box is not None
        return {**fields, "levels": html.unescape(box.group(1))}


@pytest.fixture
async def world() -> AsyncIterator[World]:
    """Mount the admin over one seeded plan and sign in.

    Yields:
        World: The signed-in world.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        user = EnumListUser(email="op@example.com", hashed_password="", is_admin=True)
        user.set_password("hunter2")
        plan = EnumListPlan(name="Pro", levels=[LevelEnum.FULL, LevelEnum.READ_ONLY])
        session.add_all([user, plan])
        await session.commit()
        plan_id = plan.id
    site = AdminSite(title="Plans")
    site.register(
        AdminModel(
            model=EnumListPlan,
            list_display=["name", "levels"],
            can_import=True,
            audit_model=EnumListAudit,
        )
    )
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(EnumListUser),
            secret_key="x" * 48,
            cookie_secure=False,
        )
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await admin_login(client, "op@example.com", "hunter2")
        yield World(client=client, db=db, plan_id=plan_id)
    await db.disconnect()


async def test_list_and_detail_show_the_members(world: World) -> None:
    """Labels in the list, the stored array in the detail."""
    listing = await world.client.get(f"{BASE}/")
    assert "Full, Read only" in listing.text
    detail = await world.client.get(f"{BASE}/{world.plan_id}")
    assert detail.status_code == 200
    assert "LevelEnum." not in listing.text + detail.text
    assert re.search(r"\[\s*&#34;full&#34;,\s*&#34;read&#34;\s*\]", detail.text)


async def test_edit_round_trips(world: World) -> None:
    """The prefilled box is a valid submission; order and repetition stay."""
    url = f"{BASE}/{world.plan_id}/edit"
    fields = await world.fields(url)
    assert re.sub(r"\s", "", fields["levels"]) == '["full","read"]'
    assert (await world.client.post(url, data=fields)).status_code == 303
    assert await world.levels("Pro") == [LevelEnum.FULL, LevelEnum.READ_ONLY]
    fields = await world.fields(url)
    saved = await world.client.post(url, data={**fields, "levels": '["read", "read"]'})
    assert saved.status_code == 303, saved.text
    assert await world.levels("Pro") == [LevelEnum.READ_ONLY, LevelEnum.READ_ONLY]


async def test_restore_prefills_the_audited_list(world: World) -> None:
    """``update_audited`` records an in-place change, and the form undoes it."""
    async with world.db.get_session_context() as session:
        repo: BaseRepository[EnumListPlan] = BaseRepository(
            session, model=EnumListPlan, audit_model=EnumListAudit
        )
        plan = await repo.get_by_id(world.plan_id)
        before = repo.snapshot(plan)
        plan.levels.append(LevelEnum.FULL)
        await repo.update_audited(plan, before=before)
        entry = (await session.scalars(select(EnumListAudit))).one()
        assert entry.changes["levels"] == {
            "before": ["full", "read"],
            "after": ["full", "read", "full"],
        }
        entry_id = entry.id
    restored = await world.fields(f"{BASE}/{world.plan_id}/restore/{entry_id}")
    assert re.sub(r"\s", "", restored["levels"]) == '["full","read"]'


@pytest.mark.parametrize(
    ("typed", "message"),
    [
        ('["owner", "full"]', f'Not accepted: "owner". {ACCEPTED}'),
        ("[null]", f"Not accepted: null. {ACCEPTED}"),
        ("[true]", f"Not accepted: true. {ACCEPTED}"),
        ('[""]', f'Not accepted: "". {ACCEPTED}'),
        ('[{"a": 1}]', f'Not accepted: {{"a": 1}}. {ACCEPTED}'),
        ('"full"', f'Expected a JSON list, such as ["read"]. {ACCEPTED}'),
        ("null", f'Expected a JSON list, such as ["read"]. {ACCEPTED}'),
        ("{}", f'Expected a JSON list, such as ["read"]. {ACCEPTED}'),
        ("[full", "Invalid JSON for Levels."),
    ],
)
async def test_a_bad_value_is_a_field_error(
    world: World, typed: str, message: str
) -> None:
    """The form answers with the message and the row is not touched."""
    url = f"{BASE}/{world.plan_id}/edit"
    fields = await world.fields(url)
    answer = await world.client.post(url, data={**fields, "levels": typed})
    assert answer.status_code == 400
    assert message in html.unescape(answer.text)
    assert await world.levels("Pro") == [LevelEnum.FULL, LevelEnum.READ_ONLY]


async def test_exports_carry_the_stored_values(world: World) -> None:
    """An array in JSON, and in CSV the text the import takes."""
    exported = (await world.client.get(f"{BASE}/export.json")).json()
    assert exported[0]["levels"] == ["full", "read"]
    text = (await world.client.get(f"{BASE}/export.csv")).text
    (row,) = csv.DictReader(io.StringIO(text))
    assert row["levels"] == '["full", "read"]'

    page = (await world.client.get(f"{BASE}/import")).text
    token = re.search(r'name="csrf_token" value="([^"]+)"', page)
    assert token is not None
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerows([["name", "levels"], ["Copy", row["levels"]]])
    preview = await world.client.post(
        f"{BASE}/import",
        data={"csrf_token": token.group(1)},
        files={"file": ("plans.csv", out.getvalue(), "text/csv")},
    )
    hidden = dict(re.findall(r'name="(\w+)" value="([^"]*)"', preview.text))
    done = await world.client.post(f"{BASE}/import/confirm", data=hidden)
    assert done.status_code in (200, 303), done.text
    assert await world.levels("Copy") == [LevelEnum.FULL, LevelEnum.READ_ONLY]

"""An identity that does not fit its column answers like a missing row (#1043).

A URL segment, a posted ``ids`` value, an inline row key and a foreign-key
filter all reach the repository as text. Before #1043 every one of them went
through a coercion that only knew UUIDs: ``"not-a-uuid"`` reached a ``Uuid``
column as a string, the filter engine refused it, and the admin answered
``500``. A UUID-looking value aimed at a text ``identity_field`` was turned
into a :class:`uuid.UUID` against a ``String`` column. Each value is now
converted to the type of the column it is compared against, and one that does
not convert matches no row.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import ForeignKey, String, Uuid, func, select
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

SECRET: str = "x" * 48
BAD: str = "not-a-uuid"


class IdentityUser(BaseUserModel):
    """Admin account of this module."""

    __tablename__ = "admin_identity_users"


class IdentityTeam(BaseModel):
    """Parent row, addressed by UUID."""

    __tablename__ = "admin_identity_team"
    name: Mapped[str] = mapped_column(String(64), nullable=False)


class IdentityMember(BaseModel):
    """Child row with a UUID foreign key to the team."""

    __tablename__ = "admin_identity_member"
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    team_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("admin_identity_team.id"), nullable=False
    )


class IdentityTag(BaseModel):
    """Row addressed by a text ``identity_field``."""

    __tablename__ = "admin_identity_tag"
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)


World = tuple[FastAPI, AsyncDatabaseManager, str]


@pytest.fixture
async def world() -> AsyncIterator[World]:
    """Build an admin with a team, two members and a tag whose code is a UUID.

    Yields:
        World: The app, the database and the team id.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        user = IdentityUser(email="root@example.com", hashed_password="", is_admin=True)
        user.set_password("hunter2")
        team = IdentityTeam(name="Platform")
        session.add_all([user, team])
        await session.commit()
        await session.refresh(team)
        team_id = str(team.id)
        session.add_all(
            [
                IdentityMember(name="Ada", team_id=team.id),
                IdentityMember(name="Linus", team_id=team.id),
                IdentityTag(code=str(UUID(int=7))),
            ]
        )
        await session.commit()
    site = AdminSite(title="Identity Admin")
    site.register(
        AdminModel(
            model=IdentityTeam,
            can_duplicate=True,
            inlines=[
                Inline(
                    IdentityMember,
                    IdentityMember.team_id,
                    list_display=[IdentityMember.name],
                    editable=True,
                )
            ],
        )
    )
    site.register(
        AdminModel(model=IdentityMember, list_filter=[IdentityMember.team_id])
    )
    site.register(AdminModel(model=IdentityTag, identity_field=IdentityTag.code))
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(IdentityUser),
            secret_key=SECRET,
            cookie_secure=False,
        )
    )
    yield app, db, team_id
    await db.drop_tables()
    await db.disconnect()


def _client(app: FastAPI) -> AsyncClient:
    """Return a client that reports an unhandled error as a ``500``.

    Args:
        app (FastAPI): The admin app.

    Returns:
        AsyncClient: The client.
    """
    return AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    )


def _csrf(html: str) -> str:
    """Read the CSRF token out of a rendered page.

    Args:
        html (str): The page.

    Returns:
        str: The token.
    """
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


async def _member_count(db: AsyncDatabaseManager) -> int:
    """Count the member rows.

    Args:
        db (AsyncDatabaseManager): The database.

    Returns:
        int: How many members exist.
    """
    async with db.get_session_context() as session:
        return int(
            (
                await session.execute(select(func.count()).select_from(IdentityMember))
            ).scalar_one()
        )


_TEAM: str = IdentityTeam.__tablename__
_MEMBER: str = IdentityMember.__tablename__
_TAG: str = IdentityTag.__tablename__


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", ["", "/edit", "/duplicate"])
async def test_get_with_identity_that_is_not_a_uuid_is_404(
    world: World, suffix: str
) -> None:
    app, _db, _team_id = world
    async with _client(app) as client:
        await admin_login(client, "root@example.com", "hunter2")
        response = await client.get(f"/admin/m/{_TEAM}/{BAD}{suffix}")
        missing = await client.get(f"/admin/m/{_TEAM}/{uuid4()}{suffix}")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "record not found"}
    assert response.status_code == 404
    assert response.json() == missing.json()


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", ["/edit", "/delete"])
async def test_post_with_identity_that_is_not_a_uuid_is_404(
    world: World, suffix: str
) -> None:
    app, _db, team_id = world
    async with _client(app) as client:
        await admin_login(client, "root@example.com", "hunter2")
        token = _csrf((await client.get(f"/admin/m/{_TEAM}/{team_id}/edit")).text)
        response = await client.post(
            f"/admin/m/{_TEAM}/{BAD}{suffix}",
            data={"csrf_token": token, "name": "x"},
        )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_text_identity_that_looks_like_a_uuid_finds_its_row(
    world: World,
) -> None:
    app, _db, _team_id = world
    async with _client(app) as client:
        await admin_login(client, "root@example.com", "hunter2")
        found = await client.get(f"/admin/m/{_TAG}/{UUID(int=7)}")
        missing = await client.get(f"/admin/m/{_TAG}/{UUID(int=8)}")
    assert found.status_code == 200
    assert missing.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["delete", "deactivate"])
async def test_bulk_skips_ids_that_are_not_uuids(world: World, action: str) -> None:
    app, db, _team_id = world
    async with _client(app) as client:
        await admin_login(client, "root@example.com", "hunter2")
        token = _csrf((await client.get(f"/admin/m/{_MEMBER}/")).text)
        response = await client.post(
            f"/admin/m/{_MEMBER}/bulk",
            data={"csrf_token": token, "action": action, "ids": [BAD]},
            follow_redirects=False,
        )
    assert response.status_code == 303
    assert await _member_count(db) == 2


@pytest.mark.asyncio
async def test_fk_filter_that_is_not_a_uuid_lists_nothing(world: World) -> None:
    app, _db, _team_id = world
    async with _client(app) as client:
        await admin_login(client, "root@example.com", "hunter2")
        response = await client.get(f"/admin/m/{_MEMBER}/?filter_team_id={BAD}")
    assert response.status_code == 200
    assert "Ada" not in response.text
    assert "Linus" not in response.text


@pytest.mark.asyncio
async def test_inline_row_key_that_is_not_a_uuid_is_ignored(world: World) -> None:
    app, db, team_id = world
    async with _client(app) as client:
        await admin_login(client, "root@example.com", "hunter2")
        token = _csrf((await client.get(f"/admin/m/{_TEAM}/{team_id}")).text)
        response = await client.post(
            f"/admin/m/{_TEAM}/{team_id}/inlines/{_MEMBER}",
            data={
                "csrf_token": token,
                f"row.{BAD}.name": "Ghost",
                f"row.{BAD}.__delete": "true",
            },
            follow_redirects=False,
        )
    assert response.status_code == 303
    assert await _member_count(db) == 2

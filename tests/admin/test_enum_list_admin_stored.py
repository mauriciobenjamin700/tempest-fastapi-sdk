"""An ``EnumList`` row the enum no longer covers, through the admin (#1283).

A member removed from the enum leaves rows whose list the column refuses to
read. The panel is where someone fixes such a row, so its pages open it with
the stored array and a warning, and never write that array back or drop a
value of it. Outside the admin the read keeps raising.
"""

from __future__ import annotations

import csv
import enum
import html
import io
import json
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import JSON, ForeignKey, String, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseSchema
from tempest_fastapi_sdk.admin import (
    AdminActionContext,
    AdminActionResult,
    AdminCreateHandler,
    AdminModel,
    AdminSite,
    Inline,
    MetricCard,
    MetricValue,
    UserModelAuthBackend,
    admin_action,
    make_admin_router,
)
from tempest_fastapi_sdk.admin.i18n import AdminLocale
from tempest_fastapi_sdk.db import (
    AuditActionEnum,
    BaseAuditLogModel,
    BaseUserModel,
    EnumList,
    UnknownEnumValueError,
)
from tempest_fastapi_sdk.testing import admin_login


class SkillEnum(enum.Enum):
    """What the column accepts today."""

    READ = "read"
    WRITE = "write"


class StoredUser(BaseUserModel):
    """The operator."""

    __tablename__ = "admin_enum_stored_users"


class StoredTeam(BaseModel):
    """The parent of an inline formset."""

    __tablename__ = "admin_enum_stored_team"

    name: Mapped[str] = mapped_column(String(64))


class StoredMember(BaseModel):
    """The administered model."""

    __tablename__ = "admin_enum_stored_member"

    name: Mapped[str] = mapped_column(String(64))
    skills: Mapped[list[SkillEnum]] = mapped_column(EnumList(SkillEnum), default=list)
    loose: Mapped[list[SkillEnum] | None] = mapped_column(
        EnumList(SkillEnum, drop_unknown=True)
    )
    meta: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(String(64), default="none")
    team_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(StoredTeam.id))


class TeamInput(BaseSchema):
    """What the create handler asks for."""

    name: str


class StoredAudit(BaseAuditLogModel):
    """Audit table of :class:`StoredMember`."""

    __tablename__ = "admin_enum_stored_audit"


BASE: str = f"/admin/m/{StoredMember.__tablename__}"
TEAM: str = f"/admin/m/{StoredTeam.__tablename__}"


@dataclass
class World:
    """A signed-in client, the database and one row."""

    client: AsyncClient
    db: AsyncDatabaseManager
    member_id: uuid.UUID
    team_id: uuid.UUID
    seen: list[object] = field(default_factory=list)
    hook: list[object] = field(default_factory=list)

    async def store(self, column: str, value: object) -> None:
        """Write raw JSON into the row, past the column type.

        Args:
            column (str): The column.
            value (object): What to store.
        """
        async with self.db.get_session_context() as session:
            await session.execute(
                text(f"UPDATE {StoredMember.__tablename__} SET {column} = :value"),
                {"value": json.dumps(value)},
            )
            await session.commit()

    async def stored(self, column: str) -> object:
        """Read the raw JSON of the row, past the column type.

        Args:
            column (str): The column.

        Returns:
            object: The decoded value.
        """
        async with self.db.get_session_context() as session:
            raw = await session.scalar(
                text(f"SELECT {column} FROM {StoredMember.__tablename__}")
            )
            return None if raw is None else json.loads(raw)

    async def page(self, url: str) -> str:
        """Open a page that must answer ``200``.

        Args:
            url (str): The page.

        Returns:
            str: Its text, entities decoded.
        """
        answer = await self.client.get(url)
        assert answer.status_code == 200, answer.text
        return html.unescape(answer.text)

    async def submit(self, url: str, **changes: str) -> Response:
        """Post a form page back with some values changed.

        Args:
            url (str): The page.
            **changes (str): The boxes to change.

        Returns:
            Response: The answer.
        """
        page = (await self.client.get(url)).text
        values = dict(re.findall(r'name="([\w.-]+)" value="([^"]*)"', page))
        boxes = re.findall(
            r'<textarea name="([\w.-]+)"[^>]*>(.*?)</textarea>', page, re.S
        )
        values.update({name: html.unescape(body) for name, body in boxes})
        return await self.client.post(url, data={**values, **changes})


async def _build(locale: AdminLocale) -> AsyncIterator[World]:
    """Mount the admin over one seeded row and sign in.

    Args:
        locale (AdminLocale): The panel's language.

    Yields:
        World: The signed-in world.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        user = StoredUser(email="op@example.com", hashed_password="", is_admin=True)
        user.set_password("hunter2")
        team = StoredTeam(name="Ops")
        session.add_all([user, team])
        await session.flush()
        member = StoredMember(name="Ana", skills=[SkillEnum.READ], team_id=team.id)
        session.add(member)
        await session.flush()
        entry = StoredAudit(
            entity="StoredMember",
            entity_id=str(member.id),
            action=AuditActionEnum.UPDATE.value,
            changes={
                "skills": {"before": ["read"], "after": ["gone"]},
                "meta": {"before": {"é": True}, "after": None},
                "name": {"before": "Bia", "after": "Ana"},
            },
        )
        session.add(entry)
        await session.commit()
        member_id, team_id = member.id, team.id
    world_seen: list[object] = []
    world_hook: list[object] = []

    @admin_action(label="Read", name="read")
    async def read_skills(context: AdminActionContext) -> AdminActionResult:
        """Read the rows as project code does.

        Args:
            context (AdminActionContext): The action's context.

        Returns:
            AdminActionResult: Whether the read raised.
        """
        try:
            await context.db_session.execute(select(StoredMember))
        except UnknownEnumValueError as exc:
            world_seen.append(exc)
        return AdminActionResult(message="done")

    async def card(session: AsyncSession) -> MetricValue:
        """Read the rows as a dashboard card of the project does.

        Args:
            session (AsyncSession): The admin's session.

        Returns:
            MetricValue: Never, over an unreadable row.
        """
        try:
            await session.execute(select(StoredMember))
        except UnknownEnumValueError as exc:
            world_seen.append(exc)
        return MetricValue(value=1)

    async def create_team(
        data: TeamInput, context: AdminActionContext
    ) -> AdminActionResult | None:
        """Read the rows from a create handler of the project.

        Args:
            data (TeamInput): The input.
            context (AdminActionContext): The handler's context.

        Returns:
            AdminActionResult | None: Whether the read raised.
        """
        return await read_skills(context)

    def remember(row: StoredMember, form: object) -> dict[str, str]:
        """Record the list a ``validate_edit`` hook receives.

        Args:
            row (StoredMember): The row the panel opened.
            form (object): The submission.

        Returns:
            dict[str, str]: No error.
        """
        world_hook.append(list(row.skills))
        return {}

    site = AdminSite(
        title="Members",
        locale=locale,
        recent_activity=5,
        dashboard_cards=[MetricCard(label="Rows", compute=card)],
    )
    site.register(
        AdminModel(
            model=StoredMember,
            list_display=["name", "skills", "loose"],
            search_fields=["name"],
            audit_model=StoredAudit,
            bulk_edit_fields=["note"],
            actions=[read_skills],
            validate_edit=remember,
        )
    )
    site.register(
        AdminModel(
            model=StoredTeam,
            create_handler=AdminCreateHandler(schema=TeamInput, handler=create_team),
            inlines=[Inline(StoredMember, fk_field="team_id", editable=True)],
        )
    )
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(StoredUser),
            secret_key="x" * 48,
            cookie_secure=False,
        )
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await admin_login(client, "op@example.com", "hunter2")
        yield World(client, db, member_id, team_id, world_seen, world_hook)
    await db.disconnect()


@pytest.fixture
async def world() -> AsyncIterator[World]:
    """Yield the panel in English.

    Yields:
        World: The signed-in world.
    """
    async for built in _build("en"):
        yield built


@pytest.fixture
async def world_pt() -> AsyncIterator[World]:
    """Yield the panel in Portuguese.

    Yields:
        World: The signed-in world.
    """
    async for built in _build("pt-BR"):
        yield built


STALE: list[object] = ["read", "gone"]


async def test_the_form_says_what_the_column_takes(world: World) -> None:
    """The hint of the list names its values; a plain JSON column keeps its own."""
    page = await world.page(f"{BASE}/{world.member_id}/edit")
    skills, _, rest = page.partition('name="skills"')[2].partition("</label>")
    assert "JSON list. Accepted values:" in skills
    assert '<code>"read"</code>' in skills and '<code>"write"</code>' in skills
    assert "<code>{}</code>" not in skills
    meta = rest.partition('name="meta"')[2].partition("</label>")[0]
    assert "<code>{}</code>" in meta


async def test_the_portuguese_texts(world_pt: World) -> None:
    """Hint and errors, in the other language."""
    url = f"{BASE}/{world_pt.member_id}/edit"
    page = await world_pt.page(url)
    assert "Lista JSON. Valores aceitos:" in page
    accepted = 'Valores aceitos: "read", "write".'
    for typed, message in {
        '["gone"]': f'Não aceito: "gone". {accepted}',
        "{}": f'É preciso uma lista JSON, como ["read"]. {accepted}',
        "": "Este campo não pode ficar em branco: escreva [] para uma lista vazia.",
    }.items():
        answer = await world_pt.submit(url, skills=typed)
        assert answer.status_code == 400
        assert message in html.unescape(answer.text)


@pytest.mark.parametrize("value", [STALE, {"a": 1}, "read", [None, 3]])
async def test_every_page_opens_the_row(world: World, value: object) -> None:
    """List, search, detail, edit, inline, dashboard and exports."""
    await world.store("skills", value)
    shown = json.dumps(value)
    listing = await world.page(f"{BASE}/")
    assert shown in listing and "tempest-admin-value--invalid" in listing
    assert "Not accepted" in listing or "Expected a JSON list" in listing
    detail = await world.page(f"{BASE}/{world.member_id}")
    assert json.dumps(value, indent=2, sort_keys=True) in detail
    assert 'Accepted values: "read", "write".' in detail
    edit = await world.page(f"{BASE}/{world.member_id}/edit")
    assert json.dumps(value, indent=2, sort_keys=True) in edit
    assert "tempest-admin-form__field-error" in edit
    assert "Ana" in await world.page("/admin/search?q=Ana")
    assert 'Accepted values: "read", "write".' in await world.page(
        f"{TEAM}/{world.team_id}"
    )
    assert "Members" in await world.page("/admin/")
    exported = (await world.client.get(f"{BASE}/export.json")).json()
    assert exported[0]["skills"] == value
    rows = csv.DictReader(io.StringIO(await world.page(f"{BASE}/export.csv")))
    assert next(iter(rows))["skills"] == shown
    assert await world.stored("skills") == value


async def test_the_save_waits_for_the_correction(world: World) -> None:
    """The prefilled array is refused, then the corrected one is stored."""
    await world.store("skills", STALE)
    url = f"{BASE}/{world.member_id}/edit"
    refused = await world.submit(url, name="Bia")
    assert refused.status_code == 400
    assert 'Not accepted: "gone".' in html.unescape(refused.text)
    assert world.hook == [[SkillEnum.READ, "gone"]]
    assert await world.stored("skills") == STALE
    assert (await world.submit(url, skills='["write"]')).status_code == 303
    assert await world.stored("skills") == ["write"]


async def test_dropped_values_are_shown_too(world: World) -> None:
    """With ``drop_unknown`` a save would lose what the page did not show."""
    await world.store("loose", STALE)
    assert json.dumps(STALE) in await world.page(f"{BASE}/")
    refused = await world.submit(f"{BASE}/{world.member_id}/edit", name="Bia")
    assert refused.status_code == 400
    assert await world.stored("loose") == STALE


async def test_a_bulk_edit_leaves_the_list_alone(world: World) -> None:
    """Writing another column does not rewrite the array."""
    await world.store("skills", STALE)
    token = re.search(
        r'name="csrf_token" value="([^"]+)"', await world.page(BASE + "/")
    )
    assert token is not None
    form = {
        "csrf_token": token.group(1),
        "action": "bulk_edit",
        "ids": str(world.member_id),
    }
    step = await world.client.post(f"{BASE}/bulk", data=form)
    assert step.status_code == 200, step.text
    hidden = dict(re.findall(r'name="(\w+)" value="([^"]*)"', step.text))
    done = await world.client.post(f"{BASE}/bulk", data={**hidden, "note": "x"})
    assert done.status_code == 303, done.text
    assert await world.stored("skills") == STALE
    async with world.db.get_session_context() as session:
        entries = (
            await session.scalars(
                select(StoredAudit).where(StoredAudit.actor.is_not(None))
            )
        ).all()
        assert [entry.changes["note"]["after"] for entry in entries] == ["x"]


async def test_project_code_still_gets_the_error(world: World) -> None:
    """An action, a card, a create handler and an outside query read strictly."""
    await world.store("skills", STALE)
    listing = await world.page(f"{BASE}/")
    token = re.search(r'name="csrf_token" value="([^"]+)"', listing)
    assert token is not None
    await world.client.post(
        f"{BASE}/bulk",
        data={
            "csrf_token": token.group(1),
            "action": "custom:read",
            "ids": str(world.member_id),
        },
    )
    assert len(world.seen) == 1
    await world.page("/admin/")
    assert len(world.seen) == 2
    await world.submit(f"{TEAM}/new", name="Dev")
    assert len(world.seen) == 3
    async with world.db.get_session_context() as session:
        with pytest.raises(UnknownEnumValueError):
            await session.execute(select(StoredMember))


@pytest.mark.parametrize(
    ("box", "message"),
    [
        ("skills", "This field cannot be blank: write [] for an empty list."),
        (
            "meta",
            "This field cannot be blank: write {} for an empty object or [] for an "
            "empty list.",
        ),
    ],
)
async def test_a_blanked_box_is_an_error_on_edit(
    world: World, box: str, message: str
) -> None:
    """It used to answer success and keep the old value."""
    await world.store("meta", {"a": "b"})
    before = await world.stored(box)
    answer = await world.submit(f"{BASE}/{world.member_id}/edit", **{box: ""})
    assert answer.status_code == 400
    assert message in html.unescape(answer.text)
    assert await world.stored(box) == before


async def test_a_blank_box_takes_the_default_on_create(world: World) -> None:
    """The create form and a new inline row still apply ``default=``."""
    created = await world.submit(f"{BASE}/new", name="Bia", skills="", meta="")
    assert created.status_code == 303, created.text
    page = await world.page(f"{TEAM}/{world.team_id}")
    action = re.search(r'action="([^"]+/inlines/[^"]+)"', page)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page)
    assert action is not None and token is not None
    added = await world.client.post(
        action.group(1),
        data={"csrf_token": token.group(1), "row.new0.name": "Caio"},
    )
    assert added.status_code == 303, added.text
    async with world.db.get_session_context() as session:
        rows = (
            await session.scalars(
                select(StoredMember).where(StoredMember.name.in_(["Bia", "Caio"]))
            )
        ).all()
        assert [(row.skills, row.meta) for row in rows] == [([], {}), ([], {})]


async def test_the_history_shows_json(world: World) -> None:
    """Lists and objects as JSON, text without quotes."""
    detail = await world.page(f"{BASE}/{world.member_id}")
    assert '<td>["read"]</td>' in detail and '<td>["gone"]</td>' in detail
    assert '<td>{"é": true}</td>' in detail
    assert "<td>Bia</td>" in detail

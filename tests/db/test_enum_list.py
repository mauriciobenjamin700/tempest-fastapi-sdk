"""``EnumList``: a list of enum members in one JSON column (#1283)."""

from __future__ import annotations

import enum
import hashlib
import logging
import pickle
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import JSON, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import StatementError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.schema import CreateTable

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository
from tempest_fastapi_sdk.core import BaseStrEnum
from tempest_fastapi_sdk.db import EnumList, UnknownEnumValueError
from tempest_fastapi_sdk.db.audit import diff_snapshots, snapshot_model
from tempest_fastapi_sdk.exceptions import InvalidFilterValueException
from tempest_fastapi_sdk.schemas import BaseResponseSchema, BaseSchema


class RoleEnum(BaseStrEnum):
    """Roles an invite grants."""

    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"


class OtherEnum(BaseStrEnum):
    """Another enum sharing one value with :class:`RoleEnum`."""

    ADMIN = "admin"


class LevelEnum(enum.Enum):
    """A plain enum with integer values, which JSON cannot serialize."""

    LOW = 1
    HIGH = 2


SHARED: EnumList[RoleEnum] = EnumList(RoleEnum)
"""One type instance used by two columns."""


class EnumListInvite(BaseModel):
    """The model of these tests."""

    __tablename__ = "enum_list_invite"

    roles: Mapped[list[RoleEnum]] = mapped_column(SHARED, default=list)
    initial: Mapped[list[RoleEnum]] = mapped_column(SHARED, default=[RoleEnum.VIEWER])
    extra: Mapped[list[RoleEnum] | None] = mapped_column(EnumList(RoleEnum))
    levels: Mapped[list[LevelEnum]] = mapped_column(
        EnumList(LevelEnum, drop_unknown=True), default=list
    )


class InviteResponse(BaseResponseSchema):
    """Response schema read with ``from_attributes``."""

    roles: list[RoleEnum]
    extra: list[RoleEnum] | None


class InviteCreate(BaseSchema):
    """Create schema; ``BaseSchema`` holds enum values, not members."""

    roles: list[RoleEnum]


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """Yield a session on a fresh in-memory database.

    Yields:
        AsyncSession: The session.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as opened:
        yield opened
    await db.disconnect()


async def _stored(session: AsyncSession, column: str = "roles") -> object:
    """Read the raw text of a column of the only row.

    Args:
        session (AsyncSession): The session.
        column (str): The column.

    Returns:
        object: What SQLite holds.
    """
    row = await session.execute(sa.text(f"SELECT {column} FROM enum_list_invite"))
    return row.scalar_one()


async def _add(session: AsyncSession, **values: object) -> EnumListInvite:
    """Commit one invite and expire it.

    Args:
        session (AsyncSession): The session.
        **values (object): Column values.

    Returns:
        EnumListInvite: The row, reloaded from the database.
    """
    invite = EnumListInvite(**values)
    session.add(invite)
    await session.commit()
    await session.refresh(invite)
    return invite


class TestRoundTrip:
    async def test_members_come_back_in_order_with_repetitions(
        self, session: AsyncSession
    ) -> None:
        roles = [RoleEnum.VIEWER, RoleEnum.ADMIN, RoleEnum.VIEWER]
        invite = await _add(session, roles=roles, levels=[LevelEnum.HIGH])
        assert invite.roles == roles
        assert all(type(role) is RoleEnum for role in invite.roles)
        assert invite.levels == [LevelEnum.HIGH]
        assert await _stored(session) == '["viewer", "admin", "viewer"]'
        assert await _stored(session, "levels") == "[2]"

    async def test_none_is_sql_null(self, session: AsyncSession) -> None:
        invite = await _add(session, roles=[], extra=None)
        assert invite.extra is None
        assert await _stored(session, "extra") is None
        invite.extra = [RoleEnum.ADMIN]
        await session.commit()
        invite.extra = None
        await session.commit()
        assert await _stored(session, "extra") is None

    async def test_core_select_returns_members(self, session: AsyncSession) -> None:
        await _add(session, roles=[RoleEnum.ADMIN])
        value = await session.scalar(select(EnumListInvite.roles))
        assert value == [RoleEnum.ADMIN]
        assert value is not None
        assert type(value[0]) is RoleEnum


class TestDefaults:
    async def test_default_list_is_not_shared(self, session: AsyncSession) -> None:
        first, second = EnumListInvite(), EnumListInvite()
        session.add_all([first, second])
        await session.flush()
        first.roles.append(RoleEnum.ADMIN)
        first.initial.append(RoleEnum.ADMIN)
        assert second.roles == []
        assert second.initial == [RoleEnum.VIEWER]
        await session.commit()
        await session.refresh(first)
        assert first.roles == [RoleEnum.ADMIN]
        assert first.initial == [RoleEnum.VIEWER, RoleEnum.ADMIN]
        assert (await _add(session)).initial == [RoleEnum.VIEWER]

    async def test_assigned_list_is_copied(self, session: AsyncSession) -> None:
        source = [RoleEnum.ADMIN]
        invite = await _add(session, roles=source)
        invite.roles.append(RoleEnum.EDITOR)
        assert source == [RoleEnum.ADMIN]


MUTATIONS: dict[str, Callable[[list[RoleEnum]], object]] = {
    "append": lambda roles: roles.append(RoleEnum.ADMIN),
    "extend": lambda roles: roles.extend([RoleEnum.ADMIN]),
    "iadd": lambda roles: roles.__iadd__([RoleEnum.ADMIN]),
    "imul": lambda roles: roles.__imul__(2),
    "insert": lambda roles: roles.insert(0, RoleEnum.ADMIN),
    "remove": lambda roles: roles.remove(RoleEnum.EDITOR),
    "pop": lambda roles: roles.pop(),
    "clear": lambda roles: roles.clear(),
    "sort": lambda roles: roles.sort(),
    "reverse": lambda roles: roles.reverse(),
    "setitem": lambda roles: roles.__setitem__(0, RoleEnum.ADMIN),
    "set_slice": lambda roles: roles.__setitem__(slice(0, 1), [RoleEnum.ADMIN] * 2),
    "delitem": lambda roles: roles.__delitem__(0),
}


class TestMutation:
    @pytest.mark.parametrize("name", sorted(MUTATIONS))
    async def test_change_on_a_loaded_row_is_persisted(
        self, session: AsyncSession, name: str
    ) -> None:
        before = [RoleEnum.VIEWER, RoleEnum.EDITOR]
        invite = await _add(session, roles=before)
        MUTATIONS[name](invite.roles)
        expected = list(invite.roles)
        assert expected != before
        await session.commit()
        await session.refresh(invite)
        assert invite.roles == expected

    async def test_repository_update_persists_the_change(
        self, session: AsyncSession
    ) -> None:
        added = await _add(session, roles=[RoleEnum.VIEWER])
        repo: BaseRepository[EnumListInvite] = BaseRepository(
            session, model=EnumListInvite
        )
        invite = await repo.get_by_id(added.id)
        invite.roles.append(RoleEnum.ADMIN)
        await repo.update(invite)
        await session.refresh(invite)
        assert invite.roles == [RoleEnum.VIEWER, RoleEnum.ADMIN]

    async def test_a_pickled_row_still_tracks(self, session: AsyncSession) -> None:
        invite = await _add(session, roles=[RoleEnum.VIEWER])
        session.expunge(invite)
        copy: EnumListInvite = pickle.loads(pickle.dumps(invite))
        session.add(copy)
        copy.roles.append(RoleEnum.ADMIN)
        await session.commit()
        await session.refresh(copy)
        assert copy.roles == [RoleEnum.VIEWER, RoleEnum.ADMIN]


class TestRefusedOnWrite:
    def test_assignment_names_every_unknown_value(self) -> None:
        with pytest.raises(UnknownEnumValueError) as caught:
            EnumListInvite(roles=["owner", "admin", "guest"])
        assert caught.value.values == ["owner", "guest"]
        assert caught.value.enum_class is RoleEnum
        assert str(caught.value) == (
            "roles: 'owner', 'guest' not in RoleEnum "
            "(accepted values: 'admin', 'editor', 'viewer')"
        )

    def test_member_of_another_enum_is_refused(self) -> None:
        with pytest.raises(UnknownEnumValueError):
            EnumListInvite(roles=[OtherEnum.ADMIN])

    @pytest.mark.parametrize("value", ["admin", {"admin"}, 3])
    def test_not_a_list_is_refused(self, value: object) -> None:
        with pytest.raises(TypeError, match="roles: expected a list of RoleEnum"):
            EnumListInvite(roles=value)

    def test_in_place_writes_are_refused(self) -> None:
        roles: list[object] = EnumListInvite(roles=[RoleEnum.ADMIN]).roles  # type: ignore[assignment]
        for write in (
            lambda: roles.append("owner"),
            lambda: roles.extend(["owner"]),
            lambda: roles.insert(0, "owner"),
            lambda: roles.__setitem__(0, "owner"),
            lambda: roles.__setitem__(slice(0, 1), ["owner"]),
        ):
            with pytest.raises(UnknownEnumValueError):
                write()
        assert roles == [RoleEnum.ADMIN]

    def test_a_value_becomes_the_member(self) -> None:
        dumped = InviteCreate(roles=[RoleEnum.ADMIN]).model_dump()
        invite = EnumListInvite(**dumped)
        invite.roles.append("editor")  # type: ignore[arg-type]
        assert [type(role) for role in invite.roles] == [RoleEnum, RoleEnum]

    async def test_core_insert_names_table_and_column(
        self, session: AsyncSession
    ) -> None:
        with pytest.raises(StatementError) as caught:
            await session.execute(
                sa.insert(EnumListInvite).values(roles=["owner"], initial=[], levels=[])
            )
        assert isinstance(caught.value.orig, UnknownEnumValueError)
        assert caught.value.orig.column == "enum_list_invite.roles"

    def test_enum_values_json_changes_are_refused(self) -> None:
        class PairEnum(enum.Enum):
            """A value JSON would give back as a list."""

            A = (1, 2)

        with pytest.raises(TypeError, match="str and int values only"):
            EnumList(PairEnum)
        with pytest.raises(TypeError, match="expects an enum class"):
            EnumList(str)  # type: ignore[type-var]


class TestValueThatLeftTheEnum:
    async def test_read_names_column_enum_and_value(
        self, session: AsyncSession
    ) -> None:
        await _add(session, roles=[RoleEnum.ADMIN])
        await session.execute(
            sa.text("""UPDATE enum_list_invite SET roles = '["admin", "owner"]'""")
        )
        session.expire_all()
        with pytest.raises(UnknownEnumValueError) as caught:
            await session.scalars(select(EnumListInvite))
        assert caught.value.values == ["owner"]
        assert str(caught.value).startswith(
            "enum_list_invite.roles: 'owner' not in RoleEnum"
        )
        clone = pickle.loads(pickle.dumps(caught.value))
        assert str(clone) == str(caught.value)

    async def test_drop_unknown_warns_and_keeps_the_row(
        self, session: AsyncSession, caplog: pytest.LogCaptureFixture
    ) -> None:
        await _add(session, levels=[LevelEnum.LOW])
        await session.execute(sa.text("UPDATE enum_list_invite SET levels = '[1, 9]'"))
        session.expire_all()
        with caplog.at_level(logging.WARNING, "tempest_fastapi_sdk.db.enum_list"):
            invite = (await session.scalars(select(EnumListInvite))).one()
        assert invite.levels == [LevelEnum.LOW]
        assert "enum_list_invite.levels: 9 not in LevelEnum" in caplog.text
        await session.commit()
        assert await _stored(session, "levels") == "[1, 9]"

    async def test_json_that_is_not_an_array(self, session: AsyncSession) -> None:
        await _add(session, roles=[RoleEnum.ADMIN])
        await session.execute(sa.text("UPDATE enum_list_invite SET roles = '{}'"))
        session.expire_all()
        with pytest.raises(TypeError, match=r"enum_list_invite\.roles: expected"):
            await session.scalars(select(EnumListInvite))


class TestComparison:
    async def test_equality_filters_the_whole_list(self, session: AsyncSession) -> None:
        await _add(session, roles=[RoleEnum.ADMIN, RoleEnum.VIEWER])
        same = [RoleEnum.ADMIN, RoleEnum.VIEWER]
        query = select(sa.func.count()).select_from(EnumListInvite)
        assert await session.scalar(query.where(EnumListInvite.roles == same)) == 1
        reordered = query.where(EnumListInvite.roles == same[::-1])
        assert await session.scalar(reordered) == 0

    @pytest.mark.parametrize("value", ["admin", RoleEnum.ADMIN, [RoleEnum.ADMIN]])
    async def test_dict_filter_by_member_is_refused(
        self, session: AsyncSession, value: object
    ) -> None:
        repo: BaseRepository[EnumListInvite] = BaseRepository(
            session, model=EnumListInvite
        )
        with pytest.raises(InvalidFilterValueException):
            await repo.list({"roles": value})

    def test_cache_key_covers_both_arguments(self) -> None:
        keys = {
            type_._static_cache_key
            for type_ in (
                EnumList(RoleEnum),
                EnumList(RoleEnum),
                EnumList(RoleEnum, drop_unknown=True),
                EnumList(OtherEnum),
            )
        }
        assert len(keys) == 3

    async def test_cached_statement_keeps_drop_unknown_apart(
        self, session: AsyncSession
    ) -> None:
        await _add(session, roles=[])
        await session.execute(
            sa.text("""UPDATE enum_list_invite SET roles = '["owner"]'""")
        )
        lenient = sa.type_coerce(
            EnumListInvite.roles, EnumList(RoleEnum, drop_unknown=True)
        )
        strict = sa.type_coerce(EnumListInvite.roles, EnumList(RoleEnum))
        assert await session.scalar(select(lenient)) == []
        with pytest.raises(UnknownEnumValueError):
            await session.scalar(select(strict))


class TestSchemaAndAudit:
    async def test_from_attributes(self, session: AsyncSession) -> None:
        invite = await _add(session, roles=[RoleEnum.ADMIN])
        schema = InviteResponse.model_validate(invite)
        assert schema.model_dump(mode="json")["roles"] == ["admin"]
        assert schema.extra is None
        assert schema.roles is not invite.roles

    async def test_snapshot_does_not_follow_the_row(
        self, session: AsyncSession
    ) -> None:
        invite = await _add(session, roles=[RoleEnum.ADMIN], levels=[LevelEnum.LOW])
        before = snapshot_model(invite)
        invite.roles.append(RoleEnum.VIEWER)
        assert before["levels"] == [1]
        assert diff_snapshots(before, snapshot_model(invite)) == {
            "roles": {"before": ["admin"], "after": ["admin", "viewer"]}
        }


class TestDDL:
    def test_jsonb_on_postgresql_json_elsewhere(self) -> None:
        table = EnumListInvite.__table__
        on_pg = str(CreateTable(table).compile(dialect=postgresql.dialect()))  # type: ignore[arg-type]
        on_sqlite = str(CreateTable(table).compile(dialect=sqlite.dialect()))  # type: ignore[arg-type]
        assert "roles JSONB NOT NULL" in on_pg
        assert "extra JSONB," in on_pg
        assert "roles JSON NOT NULL" in on_sqlite
        assert "CHECK" not in on_sqlite

    def test_a_shared_type_names_each_column(self) -> None:
        columns = EnumListInvite.__table__.c
        assert columns.roles.type is not columns.initial.type
        assert isinstance(columns.roles.type.impl_instance, JSON)
        with pytest.raises(UnknownEnumValueError, match=r"enum_list_invite\.initial"):
            columns.initial.type.to_members(["owner"])


CONSUMER: str = '''"""A consumer's model."""

from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.core import BaseStrEnum
from tempest_fastapi_sdk.db import EnumList


class RoleEnum(BaseStrEnum):
    ADMIN = "admin"


class InviteModel(BaseModel):
    roles: Mapped[list[RoleEnum]] = mapped_column(EnumList(RoleEnum), default=list)
    extra: Mapped[list[RoleEnum] | None] = mapped_column(EnumList(RoleEnum))


def read(invite: InviteModel) -> None:
    reveal_type(invite.roles)
    reveal_type(invite.roles[0])
    reveal_type(invite.extra)
    reveal_type(EnumList(RoleEnum))
    invite.roles.append(RoleEnum.ADMIN)
    invite.roles.append("admin")
'''


def test_the_consumer_sees_a_list_of_members(tmp_path: Path) -> None:
    """``mypy --strict`` on a consumer module, outside this repo's config.

    Args:
        tmp_path (Path): Pytest's per-test directory.
    """
    (tmp_path / "consumer.py").write_text(CONSUMER, encoding="utf-8")
    (tmp_path / "mypy.ini").write_text("[mypy]\n", encoding="utf-8")
    digest = hashlib.sha256(str(Path(__file__)).encode("utf-8")).hexdigest()[:12]
    cache = Path(tempfile.gettempdir()) / f"tempest-mypy-{digest}-enum-list"
    command = [sys.executable, "-m", "mypy", "--strict", "--cache-dir", str(cache)]
    result = subprocess.run(
        [*command, "consumer.py"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    lines = result.stdout.splitlines()
    assert 'Revealed type is "list[consumer.RoleEnum]"' in lines[0].replace(
        "builtins.", ""
    )
    assert 'Revealed type is "consumer.RoleEnum"' in lines[1]
    assert "list[consumer.RoleEnum] | None" in lines[2].replace("builtins.", "")
    assert "EnumList[consumer.RoleEnum]" in lines[3]
    errors = [line for line in lines if ": error:" in line]
    assert len(errors) == 1, result.stdout
    assert "[arg-type]" in errors[0]

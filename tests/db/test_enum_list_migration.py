"""``EnumList`` through generated migrations, on SQLite and PostgreSQL (#1283).

Each case scaffolds a project, lets ``alembic revision --autogenerate``
write the file and runs it untouched with the bare ``alembic`` CLI, then
asks ``alembic check`` whether the migrated database still differs from the
models. The PostgreSQL half is marked ``docker`` (``make test-docker`` or
``TEST_POSTGRES_URL``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from tempest_fastapi_sdk.db import AlembicHelper
from tests.db.test_alembic_env import _alembic, _ok
from tests.db.test_enum_migration_lifecycle import (  # noqa: F401
    _revision,
    postgres_server,
    postgres_url,
)

HEADER: str = '''"""Models for the EnumList migration tests."""

import enum

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.db import EnumList


class RoleEnum(enum.StrEnum):
    """Roles of an invite."""

    ADMIN = "admin"
    VIEWER = "viewer"


class InviteModel(BaseModel):
    """The table every case evolves."""

    __tablename__ = "invites"

    name: Mapped[str]
'''
"""The model module every case starts from; columns are appended to it."""

ROLES: str = (
    "    roles: Mapped[list[RoleEnum]] = mapped_column("
    "EnumList(RoleEnum), default=list)\n"
    "    extra: Mapped[list[RoleEnum] | None] = mapped_column(EnumList(RoleEnum))\n"
)
"""A required and a nullable list."""

ROLES_WITH_SERVER_DEFAULT: str = (
    "    roles: Mapped[list[RoleEnum]] = mapped_column(\n"
    '        EnumList(RoleEnum), default=list, server_default="[]"\n'
    "    )\n"
)
"""A required list a table with rows can receive."""

HAND_WRITTEN: str = "    roles: Mapped[list[str]] = mapped_column(sa.JSON())\n"
"""The ``JSON`` column a hand-written ``TypeDecorator`` creates."""

RENDERED: str = 'sa.JSON().with_variant(postgresql.JSONB(), "postgresql")'
"""How the migration spells the type, after its ``ruff format`` hook."""

INSERT: str = (
    "INSERT INTO invites (id, name, is_active, created_at, updated_at{columns}) "
    "VALUES ('11111111111141118111111111111111', 'a', true, "
    "'2026-01-01 00:00:00+00:00', '2026-01-01 00:00:00+00:00'{values})"
)
"""One row in raw SQL, so the test does not depend on the model module."""


def _write(root: Path, columns: str) -> None:
    """Write the model module with ``columns`` appended to ``InviteModel``.

    Args:
        root (Path): The project root.
        columns (str): Column declarations, indented for the class body.
    """
    (root / "envmodels" / "__init__.py").write_text(HEADER + columns, encoding="utf-8")


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Scaffold an Alembic project whose metadata comes from ``envmodels``.

    Args:
        tmp_path (Path): Pytest's per-test directory.
        monkeypatch (pytest.MonkeyPatch): Moves the working directory.

    Returns:
        Path: The project root.
    """
    (tmp_path / "envmodels").mkdir()
    _write(tmp_path, "")
    monkeypatch.chdir(tmp_path)
    AlembicHelper(config_path=str(tmp_path / "alembic.ini")).init(
        directory="alembic",
        metadata_module="envmodels",
    )
    return tmp_path


@pytest.fixture(params=["sqlite", pytest.param("pg", marks=pytest.mark.docker)])
def url(request: pytest.FixtureRequest, project: Path) -> Iterator[str]:
    """Yield the URL of an empty database on each backend.

    Args:
        request (pytest.FixtureRequest): Carries the backend.
        project (Path): The project root, holding the SQLite file.

    Yields:
        str: An async SQLAlchemy URL.
    """
    if request.param == "sqlite":
        yield f"sqlite+aiosqlite:///{project / 'app.db'}"
    else:
        yield request.getfixturevalue("postgres_url")


def _run(url: str, statement: str) -> list[tuple[object, ...]]:
    """Run one statement and commit it.

    Args:
        url (str): The database URL.
        statement (str): The SQL.

    Returns:
        list[tuple[object, ...]]: The rows, empty when it returns none.
    """

    async def execute() -> list[tuple[object, ...]]:
        """Open an engine for this statement only.

        Returns:
            list[tuple[object, ...]]: The rows.
        """
        engine = create_async_engine(url)
        try:
            async with engine.begin() as connection:
                result = await connection.execute(sa.text(statement))
                return [tuple(row) for row in result] if result.returns_rows else []
        finally:
            await engine.dispose()

    return asyncio.run(execute())


def _column_type(url: str) -> str:
    """Return the database type of ``invites.roles``.

    Args:
        url (str): The database URL.

    Returns:
        str: The type name, lowercased.
    """
    if url.startswith("sqlite"):
        query = "SELECT type FROM pragma_table_info('invites') WHERE name = 'roles'"
    else:
        query = (
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = 'invites' AND column_name = 'roles'"
        )
    ((name,),) = _run(url, query)
    return str(name).lower()


def test_new_table_round_trips_with_no_drift(project: Path, url: str) -> None:
    """The generated file runs as written, and ``check`` finds nothing left."""
    _write(project, ROLES)
    source = _revision(project, url, "create")
    assert source.count(RENDERED) == 2
    assert "from sqlalchemy.dialects import postgresql" in source
    assert "tempest_fastapi_sdk" not in source
    _ok(_alembic(project, url, "upgrade", "head"))
    _ok(_alembic(project, url, "check"))
    assert _column_type(url) == ("json" if url.startswith("sqlite") else "jsonb")
    _ok(_alembic(project, url, "downgrade", "base"))
    _ok(_alembic(project, url, "upgrade", "head"))
    models = project / "envmodels" / "__init__.py"
    grown = models.read_text(encoding="utf-8").replace(
        '    VIEWER = "viewer"\n', '    VIEWER = "viewer"\n    OWNER = "owner"\n'
    )
    models.write_text(grown, encoding="utf-8")
    _ok(_alembic(project, url, "check"))


def test_column_added_to_a_table_with_rows(project: Path, url: str) -> None:
    """``server_default="[]"`` fills the old row and is not reported as drift."""
    _revision(project, url, "create")
    _ok(_alembic(project, url, "upgrade", "head"))
    _run(url, INSERT.format(columns="", values=""))
    _write(project, ROLES_WITH_SERVER_DEFAULT)
    assert RENDERED in _revision(project, url, "grow")
    _ok(_alembic(project, url, "upgrade", "head"))
    _ok(_alembic(project, url, "check"))
    ((stored,),) = _run(url, "SELECT CAST(roles AS TEXT) FROM invites")
    assert stored == "[]"
    _ok(_alembic(project, url, "downgrade", "-1"))
    _ok(_alembic(project, url, "upgrade", "head"))


def test_replacing_a_hand_written_json_column(project: Path, url: str) -> None:
    """A ``json`` column becomes ``jsonb`` with its rows, and SQLite is as is."""
    _write(project, HAND_WRITTEN)
    _revision(project, url, "create")
    _ok(_alembic(project, url, "upgrade", "head"))
    _run(url, INSERT.format(columns=", roles", values=""", '["admin"]'"""))
    _write(project, ROLES.splitlines(keepends=True)[0])
    if url.startswith("sqlite"):
        _ok(_alembic(project, url, "check"))
        return
    assert _column_type(url) == "json"
    assert "alter_column" in _revision(project, url, "swap")
    _ok(_alembic(project, url, "upgrade", "head"))
    _ok(_alembic(project, url, "check"))
    assert _column_type(url) == "jsonb"
    ((stored,),) = _run(url, "SELECT CAST(roles AS TEXT) FROM invites")
    assert stored == '["admin"]'
    _ok(_alembic(project, url, "downgrade", "-1"))
    assert _column_type(url) == "json"

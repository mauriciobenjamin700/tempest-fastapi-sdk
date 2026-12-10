"""Models, runner and helpers shared by the ``tempest user`` test modules."""

from __future__ import annotations

import sys
import types
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import Integer, String, func, insert, select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Mapped, mapped_column
from typer.testing import CliRunner

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.cli.main import app
from tempest_fastapi_sdk.core import BaseStrEnum
from tempest_fastapi_sdk.db import BaseUserModel, make_user_refresh_token_model

runner = CliRunner()


class _CLIUserModel(BaseUserModel):
    """Concrete UserModel discoverable as ``cli_user_model:_CLIUserModel``."""

    __tablename__ = "cli_users"


class _CLILocale(BaseStrEnum):
    """Locale choices for the extended model below."""

    PT_BR = "pt-BR"
    EN_US = "en-US"


class _CLIRichUserModel(BaseUserModel):
    """UserModel that adds columns of its own, like a real service does.

    ``display_name`` is the shape from the issue: ``NOT NULL`` with no
    default, so nothing but an explicit value can seed the row.
    """

    __tablename__ = "cli_rich_users"

    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    seat_count: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    locale: Mapped[_CLILocale | None] = mapped_column(nullable=True, default=None)
    avatar_color: Mapped[str] = mapped_column(
        String(16), nullable=False, default="#7dd3fc"
    )


_CLIRefreshTokenModel = make_user_refresh_token_model(
    user_table="cli_users",
    tablename="cli_user_refresh_tokens",
    class_name="_CLIRefreshTokenModel",
)
"""Concrete refresh-token table for the ``set-password`` revocation tests."""


# Make the models importable via the dotted spec used by the tests.
_module = types.ModuleType("cli_user_model")


_module._CLIUserModel = _CLIUserModel  # type: ignore[attr-defined]


_module._CLIRichUserModel = _CLIRichUserModel  # type: ignore[attr-defined]


_module._CLIRefreshTokenModel = _CLIRefreshTokenModel  # type: ignore[attr-defined]


sys.modules["cli_user_model"] = _module


def make_project_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Create a fresh on-disk SQLite schema and point the CLI at it.

    The body of every ``project_db`` fixture of the ``tempest user`` test
    modules: it changes into ``tmp_path``, sets ``DATABASE_URL`` and creates
    every table registered on :class:`BaseModel`.

    Args:
        tmp_path (Path): The test's temporary directory.
        monkeypatch (pytest.MonkeyPatch): Used for ``chdir`` and the env var.

    Returns:
        str: The ``sqlite+aiosqlite`` URL of the new database.
    """
    monkeypatch.chdir(tmp_path)
    db_path = tmp_path / "app.db"
    url = f"sqlite+aiosqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", url)

    import asyncio

    async def _create_schema() -> None:
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.run_sync(BaseModel.metadata.create_all)
        await engine.dispose()

    asyncio.run(_create_schema())
    return url


def _seed_settings_module(
    target: Path,
    database_url: str,
    *,
    min_length: int | None = None,
) -> None:
    """Write a minimal ``src/core/settings.py`` for resolver tests.

    Args:
        target (Path): The fake project root.
        database_url (str): Value for the ``DATABASE_URL`` attribute.
        min_length (int | None): When given, the module also carries the
            three ``AUTH_PASSWORD_*`` fields, so the CLI reads a real
            policy instead of falling back to the defaults.
    """
    (target / "src" / "core").mkdir(parents=True, exist_ok=True)
    (target / "src" / "core" / "__init__.py").write_text("", encoding="utf-8")
    (target / "src" / "__init__.py").write_text("", encoding="utf-8")
    fields = [f'DATABASE_URL="{database_url}"']
    if min_length is not None:
        fields += [
            f"AUTH_PASSWORD_MIN_LENGTH={min_length}",
            "AUTH_PASSWORD_MAX_BYTES=72",
            "AUTH_PASSWORD_REQUIRE_COMPLEXITY=False",
        ]
    (target / "src" / "core" / "settings.py").write_text(
        "from types import SimpleNamespace\n"
        f"settings = SimpleNamespace({', '.join(fields)})\n",
        encoding="utf-8",
    )


def _read_hash(database_url: str, email: str) -> str:
    """Return the stored ``hashed_password`` of one user, by email."""
    import asyncio

    async def _fetch() -> str:
        engine = create_async_engine(database_url)
        try:
            async with engine.connect() as conn:
                result = await conn.execute(
                    select(_CLIUserModel.hashed_password).where(
                        _CLIUserModel.email == email,
                    ),
                )
                return str(result.scalar_one())
        finally:
            await engine.dispose()

    return asyncio.run(_fetch())


def _seed_refresh_tokens(
    database_url: str,
    email: str,
    *,
    active: int,
    revoked: int = 0,
) -> None:
    """Insert refresh-token rows for one user — some already revoked.

    The revoked ones exist so the count the CLI prints can be shown to
    be the number of sessions this run actually killed, not the number
    of rows the user owns.
    """
    import asyncio

    async def _insert() -> None:
        engine = create_async_engine(database_url)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(BaseModel.metadata.create_all)
                user_id = (
                    await conn.execute(
                        select(_CLIUserModel.id).where(
                            _CLIUserModel.email == email,
                        ),
                    )
                ).scalar_one()
                expires = datetime(2099, 1, 1, tzinfo=UTC)
                rows = [
                    {
                        "user_id": user_id,
                        "token_hash": f"hash-active-{index}",
                        "family_id": uuid4(),
                        "expires_at": expires,
                        "used_at": None,
                        "revoked_at": None,
                    }
                    for index in range(active)
                ]
                rows += [
                    {
                        "user_id": user_id,
                        "token_hash": f"hash-revoked-{index}",
                        "family_id": uuid4(),
                        "expires_at": expires,
                        "used_at": None,
                        "revoked_at": datetime(2020, 1, 1, tzinfo=UTC),
                    }
                    for index in range(revoked)
                ]
                await conn.execute(insert(_CLIRefreshTokenModel), rows)
        finally:
            await engine.dispose()

    asyncio.run(_insert())


def _count_active_refresh_tokens(database_url: str) -> int:
    """Return how many refresh-token rows still have ``revoked_at IS NULL``."""
    import asyncio

    async def _count() -> int:
        engine = create_async_engine(database_url)
        try:
            async with engine.connect() as conn:
                result = await conn.execute(
                    select(func.count())
                    .select_from(_CLIRefreshTokenModel)
                    .where(_CLIRefreshTokenModel.revoked_at.is_(None)),
                )
                return int(result.scalar_one())
        finally:
            await engine.dispose()

    return asyncio.run(_count())


def _forget_project_modules() -> None:
    """Drop the fake project packages so the next test re-imports its own.

    Both code roots are dropped: a test parametrised over ``app`` that ran
    after another file left ``app.core.settings`` in ``sys.modules`` read
    that file's settings instead of its own, which only surfaced when
    xdist put the two on the same worker.
    """
    for name in list(sys.modules):
        if name in {"src", "app"} or name.startswith(("src.", "app.")):
            del sys.modules[name]


def _seed_models_module(target: Path) -> None:
    """Write a ``src/db/models.py`` under the scaffolded names.

    Re-exports the test models rather than declaring new ones: a second
    concrete table on the same ``BaseModel.metadata`` would collide, and
    what is under test is the dotted path the CLI falls back to, not the
    mapping behind it.
    """
    (target / "src" / "db").mkdir(parents=True, exist_ok=True)
    (target / "src" / "__init__.py").write_text("", encoding="utf-8")
    (target / "src" / "db" / "__init__.py").write_text("", encoding="utf-8")
    (target / "src" / "db" / "models.py").write_text(
        "from cli_user_model import _CLIUserModel as UserModel\n"
        "from cli_user_model import (\n"
        "    _CLIRefreshTokenModel as UserRefreshTokenModel,\n"
        ")\n",
        encoding="utf-8",
    )
    _forget_project_modules()


def _create_user(database_url: str, email: str) -> None:
    """Create one regular user through the CLI.

    Args:
        database_url (str): Unused, kept so the call site reads as a
            step in the same fixture-driven flow as its neighbours.
        email (str): Email of the user to create.
    """
    result = runner.invoke(
        app,
        [
            "user",
            "create",
            "--email",
            email,
            "--password",
            "strong-pass-12",
            "--no-admin",
            "--model",
            "cli_user_model:_CLIUserModel",
        ],
    )
    assert result.exit_code == 0, result.stdout + result.stderr

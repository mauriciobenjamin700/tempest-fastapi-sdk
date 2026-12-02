"""Tests for ``tempest user`` commands."""

from __future__ import annotations

import sys
import types
from collections.abc import Iterator
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import ClassVar
from uuid import UUID, uuid4

import pytest
from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    Integer,
    Numeric,
    String,
    Time,
    Uuid,
    func,
    insert,
    select,
)
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Mapped, mapped_column
from typer.testing import CliRunner

from tempest_fastapi_sdk import (
    BaseModel,
    BaseStrEnum,
    BaseUserModel,
    PasswordUtils,
    make_user_refresh_token_model,
)
from tempest_fastapi_sdk.cli.main import app
from tempest_fastapi_sdk.db.enums import TempestEnum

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


@pytest.fixture
def project_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolated_project_imports: None,
) -> Iterator[str]:
    """Fresh on-disk SQLite + the URL pointing at it."""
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
    yield url


class TestUserCreate:
    def test_create_regular_user(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "ana@example.com",
                "--password",
                "secret-pass-12",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "Created user: ana@example.com" in result.stdout

    def test_create_admin(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "admin@example.com",
                "--password",
                "another-pass-12",
                "--admin",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0
        assert "Created admin: admin@example.com" in result.stdout

    @pytest.mark.parametrize(("password", "code"), [("eight-ch", 0), ("seven-c", 2)])
    def test_default_floor_is_eight_characters(
        self, project_db: str, password: str, code: int
    ) -> None:
        """Cenário: projeto sem ``AUTH_PASSWORD_*``, senha de 8 e de 7 caracteres.

        Esperado: o CLI aplica o default do ``PasswordPolicy`` — 8 passa, 7
        sai com 2 dizendo ``at least 8``.
        """
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                f"len{len(password)}@example.com",
                "--password",
                password,
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == code, result.stdout + result.stderr
        if code:
            assert "at least 8" in (result.stdout + result.stderr)

    def test_short_password_rejected(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "x@y",
                "--password",
                "short",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 2
        assert "at least 8" in (result.stdout + result.stderr)

    def test_invalid_model_spec_rejected(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "x@y",
                "--password",
                "good-pass-12",
                "--model",
                "no_module:Missing",
            ],
        )
        assert result.exit_code == 2
        assert "cannot import" in (result.stdout + result.stderr)

    def test_model_must_be_baseusermodel_subclass(
        self,
        project_db: str,
    ) -> None:
        # Inject a class that is NOT a BaseUserModel subclass.
        rogue = types.ModuleType("rogue_module")

        class Rogue:
            pass

        rogue.Rogue = Rogue  # type: ignore[attr-defined]
        sys.modules["rogue_module"] = rogue

        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "x@y",
                "--password",
                "good-pass-12",
                "--model",
                "rogue_module:Rogue",
            ],
        )
        assert result.exit_code == 2
        assert "BaseUserModel subclass" in (result.stdout + result.stderr)


class TestCoerceColumnValue:
    """The type table behind ``--set``, exercised one column type at a time."""

    @pytest.mark.parametrize(
        ("column_type", "raw", "expected"),
        [
            (String(8), "Ana", "Ana"),
            (Integer(), "3", 3),
            (Float(), "1.5", 1.5),
            (Numeric(), "9.99", Decimal("9.99")),
            (Boolean(), "yes", True),
            (Boolean(), "off", False),
            (Uuid(), "d3b07384-d9a0-4f1e-9f0a-2c1b6a5e7c11", None),
            (Date(), "2026-08-18", date(2026, 8, 18)),
            (Time(), "07:30:00", time(7, 30)),
            (DateTime(), "2026-08-18T07:30:00", datetime(2026, 8, 18, 7, 30)),
            (JSON(), '{"a": 1}', {"a": 1}),
            (TempestEnum(_CLILocale), "pt-BR", _CLILocale.PT_BR),
            (TempestEnum(_CLILocale), "EN_US", _CLILocale.EN_US),
        ],
    )
    def test_converts_to_the_column_type(
        self,
        column_type: object,
        raw: str,
        expected: object,
    ) -> None:
        from sqlalchemy import Column

        from tempest_fastapi_sdk.cli.user import _coerce_column_value

        value = _coerce_column_value(Column("c", column_type), raw)
        if expected is None:
            assert value == UUID(raw)
            return
        assert value == expected

    @pytest.mark.parametrize(
        ("column_type", "raw"),
        [
            (Integer(), "three"),
            (Boolean(), "maybe"),
            (Uuid(), "not-a-uuid"),
            (Date(), "18/08/2026"),
            (JSON(), "{not json}"),
            (TempestEnum(_CLILocale), "fr-FR"),
        ],
    )
    def test_rejects_a_value_the_type_cannot_hold(
        self,
        column_type: object,
        raw: str,
    ) -> None:
        from sqlalchemy import Column

        from tempest_fastapi_sdk.cli.user import _coerce_column_value

        with pytest.raises(ValueError):
            _coerce_column_value(Column("c", column_type), raw)


class TestUserCreateConflict:
    def test_duplicate_email_reports_the_database_message(
        self,
        project_db: str,
    ) -> None:
        """A rejected insert prints the reason, not a traceback."""
        args = [
            "user",
            "create",
            "--email",
            "ana@example.com",
            "--password",
            "secret-pass-12",
            "--no-admin",
            "--model",
            "cli_user_model:_CLIUserModel",
        ]
        first = runner.invoke(app, args)
        assert first.exit_code == 0, first.stdout + first.stderr
        second = runner.invoke(app, args)
        output = second.stdout + second.stderr
        assert second.exit_code == 1, output
        assert "error: could not insert user" in output
        assert "UNIQUE constraint failed" in output


class TestUserCreateExtraColumns:
    """``create`` must seed a UserModel that adds its own columns.

    Before ``--set``, the insert went out with ``NULL`` in every column
    the SDK does not know about, and the database rejected it -- the CLI
    exists to avoid exactly that hand-written SQL.
    """

    _RICH: ClassVar[list[str]] = ["--model", "cli_user_model:_CLIRichUserModel"]

    def _read_row(self, url: str, email: str) -> tuple[str, int | None, str, str]:
        """Return the seeded row's own columns, read back from the DB.

        Args:
            url (str): The database URL.
            email (str): Email of the row to read.

        Returns:
            tuple[str, int | None, str, str]: ``display_name``,
            ``seat_count``, ``avatar_color`` and ``locale`` as stored.
        """
        import asyncio

        from sqlalchemy import select
        from sqlalchemy.ext.asyncio import async_sessionmaker

        async def _read() -> tuple[str, int | None, str, str]:
            engine = create_async_engine(url)
            maker = async_sessionmaker(engine, expire_on_commit=False)
            async with maker() as session:
                result = await session.execute(
                    select(_CLIRichUserModel).where(
                        _CLIRichUserModel.email == email,
                    )
                )
                row = result.scalar_one()
                values = (
                    row.display_name,
                    row.seat_count,
                    row.avatar_color,
                    str(row.locale),
                )
            await engine.dispose()
            return values

        return asyncio.run(_read())

    def test_missing_required_column_is_a_named_error(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "novato@example.com",
                "--password",
                "secret-pass-12",
                "--no-admin",
                *self._RICH,
            ],
        )
        output = result.stdout + result.stderr
        assert result.exit_code == 2, output
        assert "requires a value for: display_name" in output
        assert "--set <column>=<value>" in output

    def test_set_fills_the_extra_columns(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "ana@example.com",
                "--password",
                "secret-pass-12",
                "--no-admin",
                "--set",
                "display_name=Ana",
                "--set",
                "seat_count=3",
                "--set",
                "locale=pt-BR",
                *self._RICH,
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "Created user: ana@example.com" in result.stdout
        display_name, seat_count, avatar_color, locale = self._read_row(
            project_db, "ana@example.com"
        )
        assert display_name == "Ana"
        assert seat_count == 3
        assert avatar_color == "#7dd3fc"
        assert locale == "pt-BR"

    def test_unknown_column_lists_the_accepted_ones(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "ana@example.com",
                "--password",
                "secret-pass-12",
                "--no-admin",
                "--set",
                "display_nam=Ana",
                *self._RICH,
            ],
        )
        output = result.stdout + result.stderr
        assert result.exit_code == 2, output
        assert "has no column 'display_nam'" in output
        assert "display_name" in output
        assert "hashed_password" not in output

    def test_column_owned_by_a_flag_is_refused(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "ana@example.com",
                "--password",
                "secret-pass-12",
                "--no-admin",
                "--set",
                "email=other@example.com",
                "--set",
                "display_name=Ana",
                *self._RICH,
            ],
        )
        output = result.stdout + result.stderr
        assert result.exit_code == 2, output
        assert "use --email instead" in output

    def test_malformed_pair_is_rejected(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "ana@example.com",
                "--password",
                "secret-pass-12",
                "--no-admin",
                "--set",
                "display_name",
                *self._RICH,
            ],
        )
        output = result.stdout + result.stderr
        assert result.exit_code == 2, output
        assert "--set expects 'column=value'" in output

    def test_value_rejected_by_the_column_type(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "ana@example.com",
                "--password",
                "secret-pass-12",
                "--no-admin",
                "--set",
                "display_name=Ana",
                "--set",
                "seat_count=three",
                *self._RICH,
            ],
        )
        output = result.stdout + result.stderr
        assert result.exit_code == 2, output
        assert "--set seat_count='three'" in output

    def test_unknown_enum_value_lists_the_members(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "ana@example.com",
                "--password",
                "secret-pass-12",
                "--no-admin",
                "--set",
                "display_name=Ana",
                "--set",
                "locale=fr-FR",
                *self._RICH,
            ],
        )
        output = result.stdout + result.stderr
        assert result.exit_code == 2, output
        assert "expected one of pt-BR, en-US" in output

    def test_prompts_for_missing_columns_when_interactive(
        self,
        project_db: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import tempest_fastapi_sdk.cli.user as user_mod

        monkeypatch.setattr(user_mod, "_stdin_is_interactive", lambda: True)
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "boss@example.com",
                "--password",
                "secret-pass-12",
                "--no-admin",
                *self._RICH,
            ],
            input="Boss Person\n",
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "display_name" in result.stdout
        display_name, _seat, _color, _locale = self._read_row(
            project_db, "boss@example.com"
        )
        assert display_name == "Boss Person"

    def test_blank_answer_to_a_required_column_fails(
        self,
        project_db: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A whitespace-only answer is not a value.

        Click re-prompts on an empty line, so the case that reaches the
        CLI is an answer that only looks filled.
        """
        import tempest_fastapi_sdk.cli.user as user_mod

        monkeypatch.setattr(user_mod, "_stdin_is_interactive", lambda: True)
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "boss@example.com",
                "--password",
                "secret-pass-12",
                "--no-admin",
                *self._RICH,
            ],
            input="   \n",
        )
        output = result.stdout + result.stderr
        assert result.exit_code == 2, output
        assert "display_name is required" in output

    def test_plain_user_model_needs_no_set(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "plain@example.com",
                "--password",
                "secret-pass-12",
                "--no-admin",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr


class TestUserCreateAdminPrompt:
    def _create_no_flag(self, with_input: str | None) -> object:
        return runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "ana@example.com",
                "--password",
                "secret-pass-12",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
            input=with_input,
        )

    def test_non_interactive_defaults_to_regular(self, project_db: str) -> None:
        # CliRunner stdin is not a tty -> no prompt, defaults to non-admin.
        result = self._create_no_flag(None)
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "Created user: ana@example.com" in result.stdout

    def test_prompts_when_interactive(
        self,
        project_db: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import tempest_fastapi_sdk.cli.user as user_mod

        monkeypatch.setattr(user_mod, "_stdin_is_interactive", lambda: True)
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "boss@example.com",
                "--password",
                "secret-pass-12",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
            input="y\n",
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "administrator" in result.stdout
        assert "Created admin: boss@example.com" in result.stdout

    def test_no_admin_flag_skips_prompt(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "ana@example.com",
                "--password",
                "secret-pass-12",
                "--no-admin",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0
        assert "Created user: ana@example.com" in result.stdout


class TestUserPromoteRevoke:
    def _create(self, email: str, *, admin: bool) -> None:
        args = [
            "user",
            "create",
            "--email",
            email,
            "--password",
            "secret-pass-12",
            "--model",
            "cli_user_model:_CLIUserModel",
        ]
        args.append("--admin" if admin else "--no-admin")
        runner.invoke(app, args)

    def test_promote_existing_user(self, project_db: str) -> None:
        self._create("ana@example.com", admin=False)
        result = runner.invoke(
            app,
            [
                "user",
                "promote",
                "--email",
                "ana@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "Promoted ana@example.com" in result.stdout
        listed = runner.invoke(
            app,
            ["user", "list", "--admin", "--model", "cli_user_model:_CLIUserModel"],
        )
        assert "ana@example.com" in listed.stdout

    def test_revoke_existing_admin(self, project_db: str) -> None:
        self._create("admin@example.com", admin=True)
        result = runner.invoke(
            app,
            [
                "user",
                "revoke",
                "--email",
                "admin@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0
        assert "Revoked admin from admin@example.com" in result.stdout
        listed = runner.invoke(
            app,
            ["user", "list", "--admin", "--model", "cli_user_model:_CLIUserModel"],
        )
        assert "admin@example.com" not in listed.stdout

    def test_promote_unknown_email_exits_1(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "promote",
                "--email",
                "ghost@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 1
        assert "no user found" in (result.stdout + result.stderr)

    def test_promote_is_case_insensitive(self, project_db: str) -> None:
        self._create("mixed@example.com", admin=False)
        result = runner.invoke(
            app,
            [
                "user",
                "promote",
                "--email",
                "MIXED@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0


class TestUserList:
    def test_list_empty(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            ["user", "list", "--model", "cli_user_model:_CLIUserModel"],
        )
        assert result.exit_code == 0
        assert "(no users)" in result.stdout

    def test_list_after_create(self, project_db: str) -> None:
        runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "ana@example.com",
                "--password",
                "good-pass-12",
                "--admin",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        result = runner.invoke(
            app,
            ["user", "list", "--model", "cli_user_model:_CLIUserModel"],
        )
        assert result.exit_code == 0
        assert "ana@example.com" in result.stdout
        assert "+admin" in result.stdout

    def test_list_admin_only(self, project_db: str) -> None:
        # Create one regular + one admin.
        for email, admin_flag in [
            ("ana@example.com", []),
            ("admin@example.com", ["--admin"]),
        ]:
            runner.invoke(
                app,
                [
                    "user",
                    "create",
                    "--email",
                    email,
                    "--password",
                    "good-pass-12",
                    *admin_flag,
                    "--model",
                    "cli_user_model:_CLIUserModel",
                ],
            )
        result = runner.invoke(
            app,
            [
                "user",
                "list",
                "--admin",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0
        assert "admin@example.com" in result.stdout
        assert "ana@example.com" not in result.stdout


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


class TestUserSetPassword:
    """``tempest user set-password`` — the operator-side reset."""

    def _create(self, email: str, password: str = "secret-pass-12") -> None:
        runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                email,
                "--password",
                password,
                "--no-admin",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )

    def test_replaces_the_stored_hash(self, project_db: str) -> None:
        self._create("ana@example.com")
        before = _read_hash(project_db, "ana@example.com")
        result = runner.invoke(
            app,
            [
                "user",
                "set-password",
                "--email",
                "ana@example.com",
                "--password",
                "brand-new-pass-42",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "Password updated for ana@example.com" in result.stdout
        after = _read_hash(project_db, "ana@example.com")
        assert after != before
        utils = PasswordUtils()
        assert utils.verify("brand-new-pass-42", after)
        assert not utils.verify("secret-pass-12", after)

    def test_unknown_email_exits_1(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "set-password",
                "--email",
                "ghost@example.com",
                "--password",
                "brand-new-pass-42",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 1
        assert "no user found" in (result.stdout + result.stderr)

    def test_is_case_insensitive(self, project_db: str) -> None:
        self._create("mixed@example.com")
        result = runner.invoke(
            app,
            [
                "user",
                "set-password",
                "--email",
                "MIXED@example.com",
                "--password",
                "brand-new-pass-42",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert PasswordUtils().verify(
            "brand-new-pass-42",
            _read_hash(project_db, "mixed@example.com"),
        )

    def test_short_password_rejected_before_touching_the_row(
        self,
        project_db: str,
    ) -> None:
        self._create("ana@example.com")
        before = _read_hash(project_db, "ana@example.com")
        result = runner.invoke(
            app,
            [
                "user",
                "set-password",
                "--email",
                "ana@example.com",
                "--password",
                "short",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 2
        assert "at least 8" in (result.stdout + result.stderr)
        assert _read_hash(project_db, "ana@example.com") == before

    def test_project_without_the_table_says_nothing_was_revoked(
        self,
        project_db: str,
    ) -> None:
        """No ``src.db.models`` to fall back to — and the run says so."""
        self._create("ana@example.com")
        result = runner.invoke(
            app,
            [
                "user",
                "set-password",
                "--email",
                "ana@example.com",
                "--password",
                "brand-new-pass-42",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "no refresh-token model at" in (result.stdout + result.stderr)

    def test_scaffolded_table_is_found_without_the_flag(
        self,
        project_db: str,
        tmp_path: Path,
    ) -> None:
        """Revoking is the default: the conventional path is tried first."""
        self._create("ana@example.com")
        _seed_refresh_tokens(project_db, "ana@example.com", active=2)
        _seed_models_module(tmp_path)
        result = runner.invoke(
            app,
            [
                "user",
                "set-password",
                "--email",
                "ana@example.com",
                "--password",
                "brand-new-pass-42",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        _forget_project_modules()
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "Revoked 2 active refresh token(s)." in result.stdout
        assert _count_active_refresh_tokens(project_db) == 0

    def test_keep_sessions_opts_out_loudly(
        self,
        project_db: str,
        tmp_path: Path,
    ) -> None:
        self._create("ana@example.com")
        _seed_refresh_tokens(project_db, "ana@example.com", active=2)
        _seed_models_module(tmp_path)
        result = runner.invoke(
            app,
            [
                "user",
                "set-password",
                "--email",
                "ana@example.com",
                "--password",
                "brand-new-pass-42",
                "--keep-sessions",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        _forget_project_modules()
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "--keep-sessions given" in (result.stdout + result.stderr)
        assert _count_active_refresh_tokens(project_db) == 2

    def test_keep_sessions_with_an_explicit_model_is_refused(
        self,
        project_db: str,
    ) -> None:
        self._create("ana@example.com")
        result = runner.invoke(
            app,
            [
                "user",
                "set-password",
                "--email",
                "ana@example.com",
                "--password",
                "brand-new-pass-42",
                "--keep-sessions",
                "--model",
                "cli_user_model:_CLIUserModel",
                "--refresh-token-model",
                "cli_user_model:_CLIRefreshTokenModel",
            ],
        )
        assert result.exit_code == 2
        assert "contradict" in (result.stdout + result.stderr)

    def test_revokes_only_the_still_active_refresh_tokens(
        self,
        project_db: str,
    ) -> None:
        self._create("ana@example.com")
        _seed_refresh_tokens(project_db, "ana@example.com", active=2, revoked=1)
        assert _count_active_refresh_tokens(project_db) == 2
        result = runner.invoke(
            app,
            [
                "user",
                "set-password",
                "--email",
                "ana@example.com",
                "--password",
                "brand-new-pass-42",
                "--model",
                "cli_user_model:_CLIUserModel",
                "--refresh-token-model",
                "cli_user_model:_CLIRefreshTokenModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "Revoked 2 active refresh token(s)." in result.stdout
        assert "existing sessions were left alone" not in (
            result.stdout + result.stderr
        )
        assert _count_active_refresh_tokens(project_db) == 0

    def test_second_run_revokes_nothing(self, project_db: str) -> None:
        self._create("ana@example.com")
        _seed_refresh_tokens(project_db, "ana@example.com", active=2)
        args = [
            "user",
            "set-password",
            "--email",
            "ana@example.com",
            "--password",
            "brand-new-pass-42",
            "--model",
            "cli_user_model:_CLIUserModel",
            "--refresh-token-model",
            "cli_user_model:_CLIRefreshTokenModel",
        ]
        runner.invoke(app, args)
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "Revoked 0 active refresh token(s)." in result.stdout

    def test_refresh_token_model_must_be_the_right_base(
        self,
        project_db: str,
    ) -> None:
        self._create("ana@example.com")
        result = runner.invoke(
            app,
            [
                "user",
                "set-password",
                "--email",
                "ana@example.com",
                "--password",
                "brand-new-pass-42",
                "--model",
                "cli_user_model:_CLIUserModel",
                "--refresh-token-model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 2
        assert "BaseUserRefreshTokenModel subclass" in (result.stdout + result.stderr)


class TestPasswordPolicy:
    """The floor both ``create`` and ``set-password`` enforce."""

    def test_over_72_bytes_is_a_message_not_a_traceback(
        self,
        project_db: str,
    ) -> None:
        """bcrypt refuses over 72 UTF-8 bytes; the CLI must say so first.

        Before the policy check ran, ``PasswordUtils.hash`` raised
        ``ValueError('password cannot be longer than 72 bytes, ...')``
        straight out of the command.
        """
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "long@example.com",
                "--password",
                "a" * 80,
                "--no-admin",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 2
        assert result.exception is None or isinstance(
            result.exception,
            SystemExit,
        )
        assert "at most 72 bytes" in (result.stdout + result.stderr)

    def test_multibyte_password_is_measured_in_bytes(
        self,
        project_db: str,
    ) -> None:
        """40 accented characters are 80 UTF-8 bytes — the unit bcrypt counts."""
        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "accented@example.com",
                "--password",
                "á" * 40,
                "--no-admin",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 2
        assert "at most 72 bytes" in (result.stdout + result.stderr)

    def test_project_settings_raise_the_floor(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        isolated_project_imports: None,
    ) -> None:
        """``AUTH_PASSWORD_MIN_LENGTH`` from the project wins over the default."""
        import asyncio

        monkeypatch.chdir(tmp_path)
        url = f"sqlite+aiosqlite:///{tmp_path / 'app.db'}"
        monkeypatch.setenv("DATABASE_URL", url)

        async def _create_schema() -> None:
            engine = create_async_engine(url)
            async with engine.begin() as conn:
                await conn.run_sync(BaseModel.metadata.create_all)
            await engine.dispose()

        asyncio.run(_create_schema())
        _seed_settings_module(tmp_path, url, min_length=20)
        _forget_project_modules()

        result = runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                "ana@example.com",
                "--password",
                "sixteen-chars-ok",
                "--no-admin",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        _forget_project_modules()
        assert result.exit_code == 2
        assert "at least 20" in (result.stdout + result.stderr)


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


class TestUserShow:
    def test_prints_every_mapped_column(self, project_db: str) -> None:
        _create_user(project_db, "ana@example.com")
        result = runner.invoke(
            app,
            [
                "user",
                "show",
                "--email",
                "ana@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "ana@example.com" in result.stdout
        assert "is_admin" in result.stdout
        assert "created_at" in result.stdout

    def test_hash_is_redacted(self, project_db: str) -> None:
        """A credential in terminal scrollback is a leak the command can avoid."""
        _create_user(project_db, "ana@example.com")
        stored = _read_hash(project_db, "ana@example.com")
        result = runner.invoke(
            app,
            [
                "user",
                "show",
                "--email",
                "ana@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert "(redacted)" in result.stdout
        assert stored not in result.stdout

    def test_json_output(self, project_db: str) -> None:
        import json

        _create_user(project_db, "ana@example.com")
        result = runner.invoke(
            app,
            [
                "user",
                "show",
                "--email",
                "ana@example.com",
                "--json",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        payload = json.loads(result.stdout)
        assert payload["email"] == "ana@example.com"
        assert payload["hashed_password"] == "(redacted)"

    def test_unknown_email_exits_one(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "show",
                "--email",
                "nobody@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 1
        assert "no user found" in result.stderr


class TestUserActivateDeactivate:
    def test_deactivate_flips_the_flag(self, project_db: str) -> None:
        _create_user(project_db, "ana@example.com")
        result = runner.invoke(
            app,
            [
                "user",
                "deactivate",
                "--email",
                "ana@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
                "--refresh-token-model",
                "cli_user_model:_CLIRefreshTokenModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr

        listing = runner.invoke(
            app,
            ["user", "list", "--model", "cli_user_model:_CLIUserModel"],
        )
        assert "inactive" in listing.stdout

    def test_deactivate_revokes_sessions(self, project_db: str) -> None:
        """A live refresh token outlives the flag unless it is revoked too."""
        _create_user(project_db, "ana@example.com")
        _seed_refresh_tokens(project_db, "ana@example.com", active=2, revoked=1)

        result = runner.invoke(
            app,
            [
                "user",
                "deactivate",
                "--email",
                "ana@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
                "--refresh-token-model",
                "cli_user_model:_CLIRefreshTokenModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "Revoked 2 active refresh token(s)." in result.stdout
        assert _count_active_refresh_tokens(project_db) == 0

    def test_activate_restores_the_flag(self, project_db: str) -> None:
        _create_user(project_db, "ana@example.com")
        runner.invoke(
            app,
            [
                "user",
                "deactivate",
                "--email",
                "ana@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
                "--refresh-token-model",
                "cli_user_model:_CLIRefreshTokenModel",
            ],
        )
        result = runner.invoke(
            app,
            [
                "user",
                "activate",
                "--email",
                "ana@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "Activated" in result.stdout

    def test_unknown_email_exits_one(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "deactivate",
                "--email",
                "nobody@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
                "--refresh-token-model",
                "cli_user_model:_CLIRefreshTokenModel",
            ],
        )
        assert result.exit_code == 1


class TestUserDelete:
    def test_refuses_without_confirmation_off_a_tty(self, project_db: str) -> None:
        _create_user(project_db, "ana@example.com")
        result = runner.invoke(
            app,
            [
                "user",
                "delete",
                "--email",
                "ana@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 1
        assert "--yes" in result.stderr

        listing = runner.invoke(
            app,
            ["user", "list", "--model", "cli_user_model:_CLIUserModel"],
        )
        assert "ana@example.com" in listing.stdout

    def test_deletes_the_row(self, project_db: str) -> None:
        _create_user(project_db, "ana@example.com")
        result = runner.invoke(
            app,
            [
                "user",
                "delete",
                "--email",
                "ana@example.com",
                "--yes",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr

        listing = runner.invoke(
            app,
            ["user", "list", "--model", "cli_user_model:_CLIUserModel"],
        )
        assert "ana@example.com" not in listing.stdout

    def test_takes_the_refresh_tokens_with_it(self, project_db: str) -> None:
        """The scaffolded FK has no ON DELETE CASCADE, so the rows must go first."""
        _create_user(project_db, "ana@example.com")
        _seed_refresh_tokens(project_db, "ana@example.com", active=2)

        result = runner.invoke(
            app,
            [
                "user",
                "delete",
                "--email",
                "ana@example.com",
                "--yes",
                "--model",
                "cli_user_model:_CLIUserModel",
                "--refresh-token-model",
                "cli_user_model:_CLIRefreshTokenModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert _count_active_refresh_tokens(project_db) == 0

    def test_unknown_email_exits_one(self, project_db: str) -> None:
        result = runner.invoke(
            app,
            [
                "user",
                "delete",
                "--email",
                "nobody@example.com",
                "--yes",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 1


class TestUserSessions:
    def test_lists_the_tokens(self, project_db: str) -> None:
        _create_user(project_db, "ana@example.com")
        _seed_refresh_tokens(project_db, "ana@example.com", active=2, revoked=1)

        result = runner.invoke(
            app,
            [
                "user",
                "sessions",
                "--email",
                "ana@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
                "--refresh-token-model",
                "cli_user_model:_CLIRefreshTokenModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        rows = [line for line in result.stdout.splitlines()[1:] if line.strip()]
        assert len(rows) == 3
        assert sum(1 for row in rows if row.endswith("revoked")) == 1

    def test_no_session_is_not_an_error(self, project_db: str) -> None:
        """'Not logged in anywhere' is an answer, so it exits 0 with no rows."""
        _create_user(project_db, "ana@example.com")

        result = runner.invoke(
            app,
            [
                "user",
                "sessions",
                "--email",
                "ana@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
                "--refresh-token-model",
                "cli_user_model:_CLIRefreshTokenModel",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert [line for line in result.stdout.splitlines()[1:] if line.strip()] == []

    def test_revoke_counts_only_what_it_killed(self, project_db: str) -> None:
        _create_user(project_db, "ana@example.com")
        _seed_refresh_tokens(project_db, "ana@example.com", active=2, revoked=1)

        first = runner.invoke(
            app,
            [
                "user",
                "sessions",
                "--email",
                "ana@example.com",
                "--revoke",
                "--model",
                "cli_user_model:_CLIUserModel",
                "--refresh-token-model",
                "cli_user_model:_CLIRefreshTokenModel",
            ],
        )
        assert first.exit_code == 0, first.stdout + first.stderr
        assert "Revoked 2 active refresh token(s)." in first.stdout

        second = runner.invoke(
            app,
            [
                "user",
                "sessions",
                "--email",
                "ana@example.com",
                "--revoke",
                "--model",
                "cli_user_model:_CLIUserModel",
                "--refresh-token-model",
                "cli_user_model:_CLIRefreshTokenModel",
            ],
        )
        assert "Revoked 0 active refresh token(s)." in second.stdout

    def test_missing_token_model_exits_two(self, project_db: str) -> None:
        _forget_project_modules()
        _create_user(project_db, "ana@example.com")
        result = runner.invoke(
            app,
            [
                "user",
                "sessions",
                "--email",
                "ana@example.com",
                "--model",
                "cli_user_model:_CLIUserModel",
            ],
        )
        assert result.exit_code == 2
        assert "no refresh-token model" in result.stderr


class TestUserSettingsDiscovery:
    """#490: ``tempest user`` reads the settings shapes the SDK documents."""

    @pytest.fixture(autouse=True)
    def _isolate(self, isolated_project_imports: None) -> None:
        """Restore ``sys.path`` and drop project modules around each case.

        Args:
            isolated_project_imports (None): Shared CLI isolation fixture.
        """

    def _write_settings(
        self,
        root: Path,
        *,
        code_root: str = "src",
        factory: bool = True,
    ) -> None:
        package: Path = root / code_root / "core"
        package.mkdir(parents=True)
        (root / code_root / "__init__.py").write_text("", encoding="utf-8")
        (package / "__init__.py").write_text("", encoding="utf-8")
        if factory:
            (package / "settings.py").write_text(
                "from tempest_fastapi_sdk.settings import DatabaseSettings\n\n\n"
                "class Settings(DatabaseSettings):\n"
                "    pass\n\n\n"
                "def get_settings() -> Settings:\n"
                "    return Settings()\n",
                encoding="utf-8",
            )
        else:
            (package / "settings.py").write_text(
                "from types import SimpleNamespace\n"
                'settings = SimpleNamespace(DATABASE_URL="sqlite+aiosqlite:///./plain.db")\n',
                encoding="utf-8",
            )

    @pytest.mark.parametrize("code_root", ["src", "app"])
    def test_get_settings_factory_resolves(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        code_root: str,
    ) -> None:
        from tempest_fastapi_sdk.cli.user import _resolve_database_url

        self._write_settings(tmp_path, code_root=code_root)
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        _forget_project_modules()
        try:
            assert _resolve_database_url() == "sqlite+aiosqlite:///./app.db"
        finally:
            _forget_project_modules()

    def test_plain_settings_object_still_resolves(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A ``SimpleNamespace`` named ``settings`` predates the factory."""
        from tempest_fastapi_sdk.cli.user import _load_project_settings

        self._write_settings(tmp_path, factory=False)
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        _forget_project_modules()
        try:
            loaded = _load_project_settings()
        finally:
            _forget_project_modules()
        assert loaded is not None
        assert loaded.DATABASE_URL == "sqlite+aiosqlite:///./plain.db"

    def test_dotenv_is_read_without_a_usable_settings_file(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        package: Path = tmp_path / "src" / "core"
        package.mkdir(parents=True)
        (tmp_path / "src" / "__init__.py").write_text("", encoding="utf-8")
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "settings.py").write_text("VALUE = 1\n", encoding="utf-8")
        (tmp_path / ".env").write_text(
            f"DATABASE_URL=sqlite+aiosqlite:///{tmp_path / 'env.db'}\n",
            encoding="utf-8",
        )
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        _forget_project_modules()
        try:
            from tempest_fastapi_sdk.cli.user import _resolve_database_url

            assert (
                _resolve_database_url() == f"sqlite+aiosqlite:///{tmp_path / 'env.db'}"
            )
        finally:
            _forget_project_modules()

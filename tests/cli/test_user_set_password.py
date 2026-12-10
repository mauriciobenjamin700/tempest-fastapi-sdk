"""Tests for ``tempest user set-password`` and the password policy it applies."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.cli.main import app
from tempest_fastapi_sdk.utils import PasswordUtils
from tests.cli._user_cli_support import (
    _count_active_refresh_tokens,
    _forget_project_modules,
    _read_hash,
    _seed_models_module,
    _seed_refresh_tokens,
    _seed_settings_module,
    make_project_db,
    runner,
)


@pytest.fixture
def project_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolated_project_imports: None,
) -> str:
    """Fresh on-disk SQLite + the URL pointing at it."""
    return make_project_db(tmp_path, monkeypatch)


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

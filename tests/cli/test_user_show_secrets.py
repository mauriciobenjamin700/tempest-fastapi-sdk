"""``tempest user show`` never prints a declared secret column.

``hashed_password`` was the only redacted name, so a ``UserModel`` that
composes ``MFAMixin`` had its plaintext TOTP seed echoed to the terminal
(and to any CI log capturing it). Every name in
``BaseModel.get_secret_columns()`` is redacted now, in both output
formats.
"""

from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path
from typing import ClassVar

import pytest
from sqlalchemy import String, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk.cli.main import app
from tempest_fastapi_sdk.db import BaseUserModel, MFAMixin
from tests.cli._user_cli_support import make_project_db, runner

SEED: str = "SHOWDUMMYSEEDAAAAAAAAAAAAAAAAAAA"
API_KEY: str = "show-dummy-api-key-0001"
MODEL: str = "cli_show_secret_model:_CLIShowSecretUserModel"
EMAIL: str = "seeded@example.com"


class _CLIShowSecretUserModel(BaseUserModel, MFAMixin):
    """User table with the TOTP seed and one secret column of its own."""

    __tablename__ = "cli_show_secret_users"
    __secret_columns__: ClassVar[frozenset[str]] = frozenset({"api_key"})

    api_key: Mapped[str | None] = mapped_column(String(64), nullable=True)


_module = types.ModuleType("cli_show_secret_model")
_module._CLIShowSecretUserModel = _CLIShowSecretUserModel  # type: ignore[attr-defined]
sys.modules["cli_show_secret_model"] = _module


@pytest.fixture
def project_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolated_project_imports: None,
) -> str:
    """Fresh SQLite with one user holding a TOTP seed and an API key.

    Args:
        tmp_path (Path): Per-test directory, used as the project root.
        monkeypatch (pytest.MonkeyPatch): Environment patcher.
        isolated_project_imports (None): Keeps an earlier test's project
            off ``sys.path``.

    Returns:
        str: The database URL.
    """
    url = make_project_db(tmp_path, monkeypatch)
    created = runner.invoke(
        app,
        [
            "user",
            "create",
            "--email",
            EMAIL,
            "--password",
            "strong-pass-12",
            "--no-admin",
            "--model",
            MODEL,
        ],
    )
    assert created.exit_code == 0, created.stdout + created.stderr

    async def _seed() -> None:
        engine = create_async_engine(url)
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    update(_CLIShowSecretUserModel)
                    .where(_CLIShowSecretUserModel.email == EMAIL)
                    .values(totp_secret=SEED, api_key=API_KEY),
                )
        finally:
            await engine.dispose()

    asyncio.run(_seed())
    return url


class TestUserShowRedactsSecretColumns:
    def test_aligned_output_hides_every_secret_column(self, project_db: str) -> None:
        result = runner.invoke(
            app, ["user", "show", "--email", EMAIL, "--model", MODEL]
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert SEED not in result.stdout
        assert API_KEY not in result.stdout
        assert "totp_secret" in result.stdout
        assert "api_key" in result.stdout

    def test_json_output_hides_every_secret_column(self, project_db: str) -> None:
        result = runner.invoke(
            app, ["user", "show", "--email", EMAIL, "--json", "--model", MODEL]
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        payload = json.loads(result.stdout)
        assert payload["totp_secret"] == "(redacted)"
        assert payload["api_key"] == "(redacted)"
        assert payload["hashed_password"] == "(redacted)"
        assert payload["email"] == EMAIL

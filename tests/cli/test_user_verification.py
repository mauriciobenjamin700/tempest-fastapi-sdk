"""``tempest user send-verification`` and ``trust-emails`` (#1332)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tempest_fastapi_sdk.cli import _user_commands_verification as commands
from tempest_fastapi_sdk.cli.main import app
from tempest_fastapi_sdk.db import make_user_token_model
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils
from tests.cli import _user_cli_support as support

_TokenModel = make_user_token_model(
    user_table="cli_users",
    tablename="cli_user_verification_tokens",
    class_name="_TokenModel",
)
support._module._CLITokenModel = _TokenModel  # type: ignore[attr-defined]

_MODEL = ["--model", "cli_user_model:_CLIUserModel"]
_TOKEN = ["--token-model", "cli_user_model:_CLITokenModel"]


@pytest.fixture
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create the schema with two active accounts and one inactive.

    Args:
        tmp_path (Path): The project directory.
        monkeypatch (pytest.MonkeyPatch): Sets the environment.

    Returns:
        Path: The SQLite file.
    """
    support.make_project_db(tmp_path, monkeypatch)
    monkeypatch.setenv("JWT_SECRET", "x" * 48)
    for address in ("a@example.com", "b@example.com", "off@example.com"):
        made = support.runner.invoke(
            app,
            [
                "user",
                "create",
                "--email",
                address,
                "--password",
                "Str0ng-pass-12!",
                "--no-admin",
                *_MODEL,
            ],
        )
        assert made.exit_code == 0, made.output
    off = support.runner.invoke(
        app, ["user", "deactivate", "--email", "off@example.com", *_MODEL]
    )
    assert off.exit_code == 0, off.output
    return tmp_path / "app.db"


@pytest.fixture
def mail(monkeypatch: pytest.MonkeyPatch) -> FakeEmailUtils:
    """Replace the SMTP mailer of the command.

    Args:
        monkeypatch (pytest.MonkeyPatch): Patches the builder.

    Returns:
        FakeEmailUtils: Where the messages land.
    """
    fake = FakeEmailUtils()
    monkeypatch.setattr(commands, "_build_mailer", lambda _dir: fake)
    return fake


def _verified(database: Path) -> int:
    """Count the accounts with a stamped address.

    Args:
        database (Path): The SQLite file.

    Returns:
        int: How many.
    """
    with sqlite3.connect(database) as connection:
        row = connection.execute(
            "SELECT count(*) FROM cli_users WHERE email_verified_at IS NOT NULL"
        ).fetchone()
    return int(row[0])


def test_batch_continues_where_it_stopped(database: Path, mail: FakeEmailUtils) -> None:
    command = ["user", "send-verification", "--all", "--limit", "1", "--delay", "0"]
    for expected in (1, 2, 2):
        result = support.runner.invoke(app, [*command, *_MODEL, *_TOKEN])
        assert result.exit_code == 0, result.output
        assert len(mail.outbox) == expected


def test_one_account_and_an_unknown_one(database: Path, mail: FakeEmailUtils) -> None:
    command = ["user", "send-verification", *_MODEL, *_TOKEN, "--email"]
    assert support.runner.invoke(app, [*command, "A@example.com"]).exit_code == 0
    assert len(mail.outbox) == 1
    assert support.runner.invoke(app, [*command, "x@example.com"]).exit_code == 1
    assert support.runner.invoke(app, [*command, "off@example.com"]).exit_code == 1
    assert len(mail.outbox) == 1


def test_needs_a_target(database: Path, mail: FakeEmailUtils) -> None:
    result = support.runner.invoke(app, ["user", "send-verification"])
    assert result.exit_code == 2


def test_without_smtp_settings_it_says_so(database: Path) -> None:
    result = support.runner.invoke(
        app, ["user", "send-verification", "--all", *_MODEL, *_TOKEN]
    )
    assert result.exit_code == 2
    assert "SMTP" in result.output


@pytest.mark.parametrize("through", ["flag", "env"])
def test_trust_needs_permission(
    database: Path, monkeypatch: pytest.MonkeyPatch, through: str
) -> None:
    tomorrow = f"{datetime.now(UTC).year + 1}-01-01"
    command = ["user", "trust-emails", "--created-before", tomorrow, *_MODEL]
    assert support.runner.invoke(app, command).exit_code == 2
    assert _verified(database) == 0
    if through == "flag":
        command.append("--without-proof")
    else:
        monkeypatch.setenv("AUTH_ALLOW_UNPROVEN_EMAIL_VERIFICATION", "true")
    result = support.runner.invoke(app, command)
    assert result.exit_code == 0, result.output
    assert _verified(database) == 2


def test_trust_leaves_newer_accounts(database: Path) -> None:
    result = support.runner.invoke(
        app,
        [
            "user",
            "trust-emails",
            "--created-before",
            "2020-01-01",
            "--without-proof",
            *_MODEL,
        ],
    )
    assert result.exit_code == 0, result.output
    assert _verified(database) == 0

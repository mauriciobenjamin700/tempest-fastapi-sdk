"""``tempest db backup --ship``, ``backups`` and ``restore --from-bucket`` (#1335)."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import Result
from typer.testing import CliRunner

from tempest_fastapi_sdk.cli import _db_backup
from tempest_fastapi_sdk.cli.main import app
from tempest_fastapi_sdk.settings import BackupSettings
from tempest_fastapi_sdk.testing.fakes import FakeObjectStorageClient


class _Settings(BackupSettings):
    """Settings whose store is the fake."""

    def build_backup_storage(self) -> FakeObjectStorageClient:
        """Return the shared fake.

        Returns:
            FakeObjectStorageClient: The store.
        """
        return _STORE[0]


_STORE: list[FakeObjectStorageClient] = []


def _run(*args: str) -> Result:
    """Run ``tempest db``.

    Args:
        *args (str): The command.

    Returns:
        Result: Its result.
    """
    return CliRunner().invoke(app, ["db", *args, "--database-url", "sqlite:///app.db"])


@pytest.fixture(autouse=True)
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run in a project with a database and a backup bucket."""
    monkeypatch.chdir(tmp_path)
    _STORE[:] = [FakeObjectStorageClient()]
    settings = _Settings(
        _env_file=None,
        BACKUP_BUCKET="vault",
        BACKUP_PREFIX="pg",
        BACKUP_DIR="out",
        BACKUP_KEEP_LOCAL=False,
    )
    monkeypatch.setattr(_db_backup, "_backup_settings", lambda: settings)
    with sqlite3.connect("app.db") as connection:
        connection.execute("CREATE TABLE t (x)")


def test_ship_list_and_restore() -> None:
    shipped = _run("backup", "--ship")
    assert shipped.exit_code == 0, shipped.output
    (key,) = _STORE[0].bucket_objects("vault")
    assert f"Uploaded to vault/{key}." in shipped.output
    assert list(Path("out").iterdir()) == []
    assert _run("backups", "--remote").stdout == f"{key}\n"
    Path("app.db").write_bytes(b"")
    restored = _run("restore", "--from-bucket", key, "--yes")
    assert restored.exit_code == 0, restored.output
    with sqlite3.connect("app.db") as connection:
        assert connection.execute("SELECT count(*) FROM t").fetchone() == (0,)


def test_backups_lists_the_configured_directory() -> None:
    assert _run("backup").exit_code == 0
    (file,) = Path("out").iterdir()
    assert _run("backups").stdout == f"{file}\n"


def test_restore_still_asks_for_yes_and_one_source() -> None:
    assert _run("restore", "--from-bucket", "pg/x.sqlite").exit_code == 2
    assert _run("restore", "--yes").exit_code == 2
    assert _run("restore", "--from-bucket", "a.tar.gz", "--yes").exit_code == 2


def test_a_missing_object_leaves_the_database_alone() -> None:
    before = Path("app.db").read_bytes()
    missing = _run("restore", "--from-bucket", "pg/none.sqlite", "--yes")
    assert missing.exit_code == 1
    assert Path("app.db").read_bytes() == before


def test_ship_without_a_bucket_stops_before_the_dump(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_db_backup, "_backup_settings", lambda: None)
    assert _run("backup", "--ship").exit_code == 2
    assert not Path("backups").exists()


def test_a_named_output_is_kept_and_shipped_under_the_default_name() -> None:
    result = _run("backup", "-o", "before.sqlite", "--ship")
    assert result.exit_code == 0, result.output
    assert Path("before.sqlite").is_file()
    (key,) = _STORE[0].bucket_objects("vault")
    assert key.startswith("pg/app_")
    assert _run("backups", "--remote").stdout == f"{key}\n"


def test_settings_that_do_not_load_are_reported(tmp_path: Path) -> None:
    """In a process of its own, since it imports the project's ``src``."""
    core = tmp_path / "src" / "core"
    core.mkdir(parents=True)
    for folder in (core, core.parent):
        (folder / "__init__.py").touch()
    (core / "settings.py").write_text(
        "from tempest_fastapi_sdk.settings import BackupSettings\n"
        "class Settings(BackupSettings):\n"
        "    MISSING_ONE: str\n"
        "settings = Settings()\n",
        encoding="utf-8",
    )
    command = [sys.executable, "-m", "tempest_fastapi_sdk.cli.main", "db", "backup"]
    result = subprocess.run(
        [*command, "--database-url", "sqlite:///app.db"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "MISSING_ONE" in result.stderr

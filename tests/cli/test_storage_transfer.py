"""``tempest storage copy``, ``migrate-dir`` and ``audit`` (#1213, #1247).

The local side is a real ``LocalObjectStorageClient``; the S3 side is the
in-memory fake put in the place of ``AsyncS3Client``. The run against a real
S3 server, over a process boundary, is ``tests/storage/test_transfer_live.py``.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from click.testing import Result
from typer.testing import CliRunner

from tempest_fastapi_sdk.cli._storage_store import resolve_store
from tempest_fastapi_sdk.cli.main import app
from tempest_fastapi_sdk.storage import LocalObjectStorageClient
from tempest_fastapi_sdk.testing.fakes import FakeObjectStorageClient

runner = CliRunner()

SECRET: str = "very-secret-key-value"
"""The S3 secret of the scratch project, which no output may carry."""

SETTINGS_SOURCE: str = """
from tempest_fastapi_sdk.settings import (
    DatabaseSettings,
    ServerSettings,
    StorageSettings,
)


class Settings(ServerSettings, DatabaseSettings, StorageSettings):
    pass


settings = Settings()
"""

MODELS_SOURCE: str = """
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel


class TransferOwnerModel(BaseModel):
    __tablename__ = "transfer_owner"

    photo: Mapped[str | None] = mapped_column(default=None)
    document: Mapped[str | None] = mapped_column(default=None)
    size: Mapped[int] = mapped_column(default=0)

    @property
    def label(self) -> str:
        return "x"
"""

LAYOUT_SOURCE: str = """
from tempest_fastapi_sdk.storage import StoredPathKind, StoredPathLayout

KINDS = {
    "images": StoredPathKind(path_prefix="/images/", bucket="images"),
    "documents": StoredPathKind(path_prefix="/documents/", bucket="documents"),
}


def _client_of_the_running_app():
    raise RuntimeError("only exists while the service runs")


LAYOUT = StoredPathLayout(_client_of_the_running_app, KINDS)
NOT_A_LAYOUT = {"images": "/images/"}


def get_layout():
    return LAYOUT
"""


class _FakeS3(FakeObjectStorageClient):
    """``AsyncS3Client``'s constructor over buckets shared by every instance."""

    shared: FakeObjectStorageClient

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(default_bucket=kwargs["default_bucket"])
        self._buckets = self.shared._buckets
        self._stored = self.shared._stored

    async def __aenter__(self) -> _FakeS3:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch) -> FakeObjectStorageClient:
    """Put the fake where the CLI looks for ``AsyncS3Client``.

    Args:
        monkeypatch (pytest.MonkeyPatch): Restores the class.

    Returns:
        FakeObjectStorageClient: The store every CLI run shares.
    """
    _FakeS3.shared = FakeObjectStorageClient(default_bucket="uploads")
    monkeypatch.setattr("tempest_fastapi_sdk.storage.AsyncS3Client", _FakeS3)
    return _FakeS3.shared


@pytest.fixture
def project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolated_project_imports: None,
) -> Iterator[Path]:
    """Stand inside a project whose local store would live in ``store``.

    Args:
        tmp_path (Path): Project root.
        monkeypatch (pytest.MonkeyPatch): Environment patcher.
        isolated_project_imports (None): Forgets ``src`` between tests.

    Yields:
        Path: The project root.
    """
    core = tmp_path / "src" / "core"
    models = tmp_path / "src" / "db"
    for package in (core, models):
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "src" / "__init__.py").write_text("", encoding="utf-8")
    (core / "settings.py").write_text(SETTINGS_SOURCE, encoding="utf-8")
    (core / "layout.py").write_text(LAYOUT_SOURCE, encoding="utf-8")
    (models / "models.py").write_text(MODELS_SOURCE, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for name, value in {
        "STORAGE_LOCAL_DIR": str(tmp_path / "store"),
        "STORAGE_SECRET_KEY": SECRET,
        "DATABASE_URL": f"sqlite+aiosqlite:///{tmp_path / 'app.db'}",
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("STORAGE_BACKEND", "STORAGE_ENABLED", "STORAGE_LOCAL_ENCRYPTION_KEYS"):
        monkeypatch.delenv(name, raising=False)
    yield tmp_path


def _local(project: Path) -> LocalObjectStorageClient:
    """Open the project's local store.

    Args:
        project (Path): Project root.

    Returns:
        LocalObjectStorageClient: The client.
    """
    return LocalObjectStorageClient(
        project / "store", signing_secret="s" * 32, public_url="http://test"
    )


def _storage(*args: str) -> Result:
    """Run ``tempest storage``.

    Args:
        *args (str): Arguments after ``storage``.

    Returns:
        Result: The run, already checked for a leaked secret.
    """
    result = runner.invoke(app, ["storage", *args])
    assert SECRET not in result.output
    return result


class TestCopy:
    def test_copies_local_to_s3_then_skips(
        self, project: Path, s3: FakeObjectStorageClient
    ) -> None:
        asyncio.run(
            _local(project).put_object("a/b.txt", b"hello", content_type="text/plain")
        )
        first = _storage("copy", "local", "s3:archive")
        assert first.exit_code == 0, first.output
        assert "local:uploads -> s3:archive" in first.stdout
        assert "copied 1 object(s), 5 byte(s)" in first.stdout
        stat = asyncio.run(s3.stat_object("a/b.txt", bucket="archive"))
        assert stat.content_type == "text/plain"
        again = _storage("copy", "local", "s3:archive")
        assert "copied 0 object(s), 0 byte(s); skipped 1" in again.stdout

    def test_copies_s3_to_local(
        self, project: Path, s3: FakeObjectStorageClient
    ) -> None:
        asyncio.run(s3.put_object("a.txt", b"hello", content_type="text/plain"))
        result = _storage("copy", "s3", "local")
        assert result.exit_code == 0, result.output
        stat = asyncio.run(_local(project).stat_object("a.txt"))
        assert (stat.size, stat.content_type) == (5, "text/plain")

    def test_dry_run_writes_nothing_not_even_the_directory(
        self, project: Path, s3: FakeObjectStorageClient
    ) -> None:
        asyncio.run(s3.put_object("a.txt", b"hello"))
        result = _storage("copy", "s3", "local", "--dry-run")
        assert result.exit_code == 0, result.output
        assert "would copy 1 object(s), 5 byte(s)" in result.stdout
        assert "a.txt" in result.stdout
        assert not (project / "store").exists()

    def test_prefix_and_compare_content(
        self, project: Path, s3: FakeObjectStorageClient
    ) -> None:
        local = _local(project)
        asyncio.run(local.put_object("a/1", b"new"))
        asyncio.run(local.put_object("b/2", b"x"))
        asyncio.run(s3.put_object("a/1", b"old"))
        by_size = _storage("copy", "local", "s3", "--prefix", "a/")
        assert "copied 0 object(s), 0 byte(s); skipped 1" in by_size.stdout
        by_bytes = _storage("copy", "local", "s3", "-p", "a/", "--compare-content")
        assert "copied 1 object(s)" in by_bytes.stdout
        assert dict(s3.objects) == {"a/1": b"new"}

    @pytest.mark.parametrize("spec", ["", "minio", "s3:", "https://k:s@host/b"])
    def test_refuses_what_is_not_a_store(self, project: Path, spec: str) -> None:
        result = _storage("copy", spec, "local")
        assert result.exit_code == 2
        assert "not a store name" in result.stderr
        assert "k:s@" not in result.output

    def test_refuses_one_bucket_as_both_sides(self, project: Path) -> None:
        result = _storage("copy", "local", "local:uploads")
        assert result.exit_code == 2
        assert "are the same: local:uploads" in result.stderr

    def test_a_missing_source_is_an_error_not_an_empty_copy(
        self, project: Path, s3: FakeObjectStorageClient
    ) -> None:
        no_directory = _storage("copy", "local", "s3")
        assert no_directory.exit_code == 1
        assert "STORAGE_LOCAL_DIR does not exist" in no_directory.stderr
        assert not (project / "store").exists()
        no_bucket = _storage("copy", "s3:typo", "local")
        assert no_bucket.exit_code == 1
        assert "does not exist: s3:typo" in no_bucket.stderr

    def test_the_failing_key_is_named(
        self,
        project: Path,
        s3: FakeObjectStorageClient,
    ) -> None:
        asyncio.run(s3.put_object("a//b", b"x"))
        result = _storage("copy", "s3", "local")
        assert result.exit_code == 1
        assert "copy_storage stopped at 'a//b'" in result.stderr

    def test_the_disabled_integration_stops_the_command(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("STORAGE_ENABLED", "false")
        assert _storage("copy", "s3", "local").exit_code == 2

    def test_the_repr_of_a_store_hides_the_credentials(self, project: Path) -> None:
        store = resolve_store("s3:documents")
        assert store.kwargs["secret_key"] == SECRET
        assert repr(store) == "s3:documents"


class TestMigrateDir:
    def test_copies_a_folder_and_is_idempotent(
        self, project: Path, s3: FakeObjectStorageClient
    ) -> None:
        (project / "old" / "2026").mkdir(parents=True)
        (project / "old" / "2026" / "a.pdf").write_bytes(b"%PDF")
        dry = _storage("migrate-dir", "old", "s3:documents", "--dry-run")
        assert "would copy 1 object(s), 4 byte(s)" in dry.stdout
        assert asyncio.run(s3.bucket_exists("documents")) is False
        first = _storage("migrate-dir", "old", "s3:documents")
        assert first.exit_code == 0, first.output
        assert "old -> s3:documents" in first.stdout
        stat = asyncio.run(s3.stat_object("2026/a.pdf", bucket="documents"))
        assert stat.content_type == "application/pdf"
        again = _storage("migrate-dir", "old", "s3:documents")
        assert "copied 0 object(s), 0 byte(s); skipped 1" in again.stdout
        assert (project / "old" / "2026" / "a.pdf").read_bytes() == b"%PDF"

    def test_into_the_local_store(self, project: Path) -> None:
        (project / "old").mkdir()
        (project / "old" / "a.txt").write_bytes(b"x")
        result = _storage("migrate-dir", "old", "local:documents")
        assert result.exit_code == 0, result.output
        listed = asyncio.run(_local(project).list_objects(bucket="documents"))
        assert listed == ["a.txt"]

    @pytest.mark.parametrize("folder", ["store", "store/objects", "."])
    def test_refuses_to_copy_the_store_into_itself(
        self, project: Path, folder: str
    ) -> None:
        _local(project)
        result = _storage("migrate-dir", folder, "local")
        assert result.exit_code == 2
        assert "contain one another" in result.stderr

    def test_refuses_a_missing_folder(self, project: Path) -> None:
        result = _storage("migrate-dir", "nope", "local")
        assert result.exit_code == 2
        assert "not a directory" in result.stderr


COLUMNS: tuple[str, ...] = (
    "--column",
    "src.db.models:TransferOwnerModel.photo",
    "--column",
    "src.db.models:TransferOwnerModel.document",
)


def _rows(project: Path, *rows: tuple[str | None, str | None]) -> None:
    """Create the table and fill the two path columns.

    Args:
        project (Path): Project root, where the database file lives.
        *rows (tuple[str | None, str | None]): ``photo`` and ``document``.
    """
    with sqlite3.connect(project / "app.db") as connection:
        connection.execute(
            "CREATE TABLE transfer_owner (id TEXT, photo TEXT, document TEXT, "
            "size INTEGER)"
        )
        connection.executemany("INSERT INTO transfer_owner VALUES ('1', ?, ?, 7)", rows)
    connection.close()


class TestAudit:
    @pytest.mark.parametrize("layout", ["LAYOUT", "KINDS", "get_layout"])
    def test_lists_the_paths_without_an_object(
        self, project: Path, s3: FakeObjectStorageClient, layout: str
    ) -> None:
        asyncio.run(s3.put_object("ok.png", b"x", bucket="images"))
        asyncio.run(s3.ensure_bucket("documents"))
        _rows(
            project,
            ("/images/ok.png", "/documents/gone.pdf"),
            ("/images/ok.png", None),
            ("", "/avatars/a.png"),
        )
        result = _storage("audit", "--layout", f"src.core.layout:{layout}", *COLUMNS)
        assert result.exit_code == 1, result.output
        assert result.stdout.splitlines() == [
            "missing /documents/gone.pdf",
            "unmatched /avatars/a.png",
        ]
        assert "s3: 3 path(s) checked, 1 missing, 1 unmatched" in result.stderr

    def test_exits_zero_when_every_file_is_there(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("STORAGE_BACKEND", "local")
        asyncio.run(_local(project).put_object("a.png", b"x", bucket="images"))
        _rows(project, ("/images/a.png", None))
        result = _storage("audit", "-l", "src.core.layout:LAYOUT", *COLUMNS)
        assert result.exit_code == 0, result.output
        assert result.stdout == ""
        assert "local: 1 path(s) checked" in result.stderr

    def test_the_store_option_looks_at_the_other_backend(
        self, project: Path, s3: FakeObjectStorageClient
    ) -> None:
        asyncio.run(_local(project).put_object("a.png", b"x", bucket="images"))
        _rows(project, ("/images/a.png", None))
        base = ["audit", "-l", "src.core.layout:LAYOUT", *COLUMNS]
        assert _storage(*base, "--store", "local").exit_code == 0
        assert _storage(*base, "--store", "s3").exit_code == 1

    @pytest.mark.parametrize(
        ("option", "message"),
        [
            (["--column", "src.db.models:TransferOwnerModel"], "must be"),
            (["--column", "src.db.models:TransferOwnerModel.nope"], "not a mapped"),
            (["--column", "src.db.models:TransferOwnerModel.label"], "not a mapped"),
            (["--column", "src.db.models:TransferOwnerModel.size"], "int, not text"),
            ([*COLUMNS, "--layout", "src.core.layout:NOT_A_LAYOUT"], "neither"),
            ([*COLUMNS, "--store", "s3:images"], "must be s3 or local"),
        ],
    )
    def test_a_wrong_option_is_exit_2(
        self,
        project: Path,
        s3: FakeObjectStorageClient,
        option: list[str],
        message: str,
    ) -> None:
        _rows(project, ("/images/a.png", None))
        result = _storage("audit", "-l", "src.core.layout:LAYOUT", *option)
        assert result.exit_code == 2, result.output
        assert message in result.stderr

    def test_a_database_without_the_table_is_exit_2(
        self, project: Path, s3: FakeObjectStorageClient
    ) -> None:
        result = _storage("audit", "-l", "src.core.layout:LAYOUT", *COLUMNS)
        assert result.exit_code == 2
        assert "no table transfer_owner" in result.stderr

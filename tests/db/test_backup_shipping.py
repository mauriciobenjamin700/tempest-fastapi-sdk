"""Backups copied to a bucket, and the scheduled job around them (#1335)."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from tempest_fastapi_sdk.db import (
    BackupBucketError,
    BackupRunError,
    BackupShipper,
    BackupStepEnum,
    BackupUploadError,
    DatabaseBackup,
    run_backup,
    run_scheduled_backup,
)
from tempest_fastapi_sdk.db import backup as backup_mod
from tempest_fastapi_sdk.settings import (
    BackupSettings,
    BaseAppSettings,
    EnvironmentSettings,
    StorageSettings,
)
from tempest_fastapi_sdk.testing.fakes import FakeObjectStorageClient

NOW: datetime = datetime(2026, 6, 30, 12, 0, 0, tzinfo=UTC)
BUCKET: str = "app-backups"
URL: str = "sqlite+aiosqlite:///app.db"


@pytest.fixture(autouse=True)
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run in a project with a small SQLite database, at a fixed instant."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(backup_mod, "utcnow", lambda: NOW)
    with sqlite3.connect("app.db") as connection:
        connection.execute("CREATE TABLE t (x)")
    return tmp_path


@pytest.fixture
def store() -> FakeObjectStorageClient:
    return FakeObjectStorageClient()


class _DiskStore(FakeObjectStorageClient):
    """The fake with the upload-from-disk method only the S3 client has."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        super().__init__()
        self.sent: list[Path] = []

    async def fput_object(
        self, key: str, file_path: Path, *, bucket: str | None = None
    ) -> str:
        """Upload a file.

        Args:
            key (str): The object key.
            file_path (Path): The file.
            bucket (str | None): The bucket.

        Returns:
            str: Its ETag.
        """
        self.sent.append(file_path)
        return await self.put_object(key, file_path.read_bytes(), bucket=bucket)


def _name(days_old: float, stem: str = "app", ext: str = "sqlite") -> str:
    """Name a backup taken ``days_old`` days ago.

    Args:
        days_old (float): Age in days.
        stem (str): The part before the timestamp.
        ext (str): The extension.

    Returns:
        str: The file name.
    """
    return f"{stem}_{(NOW - timedelta(days=days_old)).strftime('%Y%m%d-%H%M%S')}.{ext}"


def _keys(store: FakeObjectStorageClient) -> set[str]:
    """Read the keys of the backup bucket.

    Args:
        store (FakeObjectStorageClient): The store.

    Returns:
        set[str]: Its keys.
    """
    return set(store.bucket_objects(BUCKET))


def _shipper(store: FakeObjectStorageClient, prefix: str = "pg") -> BackupShipper:
    """Point the project's database at the bucket.

    Args:
        store (FakeObjectStorageClient): The store.
        prefix (str): The key prefix.

    Returns:
        BackupShipper: The shipper.
    """
    return BackupShipper(store, DatabaseBackup(URL), bucket=BUCKET, prefix=prefix)


class TestRun:
    async def test_disabled_does_nothing_and_says_so_once(
        self, store: FakeObjectStorageClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO):
            summary = await run_backup(URL, enabled=False, storage=store, bucket=BUCKET)
        assert summary.enabled is False
        assert not Path("backups").exists()
        assert store.calls == []
        assert [r.levelname for r in caplog.records] == ["INFO"]

    async def test_dump_and_folder_reach_the_bucket(
        self, store: FakeObjectStorageClient
    ) -> None:
        Path("uploads").mkdir()
        Path("uploads/a.txt").write_text("a", encoding="utf-8")
        summary = await run_backup(
            URL, dirs=[Path("uploads")], storage=store, bucket=BUCKET, prefix="pg/"
        )
        summary.raise_for_failures()
        names = {_name(0), _name(0, "app.uploads", "tar.gz")}
        assert _keys(store) == {f"pg/{name}" for name in names}
        assert {file.name for file in summary.files} == names
        assert all(file.is_file() for file in summary.files)

    async def test_local_copy_goes_only_after_the_upload(
        self, store: FakeObjectStorageClient
    ) -> None:
        summary = await run_backup(
            URL, storage=store, bucket=BUCKET, keep_local=False, directory="out"
        )
        assert summary.failures == []
        assert _keys(store) == {_name(0)}
        assert list(Path("out").iterdir()) == []

    async def test_a_failed_upload_keeps_the_file_and_the_old_copies(
        self, store: FakeObjectStorageClient
    ) -> None:
        for days in (90, 60):
            await store.put_object(_name(days), b"x", bucket=BUCKET)
        before = _keys(store)
        store.fail_next(OSError("down"))
        summary = await run_backup(URL, storage=store, bucket=BUCKET, keep_local=False)
        assert summary.files[0].is_file()
        assert [item.step for item in summary.failures] == [BackupStepEnum.UPLOAD]
        assert _keys(store) == before
        with pytest.raises(BackupRunError, match=r"upload app_.*OSError"):
            summary.raise_for_failures()

    async def test_a_refused_remote_delete_is_logged_and_returned(
        self, store: FakeObjectStorageClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        await store.put_object(_name(90), b"x", bucket=BUCKET)
        store.fail_delete(_name(90))
        summary = await run_backup(URL, storage=store, bucket=BUCKET)
        assert [item.target for item in summary.failures] == [_name(90)]
        assert [r.levelname for r in caplog.records if _name(90) in r.message] == [
            "ERROR"
        ]

    async def test_a_failed_dump_prunes_nothing(
        self, store: FakeObjectStorageClient
    ) -> None:
        Path("backups").mkdir()
        old = [Path("backups") / _name(days) for days in (90, 60)]
        for file in old:
            file.write_text("x", encoding="utf-8")
        Path("app.db").unlink()
        summary = await run_backup(URL, storage=store, bucket=BUCKET)
        assert [item.step for item in summary.failures] == [BackupStepEnum.DUMP]
        assert all(file.is_file() for file in old)

    async def test_labels_tell_folders_of_one_name_apart(self) -> None:
        for parent in ("a", "b"):
            Path(parent, "uploads").mkdir(parents=True)
        summary = await run_backup(
            URL, dirs={"one": Path("a/uploads"), "two": Path("b/uploads")}
        )
        assert summary.failures == []
        assert len(summary.files) == 3

    async def test_a_bucket_needs_a_client(self) -> None:
        with pytest.raises(ValueError, match="storage"):
            await run_backup(URL, bucket=BUCKET)
        assert not Path("backups").exists()


class TestShipper:
    async def test_prune_keeps_the_newest_of_each_kind_and_foreign_objects(
        self, store: FakeObjectStorageClient
    ) -> None:
        kept = {
            f"pg/{_name(60)}",
            f"pg/{_name(90, 'app.uploads', 'tar.gz')}",
            f"pg/{_name(90, 'other')}",
            "pg/by-hand.dump",
            f"pg/deep/{_name(90)}",
            _name(90),
        }
        for key in kept | {f"pg/{_name(90)}", f"pg/{_name(80)}"}:
            await store.put_object(key, b"x", bucket=BUCKET)
        await store.put_object(f"pg/{_name(50)}", b"", bucket=BUCKET)
        result = await _shipper(store).prune(14)
        assert result.deleted == [
            f"pg/{_name(90)}",
            f"pg/{_name(80)}",
            f"pg/{_name(50)}",
        ]
        assert _keys(store) == kept

    async def test_prune_reports_what_the_store_refused(
        self, store: FakeObjectStorageClient
    ) -> None:
        for days in (90, 1):
            await store.put_object(_name(days), b"x", bucket=BUCKET)
        store.fail_delete(_name(90))
        result = await _shipper(store, "").prune(14)
        assert result.deleted == []
        assert result.refused == [_name(90)]

    async def test_a_short_object_keeps_the_local_file(
        self, store: FakeObjectStorageClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        file = DatabaseBackup(URL).backup()
        put = store.put_object

        async def truncate(key: str, _data: Any, **options: Any) -> str:
            return await put(key, b"half", **options)

        monkeypatch.setattr(store, "put_object", truncate)
        with pytest.raises(BackupUploadError):
            await _shipper(store).ship(file, keep_local=False)
        assert file.is_file()

    async def test_fetch_is_owner_only_and_leaves_no_half_file(
        self, store: FakeObjectStorageClient
    ) -> None:
        file = DatabaseBackup(URL).backup()
        shipper = _shipper(store)
        key = await shipper.ship(file)
        for given in (key, file.name):
            fetched = await shipper.fetch(given, Path(f"in-{len(given)}"))
            assert fetched.read_bytes() == file.read_bytes()
            assert stat.S_IMODE(fetched.stat().st_mode) == 0o600
        with pytest.raises(FileNotFoundError):
            await shipper.fetch("missing.sqlite", Path("none"))
        assert list(Path("none").iterdir()) == []

    async def test_an_existing_object_is_never_replaced(
        self, store: FakeObjectStorageClient
    ) -> None:
        """Staging runs in the same second as production, with one prefix."""
        file = DatabaseBackup(URL).backup()
        await store.put_object(f"pg/{file.name}", b"production", bucket=BUCKET)
        with pytest.raises(BackupUploadError, match="BACKUP_PREFIX"):
            await _shipper(store).ship(file, keep_local=False)
        assert file.is_file()
        assert store.bucket_objects(BUCKET)[f"pg/{file.name}"] == b"production"

    async def test_an_s3_client_uploads_from_disk(self) -> None:
        store = _DiskStore()
        file = DatabaseBackup(URL).backup()
        key = await _shipper(store).ship(file)
        assert store.sent == [file]
        assert store.bucket_objects(BUCKET)[key] == file.read_bytes()

    async def test_fetch_takes_a_whole_key_of_another_prefix(
        self, store: FakeObjectStorageClient
    ) -> None:
        await store.put_object("old/app.sqlite", b"x", bucket=BUCKET)
        assert (await _shipper(store).fetch("old/app.sqlite", Path("in"))).is_file()

    def test_a_public_bucket_is_refused(self) -> None:
        store = FakeObjectStorageClient(public_buckets=[BUCKET])
        with pytest.raises(ValueError, match="password hashes"):
            _shipper(store)


class _Settings(BackupSettings, StorageSettings, EnvironmentSettings, BaseAppSettings):
    """Both mixins, composed."""


def _settings(env: str = "development", **values: Any) -> _Settings:
    """Build enabled settings.

    Args:
        env (str): ``ENV``.
        **values (Any): Other fields.

    Returns:
        _Settings: The settings.
    """
    base: dict[str, Any] = {
        "BACKUP_ENABLED": True,
        "BACKUP_BUCKET": BUCKET,
        "STORAGE_ENDPOINT": "s3.example.com",
        "STORAGE_ACCESS_KEY": "key-of-the-app",
        "STORAGE_SECRET_KEY": "secret-of-the-app",
        "STORAGE_SECURE": True,
    }
    return _Settings(_env_file=None, ENV=env, **{**base, **values})


class TestSettings:
    async def test_the_settings_drive_the_run(
        self, store: FakeObjectStorageClient
    ) -> None:
        for days in (40, 20, 1):
            await store.put_object(f"pg/{_name(days)}", b"x", bucket=BUCKET)
        settings = _settings(BACKUP_PREFIX="pg", BACKUP_REMOTE_RETENTION_DAYS=30)
        summary = await run_scheduled_backup(settings, URL, storage=store)
        assert summary.pruned_remote == [f"pg/{_name(40)}"]
        assert f"pg/{_name(0)}" in _keys(store)

    def test_remote_retention_defaults_to_the_local_one(self) -> None:
        kwargs = _settings(BACKUP_RETENTION_DAYS=7).backup_kwargs()
        assert kwargs["remote_retention_days"] == 7

    async def test_startup_check_writes_and_deletes_one_object(
        self, store: FakeObjectStorageClient
    ) -> None:
        assert await _settings("production").verify_backup_bucket(store)
        assert _keys(store) == set()
        assert store.calls == [
            "put_object",
            "list_objects",
            "stat_object",
            "remove_object",
        ]

    async def test_startup_check_refuses_only_in_production(
        self, store: FakeObjectStorageClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        store.fail_next(OSError("s3.internal refused"))
        assert not await _settings().verify_backup_bucket(store)
        assert "s3.internal" not in caplog.text
        store.fail_next(OSError("s3.internal refused"))
        with pytest.raises(BackupBucketError, match="writing to it failed"):
            await _settings("production").verify_backup_bucket(store)

    async def test_startup_check_does_not_wait_for_a_store_that_hangs(
        self, store: FakeObjectStorageClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def hang(*_args: Any, **_options: Any) -> str:
            await asyncio.sleep(60)
            return ""

        monkeypatch.setattr(store, "put_object", hang)
        with pytest.raises(BackupBucketError, match="TimeoutError"):
            await _shipper(store).verify(timeout=0.01)

    @pytest.mark.parametrize(
        ("values", "reason"),
        [
            ({"STORAGE_ENABLED": False}, "STORAGE_ENABLED"),
            ({"STORAGE_PUBLIC_BUCKETS": [BUCKET]}, "STORAGE_PUBLIC_BUCKETS"),
            ({"STORAGE_BACKEND": "local"}, "STORAGE_BACKEND=local"),
        ],
    )
    def test_production_refuses_a_backup_that_is_not_off_site(
        self, values: dict[str, Any], reason: str
    ) -> None:
        found = [
            item
            for item in _settings(**values).production_violations()
            if item.startswith("BACKUP_BUCKET")
        ]
        assert len(found) == 1
        assert reason in found[0]
        assert not any(
            item.startswith("BACKUP") for item in _settings().production_violations()
        )

    def test_without_storage_settings_it_says_what_is_missing(self) -> None:
        with pytest.raises(RuntimeError, match="StorageSettings"):
            BackupSettings(_env_file=None).build_backup_storage()

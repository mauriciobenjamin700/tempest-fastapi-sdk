"""Tests for ``DatabaseBackup.prune`` and ``DatabaseBackup.backup_dir`` (#1225)."""

from __future__ import annotations

import os
import stat
import tarfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tempest_fastapi_sdk.db import DatabaseBackup
from tempest_fastapi_sdk.db import backup as backup_mod

NOW: datetime = datetime(2026, 6, 30, 12, 0, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def frozen_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run in an empty project at a fixed instant.

    Args:
        tmp_path (Path): The project directory.
        monkeypatch (pytest.MonkeyPatch): Changes directory and clock.

    Returns:
        Path: The project's ``backups`` directory, already created.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(backup_mod, "utcnow", lambda: NOW)
    backups = tmp_path / "backups"
    backups.mkdir()
    return backups


def _file(
    folder: Path, stem: str, days_old: float, ext: str = "dump", content: str = "x"
) -> Path:
    """Create a backup named as if taken ``days_old`` days ago.

    Its modification time is *now*, so only the name tells the age.

    Args:
        folder (Path): Where to create it.
        stem (str): The part before the timestamp.
        days_old (float): Age in days.
        ext (str): The extension, without the dot.
        content (str): What is in it.

    Returns:
        Path: The file.
    """
    stamp = (NOW - timedelta(days=days_old)).strftime("%Y%m%d-%H%M%S")
    path = folder / f"{stem}_{stamp}.{ext}"
    path.write_text(content, encoding="utf-8")
    return path


def _shop() -> DatabaseBackup:
    return DatabaseBackup("postgresql+asyncpg://u:p@h:5432/shop")


class TestPrune:
    """What goes, what stays, and what is never looked at."""

    def test_old_dumps_go_and_recent_ones_stay(self, frozen_project: Path) -> None:
        """The age is in the name: every file here was modified just now."""
        ancient = _file(frozen_project, "shop", 40)
        old = _file(frozen_project, "shop", 8, "sql")
        edge = _file(frozen_project, "shop", 7)
        fresh = _file(frozen_project, "shop", 0.5)

        removed = _shop().prune(7)

        assert [path.name for path in removed] == [ancient.name, old.name]
        assert sorted(frozen_project.iterdir()) == sorted([edge, fresh])

    def test_the_last_dump_stays_however_old(self, frozen_project: Path) -> None:
        """A job that stopped a year ago does not lose its last copy."""
        _file(frozen_project, "shop", 400)
        last = _file(frozen_project, "shop", 365)

        _shop().prune(7)

        assert [*frozen_project.iterdir()] == [last]

    def test_zero_keeps_only_the_most_recent(self, frozen_project: Path) -> None:
        """The smallest retention is still one backup."""
        _file(frozen_project, "shop", 1)
        last = _file(frozen_project, "shop", 0.1)

        _shop().prune(0)

        assert [*frozen_project.iterdir()] == [last]

    def test_only_this_database_and_only_default_names(
        self, frozen_project: Path
    ) -> None:
        """Nothing here is ours to delete, so nothing is."""
        _file(frozen_project, "shop", 0)
        _file(frozen_project, "shop_staging", 90)
        _file(frozen_project, "shop_staging", 80)
        _file(frozen_project, "shop-eu.uploads", 90, "tar.gz")
        _file(frozen_project, "shop-eu.uploads", 80, "tar.gz")
        _file(frozen_project, "uploads", 90, "tar.gz")
        _file(frozen_project, "shop", 90, "txt")
        _file(frozen_project, "before-migration_shop", 90)
        (frozen_project / "shop.dump").touch()
        (frozen_project / "shop_20261399-000000.dump").touch()
        (frozen_project / "shop_20200101-000000.dump").mkdir()
        before = sorted(frozen_project.iterdir())

        assert _shop().prune(7) == []
        assert sorted(frozen_project.iterdir()) == before

    def test_each_archived_folder_keeps_its_own_last(
        self, frozen_project: Path
    ) -> None:
        """A fresh dump does not make the only uploads archive disposable."""
        fresh_dump = _file(frozen_project, "shop", 0)
        old_uploads = _file(frozen_project, "shop.uploads", 90, "tar.gz")
        uploads = _file(frozen_project, "shop.uploads", 60, "tar.gz")
        invoices = _file(frozen_project, "shop.invoices", 80, "tar.gz")

        assert [path.name for path in _shop().prune(7)] == [old_uploads.name]
        assert sorted(frozen_project.iterdir()) == sorted(
            [fresh_dump, uploads, invoices]
        )

    @pytest.mark.parametrize(
        ("database", "deleted"),
        [("app", []), ("app.prod", ["app.prod.uploads_20260522-120000.tar.gz"])],
    )
    def test_a_database_whose_name_starts_like_ours(
        self, tmp_path: Path, database: str, deleted: list[str]
    ) -> None:
        """``app.prod.uploads`` is ``app.prod``'s folder, not one of ``app``."""
        folder = tmp_path / "uploads"
        folder.mkdir()
        other = DatabaseBackup("postgresql+asyncpg://u:p@h/app.prod")
        for days in (39, 10):
            taken = other.backup_dir(folder)
            stamp = (NOW - timedelta(days=days)).strftime("%Y%m%d-%H%M%S")
            taken.rename(taken.with_name(f"app.prod.uploads_{stamp}.tar.gz"))

        removed = DatabaseBackup(f"postgresql+asyncpg://u:p@h/{database}").prune(7)

        assert [path.name for path in removed] == deleted

    def test_an_empty_dump_does_not_replace_the_last_good_one(
        self, frozen_project: Path
    ) -> None:
        """A killed ``pg_dump`` left 0 bytes under the newest name."""
        good = _file(frozen_project, "shop", 20)
        older = _file(frozen_project, "shop", 30)
        empty = _file(frozen_project, "shop", 1, content="")

        assert _shop().prune(7, directory=frozen_project) == [older]
        assert sorted(frozen_project.iterdir()) == sorted([good, empty])

    def test_an_expired_empty_dump_goes(self, frozen_project: Path) -> None:
        """It protects nothing, itself included."""
        empty = _file(frozen_project, "shop", 9, content="")
        good = _file(frozen_project, "shop", 20)

        assert _shop().prune(7, directory=frozen_project) == [empty]
        assert [*frozen_project.iterdir()] == [good]

    @pytest.mark.parametrize("ext", ["dump.partial", "sqlite.partial"])
    def test_what_an_interrupted_run_left_goes_a_day_later(
        self, frozen_project: Path, ext: str
    ) -> None:
        """Before that it may be a run still writing, even with no retention."""
        stale = _file(frozen_project, "shop", 1.5, ext)
        running = _file(frozen_project, "shop", 0.1, ext)
        good = _file(frozen_project, "shop", 60)

        assert _shop().prune(0, directory=frozen_project) == [stale]
        assert sorted(frozen_project.iterdir()) == sorted([running, good])

    def test_sqlite_and_another_directory(self, tmp_path: Path) -> None:
        """``directory`` points at wherever the job writes."""
        folder = tmp_path / "elsewhere"
        folder.mkdir()
        old = _file(folder, "app", 30, "sqlite")
        _file(folder, "app", 1, "sqlite")

        removed = DatabaseBackup("sqlite+aiosqlite:///data/app.db").prune(
            7, directory=folder
        )

        assert removed == [old]

    def test_missing_directory_and_negative_days(self, tmp_path: Path) -> None:
        """No directory is nothing to do; a negative age is a mistake."""
        assert _shop().prune(7, directory=tmp_path / "nope") == []
        with pytest.raises(ValueError, match="retention_days"):
            _shop().prune(-1)


class TestBackupDir:
    """A folder goes in whole, privately, under a name ``prune`` knows."""

    @staticmethod
    def _uploads(root: Path) -> Path:
        """Create a small folder tree.

        Args:
            root (Path): Where to create it.

        Returns:
            Path: The folder.
        """
        uploads = root / "var" / "uploads"
        (uploads / "2026").mkdir(parents=True)
        (uploads / "2026" / "a.txt").write_text("a", encoding="utf-8")
        return uploads

    def test_default_name_content_and_mode(self, tmp_path: Path) -> None:
        """Extracting recreates the folder under its own name."""
        written = _shop().backup_dir(self._uploads(tmp_path))

        assert written == Path("backups/shop.uploads_20260630-120000.tar.gz")
        assert stat.S_IMODE(written.stat().st_mode) == 0o600
        with tarfile.open(written) as archive:
            archive.extractall(tmp_path / "out", filter="data")
        assert (tmp_path / "out/uploads/2026/a.txt").read_text() == "a"

    def test_prune_recognizes_the_archive(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The two methods agree on the name, whatever the folder is called."""
        folder = tmp_path / "user_files.v2"
        folder.mkdir()
        first = _shop().backup_dir(folder)
        monkeypatch.setattr(backup_mod, "utcnow", lambda: NOW + timedelta(days=30))
        second = _shop().backup_dir(folder)

        assert _shop().prune(7) == [first]
        assert second.exists()

    @staticmethod
    def _twins(root: Path) -> tuple[Path, Path]:
        """Create ``a/uploads`` and ``b/uploads``, with a file each.

        Args:
            root (Path): Where to create them.

        Returns:
            tuple[Path, Path]: The two folders.
        """
        folders = (root / "a" / "uploads", root / "b" / "uploads")
        for folder in folders:
            folder.mkdir(parents=True)
            (folder / f"{folder.parent.name}.txt").write_text("x", encoding="utf-8")
        return folders

    def test_two_folders_of_the_same_name_do_not_overwrite(
        self, tmp_path: Path
    ) -> None:
        """In the same second both would get one name: the second is refused."""
        first, second = self._twins(tmp_path)
        written = _shop().backup_dir(first)

        with pytest.raises(FileExistsError, match="label"):
            _shop().backup_dir(second)

        with tarfile.open(written) as archive:
            assert archive.getnames() == ["uploads", "uploads/a.txt"]
        assert [*(tmp_path / "backups").iterdir()] == [tmp_path / written]

    def test_a_label_tells_them_apart(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Each label is a kind of its own for ``prune``."""
        first, second = self._twins(tmp_path)
        a = _shop().backup_dir(first, label="a/uploads")
        b = _shop().backup_dir(second, label="b/uploads")
        assert a.name == "shop.a%2Fuploads_20260630-120000.tar.gz"
        monkeypatch.setattr(backup_mod, "utcnow", lambda: NOW + timedelta(days=30))
        _shop().backup_dir(second, label="b/uploads")

        assert _shop().prune(7) == [b]
        assert a.exists()
        with tarfile.open(a) as archive:
            assert archive.getnames() == ["uploads", "uploads/a.txt"]

    def test_labels_that_only_differ_in_punctuation(self, tmp_path: Path) -> None:
        """Making a label safe for a file name does not merge two of them."""
        folder, _ = self._twins(tmp_path)
        labels = ["v.2", "v%2E2", "v/2", "v-2"]

        written = {_shop().backup_dir(folder, label=label) for label in labels}

        assert len(written) == len(labels)

    def test_an_empty_label_is_refused(self, tmp_path: Path) -> None:
        """It would leave the archive without a kind."""
        with pytest.raises(ValueError, match="label"):
            _shop().backup_dir(self._uploads(tmp_path), label=" ")

    def test_an_existing_output_is_kept(self, tmp_path: Path) -> None:
        """An archive written by hand is not replaced, not even on success."""
        output = tmp_path / "backups" / "uploads.tar.gz"
        output.write_text("previous", encoding="utf-8")

        with pytest.raises(FileExistsError):
            _shop().backup_dir(self._uploads(tmp_path), output)
        assert output.read_text(encoding="utf-8") == "previous"

    def test_a_symlinked_folder_is_followed(self, tmp_path: Path) -> None:
        """``uploads -> /mnt/data`` archives the files, not the link."""
        self._uploads(tmp_path)
        link = tmp_path / "public"
        link.symlink_to(tmp_path / "var" / "uploads", target_is_directory=True)

        written = _shop().backup_dir(link)

        with tarfile.open(written) as archive:
            assert "public/2026/a.txt" in archive.getnames()

    def test_archive_inside_the_folder_is_refused(self, tmp_path: Path) -> None:
        """Otherwise every run would pack the archives before it."""
        with pytest.raises(ValueError, match="inside"):
            _shop().backup_dir(tmp_path)
        assert [*(tmp_path / "backups").iterdir()] == []

    @pytest.mark.parametrize("name", ["nope", "file.txt"])
    def test_not_a_folder(self, tmp_path: Path, name: str) -> None:
        """A missing path or a file fails before anything is created."""
        (tmp_path / "file.txt").touch()

        with pytest.raises(NotADirectoryError):
            _shop().backup_dir(tmp_path / name)
        assert [*(tmp_path / "backups").iterdir()] == []

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
    def test_a_failure_leaves_no_archive(self, tmp_path: Path) -> None:
        """A truncated archive would look like a good one."""
        uploads = self._uploads(tmp_path)
        (uploads / "2026" / "a.txt").chmod(0o000)

        with pytest.raises(PermissionError):
            _shop().backup_dir(uploads)
        assert [*(tmp_path / "backups").iterdir()] == []


def test_the_stamp_is_utc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A host in another timezone reads the same age.

    Args:
        tmp_path (Path): The project directory.
        monkeypatch (pytest.MonkeyPatch): Sets ``TZ``.
    """
    monkeypatch.setenv("TZ", "Pacific/Kiritimati")
    time.tzset()
    try:
        _file(tmp_path / "backups", "shop", 0)
        kept = _file(tmp_path / "backups", "shop", 6.9)
        assert _shop().prune(7) == []
        assert kept.exists()
    finally:
        monkeypatch.undo()
        time.tzset()


class TestNameOnlyWhenComplete:
    """A dump takes its final name once whole, so a killed run never has it."""

    def test_pg_dump_writes_beside_the_final_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """While the tool runs, ``prune`` has no new dump to count."""
        seen: list[list[str]] = []

        def fake_run(args: list[str], env: dict[str, str] | None = None) -> None:
            Path(args[args.index("-f") + 1]).write_text("dump", encoding="utf-8")
            seen.append([path.name for path in (tmp_path / "backups").iterdir()])

        monkeypatch.setattr(backup_mod, "_require_tool", lambda name: name)
        monkeypatch.setattr(backup_mod, "_run", fake_run)

        written = _shop().backup()

        assert seen == [["shop_20260630-120000.dump.partial"]]
        assert written.name == "shop_20260630-120000.dump"
        assert [*(tmp_path / "backups").iterdir()] == [tmp_path / written]

    @pytest.mark.parametrize("exists", [False, True])
    def test_a_sqlite_copy_that_fails_leaves_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exists: bool
    ) -> None:
        """A full disk half way through is the case that looked like a backup."""
        (tmp_path / "app.db").write_text("0123456789", encoding="utf-8")
        output = tmp_path / "backups" / "app.sqlite"
        if exists:
            output.write_text("before", encoding="utf-8")

        def full_disk(source: Path, dest: Path) -> None:
            Path(dest).write_text("01234", encoding="utf-8")
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(backup_mod.shutil, "copyfile", full_disk)

        with pytest.raises(OSError, match="No space"):
            DatabaseBackup("sqlite+aiosqlite:///app.db").backup(output)
        assert [*(tmp_path / "backups").iterdir()] == []

    def test_an_existing_output_is_still_overwritten(self, tmp_path: Path) -> None:
        """``--output latest.sqlite`` every night keeps working, link included."""
        (tmp_path / "app.db").write_text("new", encoding="utf-8")
        target = tmp_path / "backups" / "real.sqlite"
        target.write_text("old", encoding="utf-8")
        link = tmp_path / "backups" / "latest.sqlite"
        link.symlink_to(target)

        DatabaseBackup("sqlite+aiosqlite:///app.db").backup(link)

        assert link.is_symlink()
        assert target.read_text(encoding="utf-8") == "new"

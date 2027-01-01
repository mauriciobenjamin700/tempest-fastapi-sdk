"""Send database backups to an object-store bucket, and keep them there.

A dump beside its database is lost with it: one dead disk or one compromised
server takes both (#1335). :class:`BackupShipper` copies what
:class:`~tempest_fastapi_sdk.db.DatabaseBackup` wrote to a bucket, and applies
the same retention rules there. :func:`run_backup` is the whole scheduled job.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, TypeVar, runtime_checkable

from tempest_fastapi_sdk.core.enums import BaseStrEnum
from tempest_fastapi_sdk.db.backup import (
    BACKUP_DIR_MODE,
    BACKUP_DIRECTORY,
    BACKUP_FILE_MODE,
    DatabaseBackup,
    StoredBackup,
    expired_backups,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.settings import BackupSettings
    from tempest_fastapi_sdk.storage import ObjectStorageClient

logger: logging.Logger = logging.getLogger(__name__)

DEFAULT_BACKUP_RETENTION_DAYS: int = 14
"""Days a backup stays, here and in the bucket, unless told otherwise."""

BACKUP_PROBE_PREFIX: str = ".tempest-probe/"
"""Where, under the backup prefix, the write check puts its object."""

DEFAULT_BACKUP_PROBE_TIMEOUT: float = 10.0
"""Seconds the startup check waits for the store before giving up."""

_ResultT = TypeVar("_ResultT")


@runtime_checkable
class _FileUploader(Protocol):
    """A store that uploads from disk, sizing the parts by the file."""

    async def fput_object(
        self, key: str, file_path: str | Path, /, *, bucket: str | None = None
    ) -> str:
        """Upload a file.

        Args:
            key (str): The object key.
            file_path (str | Path): The file.
            bucket (str | None): The bucket.

        Returns:
            str: The object's ETag.
        """
        ...


class BackupUploadError(RuntimeError):
    """The bucket does not hold what was sent, so the local file must stay."""


class BackupBucketError(RuntimeError):
    """Raised at startup when the backup bucket cannot receive a backup."""


@dataclass(frozen=True, slots=True)
class RemotePrune:
    """What a retention pass did in the bucket.

    Attributes:
        deleted (list[str]): Keys deleted, oldest first.
        refused (list[str]): Keys the store refused to delete.
    """

    deleted: list[str]
    refused: list[str]


class BackupShipper:
    """Copy one database's backups to a bucket, list them and prune them.

    Object keys are ``<prefix>/<file name>``, so a backup has the same name
    here and there, and :meth:`prune` recognizes its own the way
    :meth:`DatabaseBackup.prune` does.

    Attributes:
        storage (ObjectStorageClient): The store.
        backup (DatabaseBackup): The database whose backups these are.
        bucket (str): The bucket.
        prefix (str): Key prefix, empty or ending in ``/``.
    """

    def __init__(
        self,
        storage: ObjectStorageClient,
        backup: DatabaseBackup,
        *,
        bucket: str,
        prefix: str = "",
    ) -> None:
        """Point the backups of one database at a bucket.

        Args:
            storage (ObjectStorageClient): The store, usually
                ``settings.build_storage_client()``.
            backup (DatabaseBackup): The database.
            bucket (str): The bucket. Give backups one of their own.
            prefix (str): Key prefix; the slash at the end is optional.

        Raises:
            ValueError: When ``bucket`` is blank, or is one the client
                declares public: a dump holds password hashes.
        """
        if not bucket.strip():
            raise ValueError("bucket must not be blank")
        if bucket in getattr(storage, "public_buckets", ()):
            raise ValueError(
                f"bucket {bucket!r} is in STORAGE_PUBLIC_BUCKETS; a backup holds "
                "password hashes and must go to a private bucket"
            )
        self.storage: ObjectStorageClient = storage
        self.backup: DatabaseBackup = backup
        self.bucket: str = bucket
        cleaned = prefix.strip("/")
        self.prefix: str = f"{cleaned}/" if cleaned else ""

    async def ship(
        self, file: Path, *, name: str | None = None, keep_local: bool = True
    ) -> str:
        """Upload one backup, and check that it arrived whole.

        Never replaces an object: two databases of one name that share a
        bucket and a prefix would otherwise overwrite each other. The check is
        not atomic, so give each of them a prefix.

        Args:
            file (Path): The dump or archive.
            name (str | None): How the key ends. ``None`` is the file's name.
            keep_local (bool): ``False`` deletes ``file`` once the store
                reports an object of the same size. Any failure before that
                leaves it.

        Returns:
            str: The object key.

        Raises:
            FileNotFoundError: When ``file`` does not exist.
            BackupUploadError: When the key is already taken, or the object's
                size is not the file's.
            StorageError: When the store refuses the upload or does not
                answer.
        """
        size = (await asyncio.to_thread(file.stat)).st_size
        key = f"{self.prefix}{name or file.name}"
        if await self._taken(key):
            raise BackupUploadError(
                f"{key} is already in the bucket; another database may share "
                "this BACKUP_PREFIX"
            )
        if isinstance(self.storage, _FileUploader):
            await self.storage.fput_object(key, file, bucket=self.bucket)
        else:
            with file.open("rb") as handle:
                await self.storage.put_object(
                    key, handle, bucket=self.bucket, length=size
                )
        arrived = (await self.storage.stat_object(key, bucket=self.bucket)).size
        if arrived != size:
            raise BackupUploadError(
                f"{key} has {arrived} bytes in the bucket and {size} here"
            )
        if not keep_local:
            await asyncio.to_thread(file.unlink, missing_ok=True)
        return key

    async def _taken(self, key: str) -> bool:
        """Tell whether the bucket already has an object at ``key``.

        Args:
            key (str): The object key.

        Returns:
            bool: ``True`` when it does.
        """
        try:
            await self.storage.stat_object(key, bucket=self.bucket)
        except FileNotFoundError:
            return False
        return True

    async def stored(self) -> list[StoredBackup]:
        """List this database's backups in the bucket.

        Returns:
            list[StoredBackup]: Oldest first. Objects under a deeper prefix,
            of another database, or named by hand are left out.

        Raises:
            StorageError: When the store refuses or does not answer.
        """
        found: list[StoredBackup] = []
        for key in await self.storage.list_objects(self.prefix, bucket=self.bucket):
            name = key.removeprefix(self.prefix)
            if self.backup.read_name(name, size=1) is None:
                continue
            size = (await self.storage.stat_object(key, bucket=self.bucket)).size
            backup = self.backup.read_name(name, size=size)
            if backup is not None:
                found.append(backup)
        return sorted(found)

    async def prune(self, retention_days: int) -> RemotePrune:
        """Delete this database's expired backups from the bucket.

        Follows :meth:`DatabaseBackup.prune`: the age is the one in the name,
        only names the SDK writes count, and the newest complete backup of
        each kind stays however old it is.

        Args:
            retention_days (int): Age, in days, up to which backups stay.

        Returns:
            RemotePrune: The keys deleted and the ones refused.

        Raises:
            ValueError: When ``retention_days`` is negative.
            StorageError: When the store refuses the request or does not
                answer.
        """
        if retention_days < 0:
            raise ValueError("retention_days must be >= 0")
        keys = [
            f"{self.prefix}{backup.name}"
            for backup in expired_backups(await self.stored(), retention_days)
        ]
        if not keys:
            return RemotePrune(deleted=[], refused=[])
        errors = await self.storage.remove_objects(keys, bucket=self.bucket)
        refused = {error.key for error in errors}
        return RemotePrune(
            deleted=[key for key in keys if key not in refused],
            refused=[key for key in keys if key in refused],
        )

    async def fetch(self, key: str, directory: Path) -> Path:
        """Download one backup, readable by its owner only.

        Args:
            key (str): The whole object key, or only the file name, which is
                looked up under :attr:`prefix`.
            directory (Path): Where to write it, created if missing.

        Returns:
            Path: The file, with the name it has in the bucket.

        Raises:
            FileExistsError: When the file is already there.
            StorageObjectNotFoundError: When there is no such object.
            StorageError: When the store refuses or does not answer.
        """
        if "/" not in key:
            key = f"{self.prefix}{key}"
        directory.mkdir(mode=BACKUP_DIR_MODE, parents=True, exist_ok=True)
        dest = directory / key.rpartition("/")[2]
        chunks = await self.storage.stream_object(key, bucket=self.bucket)
        descriptor = os.open(
            dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, BACKUP_FILE_MODE
        )
        try:
            with os.fdopen(descriptor, "wb") as handle:
                async for chunk in chunks:
                    await asyncio.to_thread(handle.write, chunk)
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        return dest

    async def verify(self, *, timeout: float = DEFAULT_BACKUP_PROBE_TIMEOUT) -> None:
        """Write, list, read and delete a small object, as a backup will need to.

        Args:
            timeout (float): Seconds for the whole check. The S3 client keeps
                retrying a store that is down for longer than a startup can
                wait. Its thread is not interrupted, so a process that exits
                because of this check may take longer to end.

        Raises:
            BackupBucketError: When the bucket does not exist, the store does
                not answer in time, or the credential lacks one of those
                permissions. Says what failed, never an address or a
                credential.
        """
        key = f"{self.prefix}{BACKUP_PROBE_PREFIX}{uuid.uuid4().hex}"
        step = "writing to it"
        try:
            async with asyncio.timeout(timeout):
                await self.storage.put_object(
                    key, b"tempest backup probe", bucket=self.bucket
                )
                step = "listing it"
                await self.storage.list_objects(key, bucket=self.bucket)
                step = "reading from it"
                await self.storage.stat_object(key, bucket=self.bucket)
                step = "deleting from it"
                await self.storage.remove_object(key, bucket=self.bucket)
        except Exception as exc:
            raise BackupBucketError(
                f"BACKUP_BUCKET {self.bucket!r}: {step} failed with {_error_name(exc)}"
            ) from exc


def _error_name(exc: Exception) -> str:
    """Name a store failure without its message, which may carry an address.

    Args:
        exc (Exception): The failure.

    Returns:
        str: The class name, plus the S3 code when the store gave one.
    """
    code = getattr(exc, "s3_code", None)
    return f"{type(exc).__name__} ({code})" if code else type(exc).__name__


class BackupStepEnum(BaseStrEnum):
    """A step of :func:`run_backup`.

    Attributes:
        DUMP: Dumping the database.
        ARCHIVE: Archiving a folder.
        UPLOAD: Copying a file to the bucket.
        PRUNE_LOCAL: Applying the retention to the directory.
        PRUNE_REMOTE: Applying the retention to the bucket.
    """

    DUMP = "dump"
    ARCHIVE = "archive"
    UPLOAD = "upload"
    PRUNE_LOCAL = "prune_local"
    PRUNE_REMOTE = "prune_remote"


@dataclass(frozen=True, slots=True)
class BackupFailure:
    """One step that did not finish.

    Attributes:
        step (BackupStepEnum): Which step.
        target (str): The file, folder or bucket it was working on.
        error (Exception): What it raised.
    """

    step: BackupStepEnum
    target: str
    error: Exception


class BackupRunError(RuntimeError):
    """A backup run ended with failures.

    Attributes:
        failures (list[BackupFailure]): What failed.
    """

    def __init__(self, failures: Sequence[BackupFailure]) -> None:
        """Name the steps that failed.

        Args:
            failures (Sequence[BackupFailure]): What failed.
        """
        self.failures: list[BackupFailure] = list(failures)
        super().__init__(
            "backup run failed: "
            + "; ".join(
                f"{item.step.value} {item.target}: {_error_name(item.error)}"
                for item in self.failures
            )
        )


@dataclass(slots=True)
class BackupRunSummary:
    """What one run of the scheduled backup did.

    Attributes:
        enabled (bool): ``False`` when ``BACKUP_ENABLED`` is off and nothing
            ran.
        files (list[Path]): Files written. With ``keep_local=False`` the ones
            uploaded are gone from the disk.
        uploaded (list[str]): Object keys written.
        pruned (list[Path]): Local files deleted.
        pruned_remote (list[str]): Object keys deleted.
        failures (list[BackupFailure]): Steps that did not finish.
    """

    enabled: bool = True
    files: list[Path] = field(default_factory=list)
    uploaded: list[str] = field(default_factory=list)
    pruned: list[Path] = field(default_factory=list)
    pruned_remote: list[str] = field(default_factory=list)
    failures: list[BackupFailure] = field(default_factory=list)

    def raise_for_failures(self) -> None:
        """Turn failures into an exception, so the scheduler sees the job fail.

        Raises:
            BackupRunError: When any step failed.
        """
        if self.failures:
            raise BackupRunError(self.failures)


async def run_backup(
    database_url: str,
    *,
    dirs: Sequence[Path] | Mapping[str, Path] = (),
    storage: ObjectStorageClient | None = None,
    docker_container: str | None = None,
    enabled: bool = True,
    directory: str | Path = BACKUP_DIRECTORY,
    retention_days: int = DEFAULT_BACKUP_RETENTION_DAYS,
    bucket: str | None = None,
    prefix: str = "",
    remote_retention_days: int | None = None,
    keep_local: bool = True,
) -> BackupRunSummary:
    """Dump, archive, upload and prune, in that order.

    One step failing does not stop the others: each failure is logged at
    ``ERROR`` and returned in the summary. The local retention only runs after
    a dump that worked, whatever happened to the folders and the uploads, and
    the one in the bucket only when no step before it failed.

    Args:
        database_url (str): The application's ``DATABASE_URL``.
        dirs (Sequence[Path] | Mapping[str, Path]): Folders to archive too. A
            mapping gives each one its label, which two folders of the same
            name need.
        storage (ObjectStorageClient | None): The store. Needed with
            ``bucket``.
        docker_container (str | None): As in :class:`DatabaseBackup`.
        enabled (bool): ``False`` logs one line and does nothing.
        directory (str | Path): Where the files are written.
        retention_days (int): Days a file stays in ``directory``.
        bucket (str | None): The off-site bucket. ``None`` keeps backups local.
        prefix (str): Key prefix inside the bucket.
        remote_retention_days (int | None): Days an object stays in the
            bucket. ``None`` is ``retention_days``.
        keep_local (bool): ``False`` deletes each file once it is in the
            bucket.

    Returns:
        BackupRunSummary: What was done. Call
        :meth:`~BackupRunSummary.raise_for_failures` in a scheduled job.

    Raises:
        ValueError: When ``bucket`` is given without ``storage`` or is a
            public one. A configuration error, raised before the dump.
    """
    if not enabled:
        logger.info("Backup skipped: BACKUP_ENABLED is off.")
        return BackupRunSummary(enabled=False)
    backup = DatabaseBackup(
        database_url, docker_container=docker_container, directory=Path(directory)
    )
    shipper: BackupShipper | None = None
    if bucket is not None:
        if storage is None:
            raise ValueError("bucket needs storage=, the client that reaches it")
        shipper = BackupShipper(storage, backup, bucket=bucket, prefix=prefix)
    summary = BackupRunSummary()

    async def step(
        kind: BackupStepEnum, target: str, work: Callable[[], Awaitable[_ResultT]]
    ) -> _ResultT | None:
        """Run one step, recording a failure instead of raising it.

        Args:
            kind (BackupStepEnum): Which step.
            target (str): What it works on.
            work (Callable[[], Awaitable[_ResultT]]): The step.

        Returns:
            _ResultT | None: Its result, or ``None`` when it failed.
        """
        try:
            return await work()
        except Exception as exc:
            logger.exception("Backup step %s failed for %s", kind.value, target)
            summary.failures.append(BackupFailure(kind, target, exc))
            return None

    dump = await step(
        BackupStepEnum.DUMP, "database", partial(asyncio.to_thread, backup.backup)
    )
    if dump is not None:
        summary.files.append(dump)
    folders: list[tuple[str | None, Path]] = (
        [*dirs.items()]
        if isinstance(dirs, Mapping)
        else [(None, folder) for folder in dirs]
    )
    for label, folder in folders:
        archive = await step(
            BackupStepEnum.ARCHIVE,
            str(folder),
            partial(asyncio.to_thread, backup.backup_dir, folder, label=label),
        )
        if archive is not None:
            summary.files.append(archive)
    if shipper is not None:
        for file in summary.files:
            key = await step(
                BackupStepEnum.UPLOAD,
                file.name,
                partial(shipper.ship, file, keep_local=keep_local),
            )
            if key is not None:
                summary.uploaded.append(key)
        if not summary.failures:
            result = await step(
                BackupStepEnum.PRUNE_REMOTE,
                shipper.bucket,
                partial(
                    shipper.prune,
                    retention_days
                    if remote_retention_days is None
                    else remote_retention_days,
                ),
            )
            if result is not None:
                summary.pruned_remote = result.deleted
                for key in result.refused:
                    logger.error("The bucket refused to delete %s", key)
                summary.failures.extend(
                    BackupFailure(
                        BackupStepEnum.PRUNE_REMOTE,
                        key,
                        PermissionError("the store refused to delete it"),
                    )
                    for key in result.refused
                )
    if dump is not None:
        pruned = await step(
            BackupStepEnum.PRUNE_LOCAL,
            str(directory),
            partial(asyncio.to_thread, backup.prune, retention_days),
        )
        summary.pruned = pruned or []
    logger.info(
        "Backup finished: %d written, %d uploaded, %d + %d pruned, %d failure(s).",
        len(summary.files),
        len(summary.uploaded),
        len(summary.pruned),
        len(summary.pruned_remote),
        len(summary.failures),
    )
    return summary


async def run_scheduled_backup(
    settings: BackupSettings,
    database_url: str,
    *,
    dirs: Sequence[Path] | Mapping[str, Path] = (),
    storage: ObjectStorageClient | None = None,
    docker_container: str | None = None,
) -> BackupRunSummary:
    """Run :func:`run_backup` the way ``BACKUP_*`` says.

    Args:
        settings (BackupSettings): The application's settings. With a
            ``BACKUP_BUCKET`` they also compose ``StorageSettings``.
        database_url (str): The application's ``DATABASE_URL``.
        dirs (Sequence[Path] | Mapping[str, Path]): As in :func:`run_backup`.
        storage (ObjectStorageClient | None): The store. ``None`` builds it
            with ``settings.build_storage_client()``, only when needed.
        docker_container (str | None): As in :class:`DatabaseBackup`.

    Returns:
        BackupRunSummary: What was done.

    Raises:
        ValueError: When the bucket is a public one.
        RuntimeError: When there is a bucket and the settings compose no
            ``StorageSettings``.
        ImportError: With an S3 store and no ``[s3]`` extra.
    """
    if storage is None and settings.BACKUP_ENABLED and settings.BACKUP_BUCKET:
        storage = settings.build_backup_storage()
    return await run_backup(
        database_url,
        dirs=dirs,
        storage=storage,
        docker_container=docker_container,
        **settings.backup_kwargs(),
    )


__all__: list[str] = [
    "BACKUP_PROBE_PREFIX",
    "DEFAULT_BACKUP_PROBE_TIMEOUT",
    "DEFAULT_BACKUP_RETENTION_DAYS",
    "BackupBucketError",
    "BackupFailure",
    "BackupRunError",
    "BackupRunSummary",
    "BackupShipper",
    "BackupStepEnum",
    "BackupUploadError",
    "RemotePrune",
    "run_backup",
    "run_scheduled_backup",
]

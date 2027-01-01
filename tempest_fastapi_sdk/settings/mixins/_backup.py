"""The scheduled database backup's settings mixin."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from pydantic import Field

from tempest_fastapi_sdk.settings.base import BaseAppSettings, in_production
from tempest_fastapi_sdk.settings.kwargs import BackupKwargs

if TYPE_CHECKING:
    from tempest_fastapi_sdk.storage import ObjectStorageClient

logger: logging.Logger = logging.getLogger(__name__)


class BackupSettings(BaseAppSettings):
    """Scheduled database backup, with an optional copy in a bucket.

    Consumed by :func:`tempest_fastapi_sdk.db.run_scheduled_backup`. The
    bucket is reached with the credentials of
    :class:`~tempest_fastapi_sdk.settings.StorageSettings`, its own key in
    ``STORAGE_BUCKET_CREDENTIALS`` included, so compose both when
    ``BACKUP_BUCKET`` is set.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        BACKUP_ENABLED (bool): Master switch of the scheduled backup. Off, it
            logs one line and does nothing. Default: ``False``.
        BACKUP_DIR (str): Local folder the files are written to. Default:
            ``"backups"``.
        BACKUP_RETENTION_DAYS (int): Days a file stays in ``BACKUP_DIR``.
            Default: ``14``.
        BACKUP_BUCKET (str | None): Bucket the files are copied to. Use one
            just for backups, and private. Default: ``None`` (local only).
        BACKUP_PREFIX (str): Key prefix in the bucket, such as
            ``"prod/postgres/"``. Databases of the same name that share the
            bucket need one each, or the retention of one deletes the
            backups of the other. Default: ``""``.
        BACKUP_REMOTE_RETENTION_DAYS (int | None): Days an object stays in
            the bucket. Default: ``None``, which is ``BACKUP_RETENTION_DAYS``.
        BACKUP_KEEP_LOCAL (bool): Keep the local file once it is in the
            bucket. An upload that fails keeps it either way. Default:
            ``True``.
    """

    BACKUP_ENABLED: bool = Field(
        default=False,
        title="Scheduled backup enabled",
        description="Master switch. Off, the scheduled backup does nothing.",
        examples=[True, False],
    )
    BACKUP_DIR: str = Field(
        default="backups",
        min_length=1,
        title="Backup directory",
        description="Local folder the dumps and archives are written to.",
        examples=["backups", "/var/backups/app"],
    )
    BACKUP_RETENTION_DAYS: int = Field(
        default=14,
        ge=0,
        title="Local retention in days",
        description=(
            "Days a file stays in ``BACKUP_DIR``. The newest of each kind "
            "stays however old it is."
        ),
        examples=[7, 14, 30],
    )
    BACKUP_BUCKET: str | None = Field(
        default=None,
        title="Off-site bucket",
        description=(
            "Private bucket the files are copied to, reached with the "
            "``STORAGE_*`` credentials. Unset keeps backups local."
        ),
        examples=["app-backups"],
    )
    BACKUP_PREFIX: str = Field(
        default="",
        title="Key prefix in the bucket",
        description=(
            "Prefix of every object key; the final slash is optional. Databases "
            "of the same name sharing the bucket need one each."
        ),
        examples=["", "prod/postgres/"],
    )
    BACKUP_REMOTE_RETENTION_DAYS: int | None = Field(
        default=None,
        ge=0,
        title="Bucket retention in days",
        description=(
            "Days an object stays in the bucket. Unset uses ``BACKUP_RETENTION_DAYS``."
        ),
        examples=[30, 90],
    )
    BACKUP_KEEP_LOCAL: bool = Field(
        default=True,
        title="Keep the local copy",
        description=(
            "Keep the local file after it reaches the bucket. A failed upload "
            "keeps it either way."
        ),
        examples=[True, False],
    )

    def backup_kwargs(self) -> BackupKwargs:
        """Map these settings onto :func:`~tempest_fastapi_sdk.db.run_backup`.

        Returns:
            BackupKwargs: Keyword arguments ready to splat into
            ``run_backup(url, storage=client, **settings.backup_kwargs())``.
        """
        remote = self.BACKUP_REMOTE_RETENTION_DAYS
        return {
            "enabled": self.BACKUP_ENABLED,
            "directory": self.BACKUP_DIR,
            "retention_days": self.BACKUP_RETENTION_DAYS,
            "bucket": self.BACKUP_BUCKET or None,
            "prefix": self.BACKUP_PREFIX,
            "remote_retention_days": (
                self.BACKUP_RETENTION_DAYS if remote is None else remote
            ),
            "keep_local": self.BACKUP_KEEP_LOCAL,
        }

    def build_backup_storage(self) -> ObjectStorageClient:
        """Build the client that reaches ``BACKUP_BUCKET``.

        Returns:
            ObjectStorageClient: ``build_storage_client()`` of the composed
            ``StorageSettings``.

        Raises:
            RuntimeError: When the settings compose no ``StorageSettings``.
            ImportError: With an S3 store and no ``[s3]`` extra.
        """
        build = getattr(self, "build_storage_client", None)
        if build is None:
            raise RuntimeError(
                "BACKUP_BUCKET needs an object store: compose StorageSettings "
                "into the same Settings class."
            )
        client: ObjectStorageClient = build()
        return client

    async def verify_backup_bucket(
        self, client: ObjectStorageClient | None = None
    ) -> bool:
        """Check at startup that the bucket can receive a backup.

        Call it in the app's lifespan. Writes one small object under the
        prefix, lists it, reads it and deletes it. Does nothing with
        ``BACKUP_ENABLED`` off or no ``BACKUP_BUCKET``.

        Compose ``EnvironmentSettings``, or override :meth:`is_production`:
        without either, a problem is only logged.

        It is not part of :meth:`production_violations` because that runs
        while the settings are built, where there is no event loop to reach
        the store from.

        Args:
            client (ObjectStorageClient | None): The client the service uses.
                ``None`` builds one.

        Returns:
            bool: ``False`` when the bucket is missing or not writable outside
            production, where the problem is logged at ``ERROR``.

        Raises:
            BackupBucketError: In production (:meth:`is_production`), when the bucket is
                missing or not writable.
            ValueError: When the bucket is a public one.
            RuntimeError: When the settings compose no ``StorageSettings``.
        """
        if not self.BACKUP_ENABLED or not self.BACKUP_BUCKET:
            return True
        from tempest_fastapi_sdk.db.backup import DatabaseBackup
        from tempest_fastapi_sdk.db.backup_shipping import (
            BackupBucketError,
            BackupShipper,
        )

        shipper = BackupShipper(
            self.build_backup_storage() if client is None else client,
            DatabaseBackup("sqlite:///unused.db"),
            bucket=self.BACKUP_BUCKET,
            prefix=self.BACKUP_PREFIX,
        )
        try:
            await shipper.verify()
        except BackupBucketError as exc:
            if in_production(self):
                raise
            logger.error("%s", exc)
            return False
        return True

    def production_violations(self) -> list[str]:
        """Refuse an off-site backup that could never leave the server.

        Returns:
            list[str]: The parent's entries plus one when ``BACKUP_BUCKET``
            has no object store behind it, and one when it is public.
        """
        violations: list[str] = super().production_violations()
        if not self.BACKUP_ENABLED or not self.BACKUP_BUCKET:
            return violations
        if not getattr(self, "STORAGE_ENABLED", False):
            violations.append(
                "BACKUP_BUCKET: needs StorageSettings with STORAGE_ENABLED on"
            )
        if getattr(self, "STORAGE_BACKEND", None) == "local":
            violations.append(
                "BACKUP_BUCKET: STORAGE_BACKEND=local keeps the copy on this server"
            )
        if self.BACKUP_BUCKET in getattr(self, "STORAGE_PUBLIC_BUCKETS", ()):
            violations.append("BACKUP_BUCKET: is listed in STORAGE_PUBLIC_BUCKETS")
        return violations


__all__: list[str] = [
    "BackupSettings",
]

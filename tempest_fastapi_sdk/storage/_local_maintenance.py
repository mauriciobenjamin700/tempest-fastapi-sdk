"""Listing, removal and re-encryption methods of the local object store.

:class:`~tempest_fastapi_sdk.storage.local_client.LocalObjectStorageClient`
inherits them from :class:`_LocalMaintenanceMixin`.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import (
    Iterable,
)
from pathlib import Path
from typing import TYPE_CHECKING

from tempest_fastapi_sdk.storage._local_base import (
    _META_DIR,
    _OBJECTS_DIR,
    LOCAL_STORAGE_CHUNK_SIZE,
    _LocalClientSurface,
    _ObjectMeta,
    _segment_ok,
)
from tempest_fastapi_sdk.storage.local_crypto import (
    EncryptedHeader,
    LocalObjectCipher,
)
from tempest_fastapi_sdk.storage.minio_client import ObjectDeleteError

if TYPE_CHECKING:
    pass


class _LocalMaintenanceMixin(_LocalClientSurface):
    """List and remove objects and buckets, and (re)encrypt stored files."""

    def _list_sync(self, prefix: str, bucket: str | None, recursive: bool) -> list[str]:
        """List keys under ``prefix``; the blocking half of :meth:`list_objects`.

        Args:
            prefix (str): Key prefix.
            bucket (str | None): Bucket; ``None`` for the default.
            recursive (bool): Descend into "subdirectories".

        Returns:
            list[str]: The matching keys, sorted. A non-recursive prefix
            whose directory part holds an empty, ``.``, ``..``, backslash or
            NUL segment, or that resolves outside the bucket (a symlink
            included), matches nothing — like a string prefix on S3, where
            ``../`` is just characters no key starts with.
        """
        root = self.base_dir / _OBJECTS_DIR / self._bucket(bucket)
        if not root.is_dir():
            return []
        found: list[str] = []
        if recursive:
            for path in root.rglob("*"):
                if path.is_file():
                    key = path.relative_to(root).as_posix()
                    if key.startswith(prefix):
                        found.append(key)
            return sorted(found)
        directory, _, _ = prefix.rpartition("/")
        if directory and (
            directory.startswith("/")
            or not all(_segment_ok(part) for part in directory.split("/"))
        ):
            return []
        resolved_root = root.resolve()
        level = (resolved_root / directory).resolve() if directory else resolved_root
        if level != resolved_root and resolved_root not in level.parents:
            return []
        if not level.is_dir():
            return []
        for path in level.iterdir():
            key = path.relative_to(resolved_root).as_posix()
            if path.is_dir():
                key += "/"
            if key.startswith(prefix):
                found.append(key)
        return sorted(found)

    async def list_objects(
        self,
        prefix: str = "",
        *,
        bucket: str | None = None,
        recursive: bool = True,
    ) -> list[str]:
        """List object keys under ``prefix``, sorted.

        Args:
            prefix (str): Prefix filter.
            bucket (str | None): Source bucket.
            recursive (bool): ``True`` (default) lists every key under the
                prefix; ``False`` lists one level, with each "subdirectory"
                as a key ending in ``/`` — as S3 answers.

        Returns:
            list[str]: The matching keys; ``[]`` for an empty or unknown
            bucket.

        Raises:
            ValueError: When the bucket is invalid.
            IntegrationDisabledException: When built with ``enabled=False``.
        """
        self._check_enabled()
        return await asyncio.to_thread(self._list_sync, prefix, bucket, recursive)

    def _prune(self, path: Path, stop: Path) -> None:
        """Remove empty parent directories of ``path`` up to ``stop``.

        Args:
            path (Path): A file that was just removed.
            stop (Path): Directory never removed (the bucket root).
        """
        parent = path.parent
        while parent != stop and stop in parent.parents:
            try:
                parent.rmdir()
            except OSError:
                return
            parent = parent.parent

    def _remove_sync(self, key: str, bucket: str | None) -> None:
        """Delete one object and its metadata; missing is not an error.

        Args:
            key (str): Object key.
            bucket (str | None): Bucket; ``None`` for the default.
        """
        target = self._bucket(bucket)
        path = self.object_path(key, bucket=bucket)
        meta = self._meta_path(key, bucket)
        path.unlink(missing_ok=True)
        meta.unlink(missing_ok=True)
        self._prune(path, (self.base_dir / _OBJECTS_DIR / target).resolve())
        self._prune(meta, (self.base_dir / _META_DIR / target).resolve())

    async def remove_object(
        self,
        key: str,
        *,
        bucket: str | None = None,
        version_id: str | None = None,
    ) -> None:
        """Delete one object; a missing key is not an error, as on S3.

        Args:
            key (str): Object key.
            bucket (str | None): Target bucket.
            version_id (str | None): Accepted for signature parity; a disk
                keeps no versions.

        Raises:
            ValueError: When the bucket or key is invalid.
            OSError: When the file cannot be removed (permissions).
            IntegrationDisabledException: When built with ``enabled=False``.
        """
        del version_id
        self._check_enabled()
        await asyncio.to_thread(self._remove_sync, key, bucket)

    def _remove_many_sync(
        self,
        keys: Iterable[str],
        bucket: str | None,
    ) -> list[ObjectDeleteError]:
        """Delete many objects; the blocking half of :meth:`remove_objects`.

        Args:
            keys (Iterable[str]): Object keys; duplicates collapse.
            bucket (str | None): Bucket; ``None`` for the default.

        Returns:
            list[ObjectDeleteError]: One entry per key that was not deleted.
        """
        errors: list[ObjectDeleteError] = []
        for key in dict.fromkeys(keys):
            try:
                self._remove_sync(key, bucket)
            except PermissionError as exc:
                errors.append(ObjectDeleteError(key, "AccessDenied", str(exc)))
            except (OSError, ValueError) as exc:
                errors.append(ObjectDeleteError(key, "InternalError", str(exc)))
        return errors

    async def remove_objects(
        self,
        keys: Iterable[str],
        *,
        bucket: str | None = None,
    ) -> list[ObjectDeleteError]:
        """Delete many objects, reporting the ones that could not go.

        Args:
            keys (Iterable[str]): Object keys; duplicates collapse.
            bucket (str | None): Target bucket.

        Returns:
            list[ObjectDeleteError]: ``AccessDenied`` for a permission error,
            ``InternalError`` for any other failure (an invalid key
            included); those objects stay. Empty when all were deleted.

        Raises:
            IntegrationDisabledException: When built with ``enabled=False``.
        """
        self._check_enabled()
        return await asyncio.to_thread(self._remove_many_sync, list(keys), bucket)

    def _require_cipher(self) -> LocalObjectCipher:
        """Return the key ring, refusing a store without one.

        Returns:
            LocalObjectCipher: The ring.

        Raises:
            ValueError: When the client has no ``encryption_keys``.
        """
        if self._cipher is None:
            raise ValueError("this store has no encryption_keys to encrypt with")
        return self._cipher

    def _rewrite_sync(self, key: str, bucket: str | None, *, rotate: bool) -> bool:
        """Rewrite one object sealed with the write key, when it needs it.

        The new file is built in ``tmp/`` and swapped in only if the object
        did not change while it was read (same inode, size and modification
        time); a concurrent write wins and the object is left for the next
        run. The check and the swap are two steps, so a write landing between
        them is lost: run the migration while nothing writes.

        Args:
            key (str): Object key.
            bucket (str | None): Bucket; ``None`` for the default.
            rotate (bool): ``True`` rewrites an object sealed with another
                key; ``False`` encrypts a plaintext object.

        Returns:
            bool: ``True`` when the object was rewritten.

        Raises:
            StorageIntegrityException: When an object to rotate fails to
                decrypt; nothing is written for it.
        """
        cipher = self._require_cipher()
        path = self.object_path(key, bucket=bucket)
        try:
            handle = path.open("rb")
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            return False
        with handle:
            before = os.fstat(handle.fileno())
            header = EncryptedHeader.read(handle)
            source: Iterable[bytes]
            if rotate:
                if header is None or header.key_id == cipher.write_key_id:
                    return False
                source = cipher.reader(
                    handle,
                    header,
                    file_size=before.st_size,
                    object_name=self._object_name(key, bucket),
                ).iter_range(0, None)
            else:
                if header is not None:
                    return False
                source = iter(lambda: handle.read(LOCAL_STORAGE_CHUNK_SIZE), b"")
            meta = self._read_meta(key, bucket)
            out, temp = self._temp_file()
            try:
                writer = self._writer(out, key, bucket)
                try:
                    for chunk in source:
                        writer.write(chunk)
                    etag = writer.finish()
                finally:
                    writer.close()
                try:
                    after = path.stat()
                except FileNotFoundError:
                    return False
                if (after.st_ino, after.st_size, after.st_mtime_ns) != (
                    before.st_ino,
                    before.st_size,
                    before.st_mtime_ns,
                ):
                    return False
                self._commit(
                    temp,
                    key=key,
                    bucket=bucket,
                    meta=_ObjectMeta(
                        meta.content_type
                        if meta is not None
                        else "application/octet-stream",
                        dict(meta.metadata) if meta is not None else {},
                        etag,
                    ),
                )
            finally:
                temp.unlink(missing_ok=True)
        return True

    def _rewrite_all_sync(
        self, prefix: str, bucket: str | None, *, rotate: bool
    ) -> int:
        """Run :meth:`_rewrite_sync` over every key under ``prefix``.

        Args:
            prefix (str): Key prefix.
            bucket (str | None): Bucket; ``None`` for the default.
            rotate (bool): Forwarded to :meth:`_rewrite_sync`.

        Returns:
            int: Objects rewritten.
        """
        self._require_cipher()
        return sum(
            self._rewrite_sync(key, bucket, rotate=rotate)
            for key in self._list_sync(prefix, bucket, True)
        )

    async def encrypt_existing(
        self,
        prefix: str = "",
        *,
        bucket: str | None = None,
    ) -> int:
        """Encrypt every plaintext object under ``prefix`` with the write key.

        The migration of a store that held files before ``encryption_keys``
        was set. Idempotent: an object that already has the encrypted header
        is skipped, so running it twice — or after an interrupted run —
        rewrites nothing that is done. Content type and metadata are kept;
        the ETag becomes the MD5 of the encrypted file. Runs whether
        ``allow_plaintext_read`` is on or off.

        Args:
            prefix (str): Only keys starting with it. Default: all.
            bucket (str | None): Bucket; ``None`` for the default. Use
                :meth:`list_buckets` to cover every bucket.

        Returns:
            int: Objects encrypted by this call.

        Raises:
            ValueError: When the client has no ``encryption_keys``, or the
                bucket is invalid.
            OSError: When a file cannot be read or written.
            IntegrationDisabledException: When built with ``enabled=False``.
        """
        self._check_enabled()
        return await asyncio.to_thread(
            self._rewrite_all_sync, prefix, bucket, rotate=False
        )

    async def reencrypt(
        self,
        prefix: str = "",
        *,
        bucket: str | None = None,
    ) -> int:
        """Rewrite every object sealed with an older key under the write key.

        The second half of a key rotation: put the new key first in
        ``encryption_keys`` (writes switch to it at once, reads keep working
        with the old one), run this, then drop the old key. Idempotent: an
        object already under the write key is skipped, and so is a plaintext
        one (:meth:`encrypt_existing` handles those). An object that fails to
        decrypt stops the run with the error, before anything is written for
        it.

        Args:
            prefix (str): Only keys starting with it. Default: all.
            bucket (str | None): Bucket; ``None`` for the default.

        Returns:
            int: Objects rewritten by this call.

        Raises:
            ValueError: When the client has no ``encryption_keys``, or the
                bucket is invalid.
            StorageIntegrityException: When an object fails to decrypt —
                its key is no longer in the ring, or the file is damaged.
            OSError: When a file cannot be read or written.
            IntegrationDisabledException: When built with ``enabled=False``.
        """
        self._check_enabled()
        return await asyncio.to_thread(
            self._rewrite_all_sync, prefix, bucket, rotate=True
        )

    def _list_buckets_sync(self) -> list[str]:
        """List bucket directories; the blocking half of :meth:`list_buckets`.

        Returns:
            list[str]: Bucket names, sorted.
        """
        root = self.base_dir / _OBJECTS_DIR
        return sorted(
            path.name
            for path in root.iterdir()
            if path.is_dir() and not path.name.startswith(".")
        )

    async def list_buckets(self) -> list[str]:
        """List the buckets that hold at least one directory on disk.

        Returns:
            list[str]: Bucket names, sorted; ``[]`` for an empty store.

        Raises:
            IntegrationDisabledException: When built with ``enabled=False``.
        """
        self._check_enabled()
        return await asyncio.to_thread(self._list_buckets_sync)

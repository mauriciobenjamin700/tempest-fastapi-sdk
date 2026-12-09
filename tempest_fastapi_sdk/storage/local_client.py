"""Object storage on the local filesystem, with signed links to the app's routes.

:class:`LocalObjectStorageClient` speaks the same calls
:class:`~tempest_fastapi_sdk.privacy.SubjectObjectStorage` makes on
:class:`~tempest_fastapi_sdk.storage.AsyncMinIOClient` — put, stat, stream,
list, remove, presign — but keeps every object in a directory of the server.
A bucket is a subdirectory; a key is a path below it.

What an S3 store gives by itself has to be rebuilt on a disk:

* **Presigned URLs.** A disk has no endpoint the browser can reach, so a
  "presigned" URL points at the **app**: ``<public_url><route_prefix>/
  <bucket>/<key>?expires=...&signature=...``, signed with
  :func:`~tempest_fastapi_sdk.utils.sign_path`.
  :func:`~tempest_fastapi_sdk.storage.make_local_storage_router` serves those
  routes. Download and upload links are signed for different purposes, so a
  download link never accepts a ``PUT``.
* **Atomic writes.** Every write lands in a temporary file under the base
  directory and is moved into place with :func:`os.replace`, so a reader
  sees the old object or the new one, never half of one.
* **Object metadata.** Content type, user metadata and the ETag (MD5 of the
  bytes, what S3 answers for a single-part upload) live in a JSON file in a
  separate tree, so listing a bucket never returns them.

Layout under ``base_dir``::

    objects/<bucket>/<key>              the bytes
    meta/<bucket>/<key>.meta.json       content type, metadata, ETag
    tmp/                                in-flight writes

With ``encryption_keys`` the bytes are sealed at rest: every write path
(``put_object``, ``write_stream`` and the signed ``PUT``/``POST`` routes)
encrypts with AES-256-GCM in blocks, and every read path (``stream_object``,
``download_response``, the signed ``GET``, a ``Range`` included) decrypts
only the blocks it serves. The format lives in
:mod:`tempest_fastapi_sdk.storage.local_crypto`. Without keys nothing
changes.

A missing object raises :class:`LocalObjectNotFoundError`, a
:class:`FileNotFoundError` carrying ``code = "NoSuchKey"`` — the code S3
answers — so code that branches on the S3 code keeps working.

Every blocking call runs in :func:`asyncio.to_thread`; no extra is needed.
The store is for **one host**: two app instances on different machines do
not see each other's files. Processes on the same host (an API and a worker
container) share it by mounting the same directory.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from collections.abc import (
    AsyncIterator,
    Mapping,
)
from pathlib import Path
from typing import IO, TYPE_CHECKING, BinaryIO

from tempest_fastapi_sdk.exceptions.integration import IntegrationDisabledException
from tempest_fastapi_sdk.settings.mixins import (
    DEFAULT_LOCAL_MAX_UPLOAD_BYTES,
    DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX,
)
from tempest_fastapi_sdk.storage._local_base import (
    _META_DIR,
    _OBJECTS_DIR,
    _TMP_DIR,
    _ObjectMeta,
    _ObjectWriter,
    _segment_ok,
)
from tempest_fastapi_sdk.storage._local_base import (
    LOCAL_GET_LINK_PARAMS as LOCAL_GET_LINK_PARAMS,
)
from tempest_fastapi_sdk.storage._local_base import (
    LOCAL_META_SUFFIX as LOCAL_META_SUFFIX,
)
from tempest_fastapi_sdk.storage._local_base import (
    LOCAL_POST_LINK_PARAMS as LOCAL_POST_LINK_PARAMS,
)
from tempest_fastapi_sdk.storage._local_base import (
    LOCAL_PRESIGN_MAX_EXPIRES as LOCAL_PRESIGN_MAX_EXPIRES,
)
from tempest_fastapi_sdk.storage._local_base import (
    LOCAL_STORAGE_CHUNK_SIZE as LOCAL_STORAGE_CHUNK_SIZE,
)
from tempest_fastapi_sdk.storage._local_base import (
    LOCAL_STORAGE_GET_PURPOSE as LOCAL_STORAGE_GET_PURPOSE,
)
from tempest_fastapi_sdk.storage._local_base import (
    LOCAL_STORAGE_POST_PURPOSE as LOCAL_STORAGE_POST_PURPOSE,
)
from tempest_fastapi_sdk.storage._local_base import (
    LOCAL_STORAGE_PUT_PURPOSE as LOCAL_STORAGE_PUT_PURPOSE,
)
from tempest_fastapi_sdk.storage._local_base import (
    LocalObjectNotFoundError as LocalObjectNotFoundError,
)
from tempest_fastapi_sdk.storage._local_base import (
    bound_purpose as bound_purpose,
)
from tempest_fastapi_sdk.storage._local_links import _LocalLinksMixin
from tempest_fastapi_sdk.storage._local_maintenance import _LocalMaintenanceMixin
from tempest_fastapi_sdk.storage._local_read import _LocalReadMixin
from tempest_fastapi_sdk.storage.local_crypto import (
    LocalObjectCipher,
    check_encryption_keys,
)

if TYPE_CHECKING:
    pass


class LocalObjectStorageClient(
    _LocalLinksMixin, _LocalReadMixin, _LocalMaintenanceMixin
):
    """Object storage in a local directory, with signed links to the app.

    Satisfies :class:`~tempest_fastapi_sdk.privacy.SubjectStorageClient`, so
    it drops in where :class:`~tempest_fastapi_sdk.storage.AsyncMinIOClient`
    goes under :class:`~tempest_fastapi_sdk.privacy.SubjectObjectStorage`.

    Example:

        >>> client = LocalObjectStorageClient(
        ...     "/var/lib/app/storage",
        ...     public_url="https://api.example.com",
        ...     signing_secret=settings.JWT_SECRET.get_secret_value(),
        ... )
        >>> await client.put_object("a.txt", b"hi", content_type="text/plain")
        '49f68a5c8493ec2c0bf489821c21fc3b'
        >>> await client.presigned_get_url("a.txt")
        'https://api.example.com/storage/uploads/a.txt?expires=...&signature=...'

    Attributes:
        base_dir (Path): Resolved root of the store.
        public_url (str): Scheme and host the links start with, no trailing
            slash.
        route_prefix (str): Path the signed routes live under.
        default_bucket (str): Bucket used when a call passes none.
        max_upload_bytes (int): Largest body the signed ``PUT`` accepts.
        enabled (bool): ``False`` makes every operation raise
            :class:`~tempest_fastapi_sdk.exceptions.IntegrationDisabledException`.
        allow_plaintext_read (bool): Whether an object without the encrypted
            header is served as plaintext while encryption is on.
    """

    def __init__(
        self,
        base_dir: Path | str,
        *,
        public_url: str,
        signing_secret: str,
        default_bucket: str = "uploads",
        route_prefix: str = DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX,
        max_upload_bytes: int = DEFAULT_LOCAL_MAX_UPLOAD_BYTES,
        enabled: bool = True,
        encryption_keys: Mapping[str, bytes] | None = None,
        allow_plaintext_read: bool = False,
    ) -> None:
        """Create the store's directories and keep the signing material.

        Args:
            base_dir (Path | str): Root directory of the store. Created with
                its parents when missing.
            public_url (str): Scheme and host the browser reaches the app
                at (``"https://api.example.com"``). A trailing slash is
                stripped.
            signing_secret (str): Secret the links are signed with. Domain
                separation makes reusing ``JWT_SECRET`` safe.
            default_bucket (str): Bucket used when a call passes none.
                Default ``"uploads"``.
            route_prefix (str): Path the signed routes are mounted at, as the
                app sees it in ``request.scope["path"]`` — include any parent
                prefix (``"/api/storage"``). Must start with ``/`` and not
                be the root ``/``.
            max_upload_bytes (int): Largest body the signed ``PUT`` accepts.
                Default 25 MiB.
            enabled (bool): ``False`` builds a client for an integration
                switched off by ``STORAGE_ENABLED=false``: no directory is
                created and every operation raises
                :class:`~tempest_fastapi_sdk.exceptions.IntegrationDisabledException`
                (``503``). Default ``True``.
            encryption_keys (Mapping[str, bytes] | None): Key id to 32-byte
                AES-256 key. Set, every object written is encrypted at rest
                with the **first** key (insertion order), and an object is
                read with whichever key its header names — put a new key
                first to rotate, and keep the old ones until
                :meth:`reencrypt` ran. ``None`` or empty (default) stores
                plaintext, exactly as before. Needs ``cryptography`` (the
                ``[storage-encryption]`` extra).
            allow_plaintext_read (bool): With ``encryption_keys``, serve an
                object that has no encrypted header as plaintext — for a
                store that held files before encryption was switched on,
                until :meth:`encrypt_existing` converted them. ``False``
                (default) refuses such a file with
                :class:`~tempest_fastapi_sdk.exceptions.StorageIntegrityException`.
                Ignored without keys.

        Raises:
            ValueError: When ``public_url`` has no ``http(s)://`` scheme,
                ``route_prefix`` does not start with ``/`` or is the root
                path ``/``, the default
                bucket is not a single valid segment, ``max_upload_bytes``
                is not positive, ``signing_secret`` is empty (only
                checked when ``enabled``), or a key id or key in
                ``encryption_keys`` is malformed.
            ImportError: When ``encryption_keys`` is set on an enabled
                client and ``cryptography`` is not installed.
        """
        cleaned_url = public_url.rstrip("/")
        if not cleaned_url.startswith(("http://", "https://")):
            raise ValueError(
                f"public_url must start with http:// or https://, got {public_url!r}"
            )
        cleaned_prefix = route_prefix.rstrip("/")
        if not route_prefix.startswith("/"):
            raise ValueError(f"route_prefix must start with '/', got {route_prefix!r}")
        if not cleaned_prefix:
            raise ValueError(
                f"route_prefix cannot be the root path, got {route_prefix!r}: "
                "mount the signed routes under a sub-path such as '/storage'"
            )
        if max_upload_bytes < 1:
            raise ValueError("max_upload_bytes must be at least 1")
        self._check_bucket(default_bucket)
        self.base_dir: Path = Path(base_dir).resolve()
        self.public_url: str = cleaned_url
        self.route_prefix: str = cleaned_prefix
        self.default_bucket: str = default_bucket
        self.max_upload_bytes: int = max_upload_bytes
        self.enabled: bool = enabled
        self.allow_plaintext_read: bool = allow_plaintext_read
        self._secret: str = signing_secret
        keys = check_encryption_keys(encryption_keys or {})
        self._cipher: LocalObjectCipher | None = None
        if not enabled:
            return
        if not signing_secret:
            raise ValueError("signing_secret must be a non-empty string")
        if keys:
            self._cipher = LocalObjectCipher(keys)
        for name in (_OBJECTS_DIR, _META_DIR, _TMP_DIR):
            (self.base_dir / name).mkdir(parents=True, exist_ok=True)

    @property
    def encrypted(self) -> bool:
        """Whether objects are written encrypted at rest.

        Returns:
            bool: ``True`` when the client holds ``encryption_keys``.
        """
        return self._cipher is not None

    @property
    def write_key_id(self) -> str | None:
        """Id of the key new objects are sealed with.

        Returns:
            str | None: The first id of ``encryption_keys``; ``None``
            without encryption.
        """
        return self._cipher.write_key_id if self._cipher is not None else None

    def _object_name(self, key: str, bucket: str | None) -> str:
        """Name an object as its encrypted blocks are bound to it.

        Args:
            key (str): Object key.
            bucket (str | None): Bucket; ``None`` for the default.

        Returns:
            str: ``<bucket>/<key>``.
        """
        return f"{self._bucket(bucket)}/{key}"

    def _writer(self, out: IO[bytes], key: str, bucket: str | None) -> _ObjectWriter:
        """Wrap a temporary file in the writer this store needs.

        Args:
            out (IO[bytes]): The open temporary file.
            key (str): Object key.
            bucket (str | None): Bucket; ``None`` for the default.

        Returns:
            _ObjectWriter: A sealing writer with ``encryption_keys``, a
            plain one without.
        """
        encryptor = (
            self._cipher.encryptor(self._object_name(key, bucket))
            if self._cipher is not None
            else None
        )
        return _ObjectWriter(out, encryptor)

    def _check_enabled(self) -> None:
        """Refuse the call when the integration is switched off.

        Raises:
            IntegrationDisabledException: When built with ``enabled=False``.
        """
        if not self.enabled:
            raise IntegrationDisabledException("storage")

    @staticmethod
    def _check_bucket(bucket: str) -> str:
        """Validate a bucket name.

        Args:
            bucket (str): The candidate bucket.

        Returns:
            str: ``bucket`` unchanged.

        Raises:
            ValueError: When it is not a single valid path segment, or starts
                with ``.``.
        """
        if "/" in bucket or bucket.startswith(".") or not _segment_ok(bucket):
            raise ValueError(f"invalid bucket name {bucket!r}")
        return bucket

    @staticmethod
    def check_key(key: str) -> str:
        """Validate an object key.

        Args:
            key (str): The candidate key, ``/``-separated.

        Returns:
            str: ``key`` unchanged.

        Raises:
            ValueError: When the key is empty, starts with ``/``, or holds an
                empty, ``.``, ``..`` or metadata-suffixed segment, a
                backslash or a NUL — anything that could leave the bucket.
        """
        if (
            not key
            or key.startswith("/")
            or not all(_segment_ok(part) for part in key.split("/"))
        ):
            raise ValueError(f"invalid object key {key!r}")
        return key

    def _bucket(self, bucket: str | None) -> str:
        """Resolve and validate the bucket of a call.

        Args:
            bucket (str | None): The bucket, ``None`` for the default.

        Returns:
            str: The bucket name.
        """
        return self._check_bucket(bucket or self.default_bucket)

    def _inside(self, root: Path, relative: str) -> Path:
        """Join ``relative`` under ``root`` and refuse anything that escapes.

        The candidate is resolved, which follows symlinks, so a symlink
        pointing out of the store is refused too.

        Args:
            root (Path): The tree (``objects/`` or ``meta/``).
            relative (str): Already-validated ``<bucket>/<key>`` path.

        Returns:
            Path: The resolved path.

        Raises:
            ValueError: When the resolved path is not under ``root``.
        """
        resolved_root = root.resolve()
        candidate = (resolved_root / relative).resolve()
        if resolved_root not in candidate.parents:
            raise ValueError(f"object path escapes the store: {relative!r}")
        return candidate

    def object_path(self, key: str, *, bucket: str | None = None) -> Path:
        """Return where the bytes of ``key`` live on disk.

        Args:
            key (str): Object key.
            bucket (str | None): Bucket; ``None`` for the default.

        Returns:
            Path: The file path (it may not exist).

        Raises:
            ValueError: When the bucket or key is invalid, or resolves out of
                the store.
        """
        target = self._bucket(bucket)
        return self._inside(
            self.base_dir / _OBJECTS_DIR, f"{target}/{self.check_key(key)}"
        )

    def _meta_path(self, key: str, bucket: str | None) -> Path:
        """Return where the metadata of ``key`` lives on disk.

        Args:
            key (str): Object key.
            bucket (str | None): Bucket; ``None`` for the default.

        Returns:
            Path: The metadata file path (it may not exist).
        """
        target = self._bucket(bucket)
        return self._inside(
            self.base_dir / _META_DIR,
            f"{target}/{self.check_key(key)}{LOCAL_META_SUFFIX}",
        )

    def _temp_file(self) -> tuple[IO[bytes], Path]:
        """Open a fresh temporary file on the store's filesystem.

        Returns:
            tuple[IO[bytes], Path]: The open binary handle and its path.
        """
        handle, name = tempfile.mkstemp(dir=self.base_dir / _TMP_DIR)
        return os.fdopen(handle, "wb"), Path(name)

    def _commit(
        self,
        temp: Path,
        *,
        key: str,
        bucket: str | None,
        meta: _ObjectMeta,
    ) -> None:
        """Move a finished temporary file into place and write its metadata.

        Both files are replaced atomically: a reader sees the old object or
        the new one, never a partial file.

        Args:
            temp (Path): The temporary file holding the whole payload.
            key (str): Object key.
            bucket (str | None): Bucket; ``None`` for the default.
            meta (_ObjectMeta): What to store beside the bytes.
        """
        target = self.object_path(key, bucket=bucket)
        meta_target = self._meta_path(key, bucket)
        target.parent.mkdir(parents=True, exist_ok=True)
        meta_target.parent.mkdir(parents=True, exist_ok=True)
        handle, meta_temp_name = tempfile.mkstemp(dir=self.base_dir / _TMP_DIR)
        meta_temp = Path(meta_temp_name)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(
                    {
                        "content_type": meta.content_type,
                        "metadata": meta.metadata,
                        "etag": meta.etag,
                    },
                    out,
                )
            os.replace(temp, target)
            os.replace(meta_temp, meta_target)
        finally:
            temp.unlink(missing_ok=True)
            meta_temp.unlink(missing_ok=True)

    def _put_sync(
        self,
        key: str,
        data: bytes | BinaryIO,
        *,
        bucket: str | None,
        content_type: str,
        metadata: dict[str, str] | None,
        length: int | None,
    ) -> str:
        """Write a payload atomically; the blocking half of :meth:`put_object`.

        Args:
            key (str): Object key.
            data (bytes | BinaryIO): The payload.
            bucket (str | None): Bucket; ``None`` for the default.
            content_type (str): MIME type.
            metadata (dict[str, str] | None): User metadata.
            length (int | None): Bytes to read from a stream; ``None`` or
                ``-1`` reads to the end.

        Returns:
            str: The ETag.
        """
        self.object_path(key, bucket=bucket)
        out, temp = self._temp_file()
        try:
            writer = self._writer(out, key, bucket)
            try:
                if isinstance(data, bytes):
                    writer.write(data)
                else:
                    remaining = None if length is None or length < 0 else length
                    while remaining is None or remaining > 0:
                        size = LOCAL_STORAGE_CHUNK_SIZE
                        if remaining is not None:
                            size = min(size, remaining)
                        chunk = data.read(size)
                        if not chunk:
                            break
                        writer.write(chunk)
                        if remaining is not None:
                            remaining -= len(chunk)
                etag = writer.finish()
            finally:
                writer.close()
            self._commit(
                temp,
                key=key,
                bucket=bucket,
                meta=_ObjectMeta(content_type, dict(metadata or {}), etag),
            )
        finally:
            temp.unlink(missing_ok=True)
        return etag

    async def put_object(
        self,
        key: str,
        data: bytes | BinaryIO,
        *,
        bucket: str | None = None,
        content_type: str = "application/octet-stream",
        metadata: dict[str, str] | None = None,
        length: int | None = None,
    ) -> str:
        """Store one object, replacing any previous one atomically.

        Args:
            key (str): Object key.
            data (bytes | BinaryIO): The payload; a stream is read up to
                ``length`` bytes, or to its end.
            bucket (str | None): Target bucket.
            content_type (str): MIME type, reported back by
                :meth:`stat_object` and served by the download route.
            metadata (dict[str, str] | None): User metadata, reported back by
                :meth:`stat_object`.
            length (int | None): Bytes to read from a stream; ``None`` or
                ``-1`` reads to the end.

        Returns:
            str: The ETag — the MD5 of the payload, hex; with
            ``encryption_keys``, the MD5 of the encrypted file instead.

        Raises:
            ValueError: When the bucket or key is invalid.
            OSError: When the write fails (disk full, permissions, a key
                that needs a directory where a file is).
            IntegrationDisabledException: When built with ``enabled=False``.
        """
        self._check_enabled()
        return await asyncio.to_thread(
            self._put_sync,
            key,
            data,
            bucket=bucket,
            content_type=content_type,
            metadata=metadata,
            length=length,
        )

    async def write_stream(
        self,
        key: str,
        chunks: AsyncIterator[bytes],
        *,
        bucket: str | None = None,
        content_type: str = "application/octet-stream",
        metadata: dict[str, str] | None = None,
        max_bytes: int | None = None,
    ) -> str:
        """Store an object from an async chunk stream, capped at ``max_bytes``.

        The stream is written to a temporary file as it arrives and moved
        into place only when it ended within the cap; going past the cap
        stops reading and leaves nothing behind.

        Args:
            key (str): Object key.
            chunks (AsyncIterator[bytes]): The payload, in order.
            bucket (str | None): Target bucket.
            content_type (str): MIME type.
            metadata (dict[str, str] | None): User metadata.
            max_bytes (int | None): Largest payload accepted; ``None`` for no
                cap.

        Returns:
            str: The ETag — the MD5 of the payload, hex; with
            ``encryption_keys``, the MD5 of the encrypted file instead.
            ``max_bytes`` always counts the payload, never the header and
            tags encryption adds.

        Raises:
            FileTooLargeException: When the stream passes ``max_bytes``
                (``413``).
            ValueError: When the bucket or key is invalid.
            OSError: When the write fails.
            IntegrationDisabledException: When built with ``enabled=False``.
        """
        from tempest_fastapi_sdk.exceptions.upload import FileTooLargeException

        self._check_enabled()
        self.object_path(key, bucket=bucket)
        out, temp = await asyncio.to_thread(self._temp_file)
        total = 0
        try:
            writer = self._writer(out, key, bucket)
            try:
                async for chunk in chunks:
                    total += len(chunk)
                    if max_bytes is not None and total > max_bytes:
                        raise FileTooLargeException(
                            details={"max_size_bytes": max_bytes},
                        )
                    await asyncio.to_thread(writer.write, chunk)
                etag = await asyncio.to_thread(writer.finish)
            finally:
                await asyncio.to_thread(writer.close)
            await asyncio.to_thread(
                self._commit,
                temp,
                key=key,
                bucket=bucket,
                meta=_ObjectMeta(content_type, dict(metadata or {}), etag),
            )
        finally:
            await asyncio.to_thread(temp.unlink, missing_ok=True)
        return etag


__all__: list[str] = [
    "DEFAULT_LOCAL_MAX_UPLOAD_BYTES",
    "DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX",
    "LOCAL_GET_LINK_PARAMS",
    "LOCAL_META_SUFFIX",
    "LOCAL_POST_LINK_PARAMS",
    "LOCAL_PRESIGN_MAX_EXPIRES",
    "LOCAL_STORAGE_CHUNK_SIZE",
    "LOCAL_STORAGE_GET_PURPOSE",
    "LOCAL_STORAGE_POST_PURPOSE",
    "LOCAL_STORAGE_PUT_PURPOSE",
    "LocalObjectNotFoundError",
    "LocalObjectStorageClient",
    "bound_purpose",
]

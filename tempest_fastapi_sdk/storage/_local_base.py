"""Constants, link purposes and building blocks of the local object store.

Split out of :mod:`tempest_fastapi_sdk.storage.local_client`, which
re-exports every public name from its own path. Also holds
:class:`_LocalClientSurface`, the type-checking view of
:class:`~tempest_fastapi_sdk.storage.local_client.LocalObjectStorageClient`
its internal mixins share.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any
from urllib.parse import urlencode

from tempest_fastapi_sdk.storage.local_crypto import (
    BlockEncryptor,
    LocalObjectCipher,
)

if TYPE_CHECKING:
    pass

LOCAL_STORAGE_GET_PURPOSE: str = "tempest-local-storage-get"
"""Signing purpose of download links; a ``PUT`` link never verifies for it."""

LOCAL_STORAGE_PUT_PURPOSE: str = "tempest-local-storage-put"
"""Signing purpose of upload links; a ``GET`` link never verifies for it."""

LOCAL_STORAGE_POST_PURPOSE: str = "tempest-local-storage-post"
"""Signing purpose of size-capped form uploads (:meth:`presigned_post_policy`)."""

LOCAL_GET_LINK_PARAMS: tuple[str, ...] = ("filename", "media_type", "disposition")
"""Query parameters a download link may carry, bound into its signature."""

LOCAL_POST_LINK_PARAMS: tuple[str, ...] = ("max_bytes", "min_bytes", "content_type")
"""Query parameters a form-upload link carries, bound into its signature."""


def bound_purpose(purpose: str, params: dict[str, str]) -> str:
    """Bind a link's extra query parameters into its signing purpose.

    :func:`~tempest_fastapi_sdk.utils.signed_url.sign_path` covers the path
    and the expiry only. The download overrides and the upload limits ride
    in the query, so they are folded into the purpose instead: the route
    rebuilds the purpose from the parameters it received, and any change to
    them — a bigger ``max_bytes``, another ``media_type`` — verifies as a
    different purpose and fails. With no parameters the purpose is
    unchanged, so a plain link signed before these existed still verifies.

    Args:
        purpose (str): The base purpose.
        params (dict[str, str]): The parameters the link carries.

    Returns:
        str: ``purpose`` alone, or followed by NUL and the parameters,
        sorted and URL-encoded.
    """
    if not params:
        return purpose
    return f"{purpose}\x00{urlencode(sorted(params.items()))}"


LOCAL_STORAGE_CHUNK_SIZE: int = 64 * 1024
"""Chunk size of reads and stream copies, the ``AsyncMinIOClient`` default."""

LOCAL_PRESIGN_MAX_EXPIRES: timedelta = timedelta(days=7)
"""Longest link lifetime accepted, the S3 limit ``AsyncMinIOClient`` has."""

LOCAL_META_SUFFIX: str = ".meta.json"
"""Suffix of the metadata file beside each object in the ``meta/`` tree.

A key segment ending in it is refused, so the metadata file of one key can
never sit where another key needs a directory.
"""

_OBJECTS_DIR: str = "objects"
_META_DIR: str = "meta"
_TMP_DIR: str = "tmp"


class LocalObjectNotFoundError(FileNotFoundError):
    """Raised when a key is not stored in the bucket.

    A :class:`FileNotFoundError` — so ``except OSError`` catches it — with
    the S3 error code beside it, so code written against ``S3Error.code``
    can branch the same way.

    Attributes:
        code (str): Always ``"NoSuchKey"``.
        bucket (str): The bucket that was read.
        key (str): The key that is missing.
    """

    code: str = "NoSuchKey"

    def __init__(self, bucket: str, key: str) -> None:
        """Build the error.

        Args:
            bucket (str): The bucket that was read.
            key (str): The key that is missing.
        """
        self.bucket: str = bucket
        self.key: str = key
        super().__init__(f"NoSuchKey: {bucket}/{key}")


@dataclass(frozen=True, slots=True)
class _ObjectMeta:
    """What is stored beside an object's bytes.

    Attributes:
        content_type (str): MIME type given at write time.
        metadata (dict[str, str]): User metadata given at write time.
        etag (str): MD5 of the bytes, hex.
    """

    content_type: str
    metadata: dict[str, str]
    etag: str


class _ObjectWriter:
    """Write a payload to its temporary file, sealing it when encrypted.

    The ETag is the MD5 of what lands on disk: the payload itself without
    encryption — what S3 answers for a single-part upload — and the sealed
    file with it, so the metadata file never holds a hash of the plaintext.
    """

    def __init__(self, out: IO[bytes], encryptor: BlockEncryptor | None) -> None:
        """Keep the file and write the header of an encrypted object.

        Args:
            out (IO[bytes]): The open temporary file.
            encryptor (BlockEncryptor | None): The object's encryptor, or
                ``None`` to write the payload as is.
        """
        self._out: IO[bytes] = out
        self._encryptor: BlockEncryptor | None = encryptor
        self._digest: Any = hashlib.md5(usedforsecurity=False)
        if encryptor is not None:
            self._emit(encryptor.header.raw)

    def _emit(self, data: bytes) -> None:
        """Write bytes to the file and to the ETag.

        Args:
            data (bytes): Bytes as stored.
        """
        if data:
            self._digest.update(data)
            self._out.write(data)

    def write(self, chunk: bytes) -> None:
        """Take the next payload chunk.

        Args:
            chunk (bytes): Plaintext bytes.
        """
        if self._encryptor is None:
            self._emit(chunk)
        else:
            self._emit(self._encryptor.update(chunk))

    def finish(self) -> str:
        """Seal the last block, close the file and return the ETag.

        Returns:
            str: MD5 of the stored bytes, hex.
        """
        if self._encryptor is not None:
            self._emit(self._encryptor.finalize())
        self._out.close()
        return str(self._digest.hexdigest())

    def close(self) -> None:
        """Close the file without sealing; safe after :meth:`finish`."""
        self._out.close()


def _segment_ok(segment: str) -> bool:
    """Tell whether one path segment of a bucket or key is acceptable.

    Args:
        segment (str): The candidate segment.

    Returns:
        bool: ``False`` for an empty, ``.``/``..``, hidden-control or
        metadata-suffixed segment, or one holding a backslash or NUL.
    """
    return (
        bool(segment)
        and segment not in {".", ".."}
        and "\\" not in segment
        and "\x00" not in segment
        and not segment.endswith(LOCAL_META_SUFFIX)
    )


class _LocalClientSurface:
    """Type-checking view of :class:`LocalObjectStorageClient` for its mixins.

    :class:`~tempest_fastapi_sdk.storage.local_client.LocalObjectStorageClient`
    inherits its link, read and maintenance methods from internal mixins.
    Those read the attributes ``__init__`` sets and call helpers the class
    defines; this base declares them for the type checker only, so at
    runtime it adds nothing.

    Attributes:
        base_dir (Path): Resolved root of the store.
        public_url (str): Scheme and host the links start with.
        route_prefix (str): Path the signed routes live under.
        max_upload_bytes (int): Largest body the signed ``PUT`` accepts.
        enabled (bool): ``False`` makes every operation raise.
        allow_plaintext_read (bool): Whether an object without the encrypted
            header is served as plaintext while encryption is on.
    """

    base_dir: Path
    public_url: str
    route_prefix: str
    max_upload_bytes: int
    enabled: bool
    allow_plaintext_read: bool
    _secret: str
    _cipher: LocalObjectCipher | None

    if TYPE_CHECKING:

        def _object_name(self, key: str, bucket: str | None) -> str:
            """Name an object as its encrypted blocks are bound to it.

            Args:
                key (str): Object key.
                bucket (str | None): Bucket; ``None`` for the default.

            Returns:
                str: ``<bucket>/<key>``.
            """
            ...

        def _writer(
            self, out: IO[bytes], key: str, bucket: str | None
        ) -> _ObjectWriter:
            """Wrap a temporary file in the writer this store needs.

            Args:
                out (IO[bytes]): The open temporary file.
                key (str): Object key.
                bucket (str | None): Bucket; ``None`` for the default.

            Returns:
                _ObjectWriter: A sealing writer with ``encryption_keys``, a
                plain one without.
            """
            ...

        def _check_enabled(self) -> None:
            """Refuse the call when the integration is switched off.

            Raises:
                IntegrationDisabledException: When built with ``enabled=False``.
            """
            ...

        def _bucket(self, bucket: str | None) -> str:
            """Resolve and validate the bucket of a call.

            Args:
                bucket (str | None): The bucket, ``None`` for the default.

            Returns:
                str: The bucket name.
            """
            ...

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
            ...

        def _meta_path(self, key: str, bucket: str | None) -> Path:
            """Return where the metadata of ``key`` lives on disk.

            Args:
                key (str): Object key.
                bucket (str | None): Bucket; ``None`` for the default.

            Returns:
                Path: The metadata file path (it may not exist).
            """
            ...

        def _temp_file(self) -> tuple[IO[bytes], Path]:
            """Open a fresh temporary file on the store's filesystem.

            Returns:
                tuple[IO[bytes], Path]: The open binary handle and its path.
            """
            ...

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
            ...

        def _read_meta(self, key: str, bucket: str | None) -> _ObjectMeta | None:
            """Load the metadata stored beside an object.

            Args:
                key (str): Object key.
                bucket (str | None): Bucket; ``None`` for the default.

            Returns:
                _ObjectMeta | None: The metadata, or ``None`` when the file is
                missing or unreadable (an object copied into the tree by hand).
            """
            ...


__all__: list[str] = [
    "LOCAL_GET_LINK_PARAMS",
    "LOCAL_META_SUFFIX",
    "LOCAL_POST_LINK_PARAMS",
    "LOCAL_PRESIGN_MAX_EXPIRES",
    "LOCAL_STORAGE_CHUNK_SIZE",
    "LOCAL_STORAGE_GET_PURPOSE",
    "LOCAL_STORAGE_POST_PURPOSE",
    "LOCAL_STORAGE_PUT_PURPOSE",
    "LocalObjectNotFoundError",
    "bound_purpose",
]

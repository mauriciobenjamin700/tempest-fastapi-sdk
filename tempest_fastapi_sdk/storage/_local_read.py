"""Read-side methods of :class:`LocalObjectStorageClient`.

Metadata, ranged and decrypting reads, and the download response.
:class:`~tempest_fastapi_sdk.storage.local_client.LocalObjectStorageClient`
inherits them from :class:`_LocalReadMixin`.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import (
    AsyncIterator,
    Iterator,
)
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, BinaryIO

from tempest_fastapi_sdk.exceptions.storage import StorageIntegrityException
from tempest_fastapi_sdk.storage._local_base import (
    LOCAL_STORAGE_CHUNK_SIZE,
    LocalObjectNotFoundError,
    _LocalClientSurface,
    _ObjectMeta,
)
from tempest_fastapi_sdk.storage.local_crypto import (
    EncryptedHeader,
    block_layout,
)
from tempest_fastapi_sdk.storage.minio_client import ObjectStat

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.responses import StreamingResponse


class _LocalReadMixin(_LocalClientSurface):
    """Stat, stream and serve stored objects, decrypting when needed."""

    def _read_meta(self, key: str, bucket: str | None) -> _ObjectMeta | None:
        """Load the metadata stored beside an object.

        Args:
            key (str): Object key.
            bucket (str | None): Bucket; ``None`` for the default.

        Returns:
            _ObjectMeta | None: The metadata, or ``None`` when the file is
            missing or unreadable (an object copied into the tree by hand).
        """
        try:
            raw: Any = json.loads(self._meta_path(key, bucket).read_text("utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(raw, dict):
            return None
        metadata = raw.get("metadata")
        return _ObjectMeta(
            content_type=str(raw.get("content_type") or "application/octet-stream"),
            metadata=(
                {str(k): str(v) for k, v in metadata.items()}
                if isinstance(metadata, dict)
                else {}
            ),
            etag=str(raw.get("etag") or ""),
        )

    def _stat_sync(self, key: str, bucket: str | None) -> ObjectStat:
        """Describe one object; the blocking half of :meth:`stat_object`.

        Args:
            key (str): Object key.
            bucket (str | None): Bucket; ``None`` for the default.

        Returns:
            ObjectStat: The description.

        Raises:
            LocalObjectNotFoundError: When the object is not stored.
            StorageIntegrityException: ``"format"`` when an encrypted
                file's header or size is malformed.
        """
        target = self._bucket(bucket)
        path = self.object_path(key, bucket=bucket)
        if not path.is_file():
            raise LocalObjectNotFoundError(target, key)
        info = path.stat()
        size = info.st_size
        if self._cipher is not None:
            with path.open("rb") as handle:
                header = EncryptedHeader.read(handle)
            if header is not None:
                _, size = block_layout(info.st_size - len(header.raw))
        meta = self._read_meta(key, bucket)
        return ObjectStat(
            bucket=target,
            key=key,
            size=size,
            etag=(meta.etag or None) if meta is not None else None,
            content_type=meta.content_type if meta is not None else None,
            last_modified=datetime.fromtimestamp(info.st_mtime, tz=UTC),
            metadata=dict(meta.metadata) if meta is not None else {},
            raw=None,
        )

    async def stat_object(
        self,
        key: str,
        *,
        bucket: str | None = None,
    ) -> ObjectStat:
        """Describe a stored object without reading it.

        Args:
            key (str): Object key.
            bucket (str | None): Source bucket.

        Returns:
            ObjectStat: Size and modification time from the file; content
            type, metadata and ETag from the metadata file. ``raw`` is
            ``None``: there is no ``minio`` object behind a disk. With
            ``encryption_keys``, ``size`` is the plaintext size, computed
            from the file's header and length without decrypting; a
            plaintext file reports its own size.

        Raises:
            LocalObjectNotFoundError: When the object is not stored.
            StorageIntegrityException: ``"format"`` when an encrypted
                file's header or size is malformed.
            ValueError: When the bucket or key is invalid.
            IntegrationDisabledException: When built with ``enabled=False``.
        """
        self._check_enabled()
        return await asyncio.to_thread(self._stat_sync, key, bucket)

    def _open_sync(self, key: str, bucket: str | None, offset: int) -> BinaryIO:
        """Open an object for reading at ``offset``.

        Args:
            key (str): Object key.
            bucket (str | None): Bucket; ``None`` for the default.
            offset (int): First byte to read.

        Returns:
            BinaryIO: The open handle, positioned at ``offset``.

        Raises:
            LocalObjectNotFoundError: When the object is not stored.
        """
        path = self.object_path(key, bucket=bucket)
        try:
            handle = path.open("rb")
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            raise LocalObjectNotFoundError(self._bucket(bucket), key) from None
        handle.seek(offset)
        return handle

    def _open_decrypting_sync(
        self,
        key: str,
        bucket: str | None,
        offset: int,
        length: int | None,
    ) -> tuple[BinaryIO, Iterator[bytes] | None, bytes | None]:
        """Open an object of an encrypted store and authenticate its first block.

        Decrypting the first block of the range here, before any byte is
        served, makes a wrong key, a renamed file or a tampered header fail
        at :meth:`stream_object` — where the router still answers a clean
        error — instead of in the middle of a response.

        Args:
            key (str): Object key.
            bucket (str | None): Bucket; ``None`` for the default.
            offset (int): First plaintext byte.
            length (int | None): Plaintext bytes from ``offset``; ``None``
                reads to the end.

        Returns:
            tuple[BinaryIO, Iterator[bytes] | None, bytes | None]: The open
            file; for an encrypted object the block iterator and its first
            decrypted block (``None`` when the range is empty); for an
            allowed plaintext object ``None`` twice, with the file at
            ``offset``.

        Raises:
            LocalObjectNotFoundError: When the object is not stored.
            StorageIntegrityException: When the file is plaintext and
                ``allow_plaintext_read`` is off, or its header, size or
                first block fails to verify.
        """
        cipher = self._cipher
        assert cipher is not None
        handle = self._open_sync(key, bucket, 0)
        try:
            header = EncryptedHeader.read(handle)
            if header is None:
                if not self.allow_plaintext_read:
                    raise StorageIntegrityException("plaintext")
                handle.seek(offset)
                return handle, None, None
            reader = cipher.reader(
                handle,
                header,
                file_size=os.fstat(handle.fileno()).st_size,
                object_name=self._object_name(key, bucket),
            )
            blocks = reader.iter_range(offset, length)
            return handle, blocks, next(blocks, None)
        except BaseException:
            handle.close()
            raise

    @staticmethod
    async def _decrypted_chunks(
        handle: BinaryIO,
        blocks: Iterator[bytes],
        first: bytes | None,
        chunk_size: int,
    ) -> AsyncIterator[bytes]:
        """Yield decrypted blocks in ``chunk_size`` slices, then close the file.

        Each block is decrypted in a worker thread and yielded only after its
        tag verified; a block that fails raises
        :class:`~tempest_fastapi_sdk.exceptions.StorageIntegrityException`
        and nothing of it is yielded.

        Args:
            handle (BinaryIO): The open file.
            blocks (Iterator[bytes]): The remaining decrypted blocks.
            first (bytes | None): The block already decrypted, if any.
            chunk_size (int): Bytes per chunk.

        Yields:
            bytes: The next chunk of plaintext.
        """
        try:
            block = first
            while block is not None:
                for start in range(0, len(block), chunk_size):
                    yield block[start : start + chunk_size]
                block = await asyncio.to_thread(next, blocks, None)
        finally:
            await asyncio.to_thread(handle.close)

    @staticmethod
    async def _chunks(
        handle: BinaryIO,
        length: int | None,
        chunk_size: int,
    ) -> AsyncIterator[bytes]:
        """Read ``handle`` in chunks, up to ``length`` bytes, then close it.

        Args:
            handle (BinaryIO): The open file.
            length (int | None): Bytes to read; ``None`` reads to the end.
            chunk_size (int): Bytes per chunk.

        Yields:
            bytes: The next chunk.
        """
        remaining = length
        try:
            while remaining is None or remaining > 0:
                size = chunk_size if remaining is None else min(chunk_size, remaining)
                chunk = await asyncio.to_thread(handle.read, size)
                if not chunk:
                    return
                if remaining is not None:
                    remaining -= len(chunk)
                yield chunk
        finally:
            await asyncio.to_thread(handle.close)

    async def stream_object(
        self,
        key: str,
        *,
        bucket: str | None = None,
        chunk_size: int = LOCAL_STORAGE_CHUNK_SIZE,
        offset: int = 0,
        length: int | None = None,
    ) -> AsyncIterator[bytes]:
        """Open a stored object, or one byte range of it, as a chunk stream.

        The file is opened before this returns, so a missing object fails
        here and not at the first chunk. A ``length`` past the end yields
        what exists.

        Args:
            key (str): Object key.
            bucket (str | None): Source bucket.
            chunk_size (int): Bytes per chunk. Default 64 KiB.
            offset (int): First byte to read.
            length (int | None): Bytes to read from ``offset``; ``None``
                reads to the end.

        With ``encryption_keys``, ``offset`` and ``length`` count plaintext
        bytes, and only the blocks that overlap the range are read and
        decrypted — a ``Range`` request or a capped
        :meth:`~tempest_fastapi_sdk.privacy.SubjectObjectStorage.read`
        decrypts no more than it serves. The first block is authenticated
        before this returns; every later one before it is yielded.

        Returns:
            AsyncIterator[bytes]: The chunks, in order; the file closes when
            the stream ends or is closed.

        Raises:
            ValueError: When ``offset`` is negative, ``length`` or
                ``chunk_size`` is not positive, or the bucket or key is
                invalid.
            LocalObjectNotFoundError: When the object is not stored.
            StorageIntegrityException: With ``encryption_keys``, when a
                block fails authentication, the file is cut or malformed,
                its key id is not in the ring, or it is plaintext and
                ``allow_plaintext_read`` is off. Raised here for the first
                block of the range, and by the iterator for a later one.
            IntegrationDisabledException: When built with ``enabled=False``.
        """
        self._check_enabled()
        if offset < 0:
            raise ValueError("offset must be zero or positive")
        if length is not None and length < 1:
            raise ValueError("length must be at least 1; pass None to read to the end")
        if chunk_size < 1:
            raise ValueError("chunk_size must be at least 1")
        if self._cipher is None:
            handle = await asyncio.to_thread(self._open_sync, key, bucket, offset)
            return self._chunks(handle, length, chunk_size)
        handle, blocks, first = await asyncio.to_thread(
            self._open_decrypting_sync, key, bucket, offset, length
        )
        if blocks is None:
            return self._chunks(handle, length, chunk_size)
        return self._decrypted_chunks(handle, blocks, first, chunk_size)

    async def download_response(
        self,
        key: str,
        *,
        request: Request | None = None,
        bucket: str | None = None,
        filename: str | None = None,
        media_type: str | None = None,
        as_attachment: bool = True,
        chunk_size: int = LOCAL_STORAGE_CHUNK_SIZE,
        cache_control: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> StreamingResponse:
        """Stream an object as a download response, ``Range`` included.

        Same behaviour as
        :meth:`AsyncMinIOClient.download_response
        <tempest_fastapi_sdk.storage.AsyncMinIOClient.download_response>`:
        both delegate to the same function.

        Args:
            key (str): Object key.
            request (Request | None): The incoming request, whose ``Range``
                and validator headers are honoured.
            bucket (str | None): Source bucket.
            filename (str | None): Name presented to the client.
            media_type (str | None): Content type; defaults to the stored
                one.
            as_attachment (bool): ``True`` forces a download; ``False`` asks
                for ``inline``, granted only for inline-safe types.
            chunk_size (int): Bytes per streamed chunk.
            cache_control (str | None): ``Cache-Control`` value.
            headers (dict[str, str] | None): Extra response headers.

        Returns:
            StreamingResponse: ``200``, ``206``, ``304`` or ``416``.

        With ``encryption_keys`` the response is the decrypted object;
        ``Content-Length``, ``Range`` and ``Content-Range`` count plaintext
        bytes, and a range decrypts only the blocks it covers.

        Raises:
            LocalObjectNotFoundError: When the object is not stored.
            StorageIntegrityException: When the first block served fails to
                verify (see :meth:`stream_object`). A later block that fails
                aborts the stream after the response started; no byte of an
                unverified block is sent.
            IntegrationDisabledException: When built with ``enabled=False``.
        """
        from tempest_fastapi_sdk.storage._download import object_download_response

        return await object_download_response(
            self,
            key,
            request=request,
            bucket=bucket,
            filename=filename,
            media_type=media_type,
            as_attachment=as_attachment,
            chunk_size=chunk_size,
            cache_control=cache_control,
            headers=headers,
        )

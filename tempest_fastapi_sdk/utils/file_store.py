"""Unified file-storage facade over upload, download and presign.

:class:`FileStoreUtils` bundles the three pieces a service usually wires by
hand — :class:`~tempest_fastapi_sdk.utils.upload.UploadUtils` (validate +
persist), :class:`~tempest_fastapi_sdk.utils.download.DownloadUtils` (serve
bytes through the API) and the presigned-URL helpers of the object-storage
client — behind one object that targets a single storage backend.

The backend is picked once from ``source``:

* a directory path (``str``/``Path``) -> local disk
  (:class:`~tempest_fastapi_sdk.utils.LocalUploadStorage`), or
* an :class:`~tempest_fastapi_sdk.storage.AsyncS3Client` -> S3
  (:class:`~tempest_fastapi_sdk.utils.S3UploadStorage`), or
* a :class:`~tempest_fastapi_sdk.storage.LocalObjectStorageClient`, or any
  other :class:`~tempest_fastapi_sdk.storage.ObjectStorageClient` -> that
  client (:class:`~tempest_fastapi_sdk.storage.ObjectUploadStorage`).

A single :class:`~tempest_fastapi_sdk.utils.UploadStorage` backend is built and
injected into the internal ``UploadUtils`` (so save/delete/exists share it),
while the download half receives the same ``source`` — with a client that is
the very same instance, so its connection pool is shared, not duplicated.

Requires the ``[upload]`` extra for local disk, the ``[s3]`` extra for
S3. Both are imported lazily, so ``import tempest_fastapi_sdk`` keeps
working without them — :class:`FileStoreUtils` raises on first use instead.
"""

from __future__ import annotations

from collections.abc import AsyncIterable, Callable, Iterable
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from tempest_fastapi_sdk.utils.download import DownloadUtils
from tempest_fastapi_sdk.utils.upload import UploadUtils

if TYPE_CHECKING:
    from fastapi import UploadFile
    from fastapi.responses import FileResponse, StreamingResponse
    from starlette.requests import Request
    from starlette.responses import Response

    from tempest_fastapi_sdk.storage import AsyncS3Client, ObjectStorageClient
    from tempest_fastapi_sdk.utils.storage_backends import UploadStorage


class FileStoreUtils:
    """Single entry point for storing, serving and signing files.

    Composes an :class:`~tempest_fastapi_sdk.utils.upload.UploadUtils` and a
    :class:`~tempest_fastapi_sdk.utils.download.DownloadUtils` over one
    storage backend, plus presign shortcuts for a storage client. Use it
    when a service both persists and serves the same files and you want one
    configured object instead of three.

    The individual pieces stay reachable for escape hatches:
    :attr:`uploader`, :attr:`downloader`, :attr:`backend`,
    :attr:`object_client` and :attr:`client`.

    Attributes:
        uploader (UploadUtils): Validation + persistence half.
        downloader (DownloadUtils): Read + serve half.
        backend (UploadStorage): The shared storage backend
            (``LocalUploadStorage``, ``S3UploadStorage`` or
            ``ObjectUploadStorage``).
        object_client (ObjectStorageClient | None): The storage client the
            store was built with, whichever it is; ``None`` for a directory.
        client (AsyncS3Client | None): The same client when it is an
            ``AsyncS3Client``, for the calls only S3 has; otherwise
            ``None``.
    """

    def __init__(
        self,
        source: str | Path | ObjectStorageClient,
        *,
        max_size_bytes: int | None = None,
        allowed_extensions: set[str] | None = None,
        allowed_mimetypes: set[str] | None = None,
        verify_magic_bytes: bool = False,
        chunk_size: int = 1024 * 1024,
    ) -> None:
        """Build the facade, selecting the backend from ``source``.

        Args:
            source (str | Path | ObjectStorageClient): A directory path for
                local disk, or a storage client: ``AsyncS3Client``,
                ``LocalObjectStorageClient`` or another that satisfies the
                protocol. To target a non-default bucket, set the client's
                ``default_bucket`` — both halves read it. The bucket must
                exist on S3: call ``ensure_bucket()`` on the client when
                the service starts.
            max_size_bytes (int | None): Reject uploads larger than this.
                ``None`` disables the size check.
            allowed_extensions (set[str] | None): Whitelist of file
                extensions (leading dots and case normalized internally).
            allowed_mimetypes (set[str] | None): Whitelist of MIME types
                (case-insensitive).
            verify_magic_bytes (bool): Sniff the first bytes of each upload
                and reject content that mismatches its declared type /
                allow-list. Default ``False``.
            chunk_size (int): Stream read chunk in bytes. Default 1 MiB.

        Raises:
            ImportError: When the required extra (``[upload]`` for local,
                ``[s3]`` for S3) is not installed.
        """
        from tempest_fastapi_sdk.utils._upload_backend import (
            is_s3_client,
            upload_backend_for,
        )
        from tempest_fastapi_sdk.utils.storage_backends import LocalUploadStorage

        backend: UploadStorage
        self.client: AsyncS3Client | None = None
        self.object_client: ObjectStorageClient | None = None
        if isinstance(source, (str, Path)):
            backend = LocalUploadStorage(source)
        else:
            self.object_client = source
            self.client = source if is_s3_client(source) else None
            backend = upload_backend_for(source)

        self.backend: UploadStorage = backend
        self.uploader: UploadUtils = UploadUtils(
            source,
            backend=backend,
            max_size_bytes=max_size_bytes,
            allowed_extensions=allowed_extensions,
            allowed_mimetypes=allowed_mimetypes,
            verify_magic_bytes=verify_magic_bytes,
            chunk_size=chunk_size,
        )
        self.downloader: DownloadUtils = DownloadUtils(source)

    def validate(self, file: UploadFile) -> None:
        """Validate extension and MIME before reading the stream.

        Args:
            file (UploadFile): The FastAPI upload to validate.

        Raises:
            InvalidFileTypeException: If the extension or MIME type is not
                in the configured whitelist.
        """
        self.uploader.validate(file)

    async def save(
        self,
        file: UploadFile,
        *,
        subdir: str = "",
        filename: str | None = None,
        keep_original_name: bool = False,
        content_validator: Callable[[bytes], bool] | None = None,
    ) -> Path:
        """Validate and persist ``file`` to the configured backend.

        Args:
            file (UploadFile): The FastAPI upload.
            subdir (str): Optional sub-directory / key prefix.
            filename (str | None): Explicit final filename (sanitized to
                its basename). Takes precedence over ``keep_original_name``.
            keep_original_name (bool): Preserve the original filename when
                ``filename`` is not given. Default ``False``.
            content_validator (Callable[[bytes], bool] | None): Optional
                predicate run on the first chunk; ``False`` aborts the save.

        Returns:
            Path: ``Path(storage_key)`` to read the file back with
            :meth:`download` / :meth:`presigned_get_url`.

        Raises:
            InvalidFileTypeException: On a whitelist / content violation.
            FileTooLargeException: If the stream exceeds ``max_size_bytes``.
        """
        return await self.uploader.save(
            file,
            subdir=subdir,
            filename=filename,
            keep_original_name=keep_original_name,
            content_validator=content_validator,
        )

    async def replace(
        self,
        old_key: Path | str | None,
        file: UploadFile,
        *,
        subdir: str = "",
        filename: str | None = None,
        keep_original_name: bool = False,
        content_validator: Callable[[bytes], bool] | None = None,
    ) -> Path:
        """Save a new object and delete the one it replaces.

        Args:
            old_key (Path | str | None): Key of the object being replaced;
                ``None``/empty skips the delete (first upload).
            file (UploadFile): The new FastAPI upload.
            subdir (str): Optional sub-directory / key prefix.
            filename (str | None): Explicit final filename. Same rules as
                :meth:`save`.
            keep_original_name (bool): Preserve the upload's original
                filename when ``filename`` is not given.
            content_validator (Callable[[bytes], bool] | None): Optional
                first-chunk predicate; see :meth:`save`.

        Returns:
            Path: ``Path(storage_key)`` of the newly saved object.

        Raises:
            InvalidFileTypeException: If validation rejects the new file
                (the old object is left intact).
            FileTooLargeException: If the new stream exceeds
                ``max_size_bytes`` (the old object is left intact).
        """
        return await self.uploader.replace(
            old_key,
            file,
            subdir=subdir,
            filename=filename,
            keep_original_name=keep_original_name,
            content_validator=content_validator,
        )

    async def delete(self, key: Path | str) -> bool:
        """Delete a previously saved object via the shared backend.

        Args:
            key (Path | str): The storage key returned by :meth:`save`.

        Returns:
            bool: ``True`` if the object existed and was deleted, ``False``
            when it was already missing. With an ``AsyncS3Client`` it is
            always ``True``: S3 answers both cases the same way.

        Raises:
            InvalidFileTypeException: Local directory, when ``key`` resolves
                outside the base directory (path traversal attempt).
        """
        return await self.uploader.delete(key)

    async def exists(self, key: Path | str) -> bool:
        """Return whether an object lives at ``key``.

        Args:
            key (Path | str): The storage key.

        Returns:
            bool: ``True`` when the object exists.
        """
        return await self.backend.exists(str(key))

    async def download(
        self,
        key: str,
        *,
        subdir: str = "",
        filename: str | None = None,
        media_type: str | None = None,
        as_attachment: bool = True,
        request: Request | None = None,
        cache_control: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Build a download response for ``key`` from the configured backend.

        Args:
            key (str): File path (local, relative to the base dir) or object
                key (storage client).
            subdir (str): Optional sub-directory / key prefix.
            filename (str | None): Name presented to the client. Defaults to
                the basename of ``key``.
            media_type (str | None): MIME type. Guessed/derived when omitted.
            as_attachment (bool): ``True`` forces a download; ``False`` asks
                for ``inline``, granted only to a type in
                :data:`~tempest_fastapi_sdk.utils.download.INLINE_SAFE_MEDIA_TYPES`.
            request (Request | None): The incoming request. A storage
                client needs it to answer ``Range`` with ``206`` and validators with
                ``304`` (see :meth:`AsyncS3Client.download_response`);
                local mode ignores it, because ``FileResponse`` already reads
                ``Range`` from the ASGI scope.
            cache_control (str | None): ``Cache-Control`` value for the
                response. ``None`` sends none.
            headers (dict[str, str] | None): Extra response headers. One
                named like a download security default replaces that default.

        Returns:
            Response: A ``FileResponse`` (local) or ``StreamingResponse``
            (storage client) ready to return from a router.

        Raises:
            NotFoundException: Local mode, when the path escapes the base
                directory or the file is missing.
            StorageObjectNotFoundException: Storage client, when the object
                is missing, or when a ``LocalObjectStorageClient`` refuses
                the key (``../x``). It is a :class:`FileNotFoundError`.
        """
        return await self.downloader.download(
            key,
            subdir=subdir,
            filename=filename,
            media_type=media_type,
            as_attachment=as_attachment,
            request=request,
            cache_control=cache_control,
            headers=headers,
        )

    def file_response(
        self,
        relative_path: Path | str,
        *,
        subdir: str = "",
        filename: str | None = None,
        media_type: str | None = None,
        as_attachment: bool = True,
        headers: dict[str, str] | None = None,
    ) -> FileResponse:
        """Build a ``FileResponse`` streaming a file from local disk.

        Args:
            relative_path (Path | str): Path to the file, relative to the
                base directory (resolved safely).
            subdir (str): Optional sub-directory under the base directory.
            filename (str | None): Name presented to the client. Defaults to
                the file's own basename.
            media_type (str | None): MIME type. Guessed from the filename
                when omitted.
            as_attachment (bool): ``True`` forces a download; ``False`` asks
                for ``inline``, granted only to a type in
                :data:`~tempest_fastapi_sdk.utils.download.INLINE_SAFE_MEDIA_TYPES`.
                Default ``True``.
            headers (dict[str, str] | None): Extra response headers. One
                named like a download security default replaces that default.

        Returns:
            FileResponse: The response to return from a router.

        Raises:
            NotFoundException: If the file cannot be located.
            RuntimeError: When this store was built with a storage client — use
                :meth:`download` instead.
        """
        return self.downloader.file_response(
            relative_path,
            subdir=subdir,
            filename=filename,
            media_type=media_type,
            as_attachment=as_attachment,
            headers=headers,
        )

    def stream(
        self,
        content: bytes | Iterable[bytes] | AsyncIterable[bytes],
        *,
        filename: str,
        media_type: str | None = None,
        as_attachment: bool = True,
        headers: dict[str, str] | None = None,
    ) -> StreamingResponse:
        """Build a ``StreamingResponse`` from in-memory bytes or a generator.

        Use for payloads produced on the fly (a generated report, an
        in-memory zip) rather than read from storage.

        Args:
            content (bytes | Iterable[bytes] | AsyncIterable[bytes]): The
                payload. Raw ``bytes`` are wrapped in a single-chunk
                iterator; iterables are streamed as-is.
            filename (str): Name presented to the client.
            media_type (str | None): MIME type. Guessed from ``filename``
                when omitted.
            as_attachment (bool): ``True`` forces a download; ``False`` asks
                for ``inline``, granted only to a type in
                :data:`~tempest_fastapi_sdk.utils.download.INLINE_SAFE_MEDIA_TYPES`.
                Default ``True``.
            headers (dict[str, str] | None): Extra response headers. One
                named like a download security default replaces that default.

        Returns:
            StreamingResponse: The response to return from a router.
        """
        return self.downloader.stream(
            content,
            filename=filename,
            media_type=media_type,
            as_attachment=as_attachment,
            headers=headers,
        )

    def resolve(self, relative_path: Path | str, *, subdir: str = "") -> Path:
        """Resolve a client-supplied path safely under the local base dir.

        Args:
            relative_path (Path | str): Path relative to the base directory
                (absolute inputs and escaping ``..`` segments are rejected).
            subdir (str): Optional sub-directory between the base directory
                and ``relative_path``.

        Returns:
            Path: The resolved, existing file path.

        Raises:
            NotFoundException: If the path escapes the base directory, does
                not exist, or is not a regular file.
            RuntimeError: When this store was built with a storage client — use
                :meth:`download` instead.
        """
        return self.downloader.resolve(relative_path, subdir=subdir)

    async def presigned_get_url(
        self,
        key: str,
        *,
        bucket: str | None = None,
        expires: timedelta = timedelta(hours=1),
    ) -> str | None:
        """Return a presigned GET URL, or ``None`` for a local directory.

        Args:
            key (str): The object key.
            bucket (str | None): Target bucket. ``None`` uses the client's
                ``default_bucket``.
            expires (timedelta): URL lifetime. Default 1 hour.

        Returns:
            str | None: A signed download URL, or ``None`` when the backend
            cannot mint one (a local directory).
        """
        if self.object_client is None:
            return None
        return await self.object_client.presigned_get_url(
            key,
            bucket=bucket,
            expires=expires,
        )

    async def presigned_put_url(
        self,
        key: str,
        *,
        bucket: str | None = None,
        expires: timedelta = timedelta(minutes=15),
    ) -> str | None:
        """Return a presigned PUT URL, or ``None`` for a local directory.

        Lets the client upload directly to the store without streaming the
        bytes through ``save``.

        Args:
            key (str): The object key to upload to.
            bucket (str | None): Target bucket. ``None`` uses the client's
                ``default_bucket``.
            expires (timedelta): URL lifetime. Default 15 minutes.

        Returns:
            str | None: A signed upload URL, or ``None`` when the backend
            cannot mint one (a local directory).
        """
        if self.object_client is None:
            return None
        return await self.object_client.presigned_put_url(
            key,
            bucket=bucket,
            expires=expires,
        )


__all__: list[str] = [
    "FileStoreUtils",
]

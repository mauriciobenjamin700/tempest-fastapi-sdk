"""Value types, limits and pure helpers of the admin storage browser.

:mod:`tempest_fastapi_sdk.admin.storage` re-exports every public name
defined here, which is where consumers import them from; the split only
keeps that module under the repository's file-size ceiling.
"""

from __future__ import annotations

import asyncio
import mimetypes
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, BinaryIO, Final, Protocol

from tempest_fastapi_sdk.core.enums import BaseStrEnum
from tempest_fastapi_sdk.utils.download import INLINE_SAFE_MEDIA_TYPES

if TYPE_CHECKING:
    from tempest_fastapi_sdk.storage.minio_client import ObjectStat


DEFAULT_STORAGE_PAGE_SIZE: Final[int] = 100
"""Entries (folders and files) shown per page of a folder listing."""


DEFAULT_STORAGE_MAX_UPLOAD_BYTES: Final[int] = 25 * 1024 * 1024
"""Largest file the browser accepts in one upload or replace: 25 MiB.

The same figure as
:data:`~tempest_fastapi_sdk.storage.DEFAULT_LOCAL_MAX_UPLOAD_BYTES`, so a
store and its admin screen refuse at the same size by default.
"""


DEFAULT_STORAGE_MAX_TEXT_BYTES: Final[int] = 256 * 1024
"""Largest text object previewed in the page and editable in place: 256 KiB.

A bigger file is still downloadable and replaceable; it is only kept out of
a ``<textarea>``, where a multi-megabyte log would make the page unusable.
"""


STORAGE_KEY_MAX_BYTES: Final[int] = 1024
"""Longest key accepted, in UTF-8 bytes — the S3 object-key limit."""


STORAGE_SPOOL_BYTES: Final[int] = 8 * 1024 * 1024
"""Bytes an upload or copy keeps in memory before spilling to a temp file."""


STORAGE_STAT_CONCURRENCY: Final[int] = 8
"""Concurrent ``stat_object`` calls made while describing one listing page."""


_STORAGE_READ_CHUNK: Final[int] = 64 * 1024
"""Bytes read per step from an upload."""


TEXT_MEDIA_TYPES: Final[frozenset[str]] = frozenset(
    {
        "application/csv",
        "application/javascript",
        "application/json",
        "application/ld+json",
        "application/sql",
        "application/toml",
        "application/x-ndjson",
        "application/x-sh",
        "application/x-yaml",
        "application/xml",
        "application/yaml",
        "image/svg+xml",
    }
)
"""Types outside ``text/*`` that are text and preview as source.

``image/svg+xml`` is here on purpose: it is never served ``inline`` (it can
carry ``<script>``), so the only safe preview is its escaped source.
"""


_MISSING_CODES: Final[frozenset[str]] = frozenset(
    {"NoSuchKey", "NoSuchObject", "NoSuchBucket"}
)
"""S3 error codes meaning the object is not there.

Read off ``code`` (a raw ``S3Error`` from a client of the caller's own) and
off ``s3_code`` (the
:class:`~tempest_fastapi_sdk.exceptions.StorageException` that
:class:`~tempest_fastapi_sdk.storage.AsyncMinIOClient` raises instead).
"""


class StoragePreviewEnum(BaseStrEnum):
    """How the object page previews a stored object.

    ``IMAGE``, ``VIDEO``, ``AUDIO`` and ``PDF`` are rendered by the browser
    from the raw route, and only for types in
    :data:`~tempest_fastapi_sdk.utils.INLINE_SAFE_MEDIA_TYPES`. ``TEXT`` is
    the escaped source in the page. ``NONE`` offers the download only.
    """

    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    PDF = "pdf"
    TEXT = "text"
    NONE = "none"


class StorageBrowserError(ValueError):
    """A browser operation refused for a reason the operator can fix.

    The message is shown on the page as is, so it names the key and the
    limit rather than the exception type.
    """


class StorageObjectMissingError(StorageBrowserError):
    """The object the operation names is not stored (any more)."""


class AdminStorageClient(Protocol):
    """The object-store calls :class:`StorageBrowserService` makes.

    :class:`~tempest_fastapi_sdk.storage.AsyncMinIOClient` and
    :class:`~tempest_fastapi_sdk.storage.LocalObjectStorageClient` satisfy
    it; it is also a
    :class:`~tempest_fastapi_sdk.storage.DownloadableStore`, which is what
    the raw route streams from. Parameter names are the SDK clients' own.
    """

    async def list_objects(
        self,
        prefix: str = "",
        *,
        bucket: str | None = None,
        recursive: bool = True,
    ) -> list[str]:
        """List object keys under ``prefix``.

        Args:
            prefix (str): Prefix filter.
            bucket (str | None): Source bucket.
            recursive (bool): ``False`` lists one level, folders ending in
                ``/``.

        Returns:
            list[str]: The matching keys.
        """
        ...

    async def stat_object(
        self,
        key: str,
        *,
        bucket: str | None = None,
    ) -> ObjectStat:
        """Describe an object without reading it.

        Args:
            key (str): Object key.
            bucket (str | None): Source bucket.

        Returns:
            ObjectStat: Size, content type, ETag, metadata.
        """
        ...

    async def stream_object(
        self,
        key: str,
        *,
        bucket: str | None = None,
        chunk_size: int = 64 * 1024,
        offset: int = 0,
        length: int | None = None,
    ) -> AsyncIterator[bytes]:
        """Open an object, or one byte range of it, as a chunk stream.

        Args:
            key (str): Object key.
            bucket (str | None): Source bucket.
            chunk_size (int): Bytes per chunk.
            offset (int): First byte to read.
            length (int | None): Bytes to read; ``None`` reads to the end.

        Returns:
            AsyncIterator[bytes]: The chunks, in order.
        """
        ...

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
        """Store one object, replacing any previous one.

        Args:
            key (str): Object key.
            data (bytes | BinaryIO): The payload.
            bucket (str | None): Target bucket.
            content_type (str): MIME type stored with the object.
            metadata (dict[str, str] | None): User metadata.
            length (int | None): Payload size when ``data`` is a stream.

        Returns:
            str: The object's ETag.
        """
        ...

    async def remove_object(
        self,
        key: str,
        *,
        bucket: str | None = None,
    ) -> None:
        """Delete one object; a missing key is not an error.

        Args:
            key (str): Object key.
            bucket (str | None): Target bucket.
        """
        ...


@dataclass(frozen=True, slots=True)
class StorageEntry:
    """One row of a folder listing.

    Attributes:
        key (str): Full key; a folder's ends in ``/``.
        name (str): Last segment, as the row shows it.
        is_folder (bool): ``True`` for a prefix with keys under it.
        size (int | None): Bytes; ``None`` for a folder or a file whose
            stat failed.
        content_type (str | None): Stored MIME type.
        last_modified (datetime | None): Last write, UTC.
    """

    key: str
    name: str
    is_folder: bool
    size: int | None = None
    content_type: str | None = None
    last_modified: datetime | None = None


@dataclass(frozen=True, slots=True)
class StorageCrumb:
    """One link of the breadcrumb above a listing.

    Attributes:
        name (str): Segment shown; the bucket name for the root.
        prefix (str): Prefix the link opens; ``""`` for the root.
    """

    name: str
    prefix: str


@dataclass(frozen=True, slots=True)
class StorageListing:
    """One page of one folder.

    Attributes:
        prefix (str): The folder, ``""`` or ending in ``/``.
        entries (list[StorageEntry]): Folders first, then files, each sorted
            by name.
        crumbs (list[StorageCrumb]): Root to the current folder.
        page (int): 1-based page shown.
        pages (int): Pages in the folder; at least 1.
        total (int): Entries in the folder, across pages.
    """

    prefix: str
    entries: list[StorageEntry] = field(default_factory=list)
    crumbs: list[StorageCrumb] = field(default_factory=list)
    page: int = 1
    pages: int = 1
    total: int = 0


@dataclass(frozen=True, slots=True)
class StorageObjectView:
    """What the object page shows about one stored object.

    Attributes:
        key (str): Object key.
        name (str): Last segment of the key.
        folder (str): Prefix holding the object, ``""`` or ending in ``/``.
        size (int): Bytes.
        content_type (str): Stored MIME type, ``application/octet-stream``
            when none was recorded.
        etag (str | None): ETag; sent back by the text editor to detect a
            concurrent write.
        last_modified (datetime | None): Last write, UTC.
        metadata (dict[str, str]): User metadata.
        preview (StoragePreviewEnum): How the page previews it.
        text (str | None): The decoded content for a ``TEXT`` preview that
            fits :attr:`StorageBrowserService.max_text_bytes`.
        editable (bool): Whether the in-place text editor is offered.
        crumbs (list[StorageCrumb]): Root to the holding folder.
    """

    key: str
    name: str
    folder: str
    size: int
    content_type: str
    etag: str | None
    last_modified: datetime | None
    metadata: dict[str, str]
    preview: StoragePreviewEnum
    text: str | None
    editable: bool
    crumbs: list[StorageCrumb] = field(default_factory=list)


def check_storage_key(key: str) -> str:
    """Validate a key typed or derived in the browser.

    S3 accepts almost any byte string as a key; the browser does not,
    because a key with an empty, ``.`` or ``..`` segment cannot be shown as
    a folder path, means something else on
    :class:`~tempest_fastapi_sdk.storage.LocalObjectStorageClient`, and is
    never what an operator meant to type.

    Args:
        key (str): The candidate key.

    Returns:
        str: ``key`` unchanged.

    Raises:
        StorageBrowserError: When the key is empty, longer than
            :data:`STORAGE_KEY_MAX_BYTES`, starts or ends with ``/``, holds
            an empty, ``.`` or ``..`` segment, a backslash or a control
            character.
    """
    if not key:
        raise StorageBrowserError("The name cannot be empty.")
    if len(key.encode("utf-8")) > STORAGE_KEY_MAX_BYTES:
        raise StorageBrowserError(
            f"The name is longer than {STORAGE_KEY_MAX_BYTES} bytes."
        )
    if key.startswith("/") or key.endswith("/"):
        raise StorageBrowserError(f"{key!r} cannot start or end with '/'.")
    if "\\" in key or any(ord(char) < 32 or ord(char) == 127 for char in key):
        raise StorageBrowserError(f"{key!r} holds a backslash or a control character.")
    if any(part in {"", ".", ".."} for part in key.split("/")):
        raise StorageBrowserError(f"{key!r} holds an empty, '.' or '..' path segment.")
    return key


def normalize_storage_prefix(prefix: str) -> str:
    """Return ``prefix`` as a folder: ``""`` or a valid path ending in ``/``.

    Args:
        prefix (str): The folder from the query string, with or without the
            trailing ``/``.

    Returns:
        str: ``""`` for the root, otherwise the folder with one trailing
        ``/``.

    Raises:
        StorageBrowserError: When the folder is not a valid key path.
    """
    cleaned = prefix.strip("/")
    if not cleaned:
        return ""
    return check_storage_key(cleaned) + "/"


def _crumbs(bucket_label: str, prefix: str) -> list[StorageCrumb]:
    """Build the breadcrumb from the root to ``prefix``.

    Args:
        bucket_label (str): Name shown for the root.
        prefix (str): Folder, ``""`` or ending in ``/``.

    Returns:
        list[StorageCrumb]: Root first.
    """
    crumbs: list[StorageCrumb] = [StorageCrumb(name=bucket_label, prefix="")]
    walked = ""
    for part in [part for part in prefix.split("/") if part]:
        walked += part + "/"
        crumbs.append(StorageCrumb(name=part, prefix=walked))
    return crumbs


def _is_missing(exc: BaseException) -> bool:
    """Tell whether a store exception means "no such object".

    Args:
        exc (BaseException): What the store raised.

    Returns:
        bool: ``True`` for ``FileNotFoundError`` (the local store, the test
        fake and ``StorageObjectNotFoundException``), or an error whose
        ``code`` or ``s3_code`` names a missing key or bucket.
    """
    if isinstance(exc, FileNotFoundError):
        return True
    return (
        getattr(exc, "code", None) in _MISSING_CODES
        or getattr(exc, "s3_code", None) in _MISSING_CODES
    )


def _base_type(content_type: str | None) -> str:
    """Strip parameters and case from a MIME type.

    Args:
        content_type (str | None): The stored type.

    Returns:
        str: ``"text/plain"`` for ``"Text/Plain; charset=utf-8"``; ``""``
        for ``None``.
    """
    return (content_type or "").split(";", 1)[0].strip().lower()


def guess_storage_content_type(name: str, declared: str | None = None) -> str:
    """Pick the content type an uploaded file is stored with.

    The browser's declared type wins when it is specific; a missing or
    generic ``application/octet-stream`` falls back to the extension.

    Args:
        name (str): The file name or key.
        declared (str | None): The type the browser sent with the upload.

    Returns:
        str: The type to store; ``application/octet-stream`` when nothing
        better is known.
    """
    base = _base_type(declared)
    if base and base != "application/octet-stream":
        return declared or base
    guessed, _ = mimetypes.guess_type(name)
    return guessed or "application/octet-stream"


def storage_preview_for(content_type: str | None, key: str) -> StoragePreviewEnum:
    """Decide how an object is previewed.

    Args:
        content_type (str | None): Stored MIME type.
        key (str): Object key, whose extension is consulted when the stored
            type is missing or ``application/octet-stream``.

    Returns:
        StoragePreviewEnum: A rendered preview only for a type the raw route
        will serve ``inline``; ``TEXT`` for textual types; otherwise
        ``NONE``.
    """
    base = _base_type(content_type)
    if not base or base == "application/octet-stream":
        base = _base_type(mimetypes.guess_type(key)[0])
    if base in INLINE_SAFE_MEDIA_TYPES:
        major = base.split("/", 1)[0]
        if major == "image":
            return StoragePreviewEnum.IMAGE
        if major == "video":
            return StoragePreviewEnum.VIDEO
        if major == "audio":
            return StoragePreviewEnum.AUDIO
        if base == "application/pdf":
            return StoragePreviewEnum.PDF
    if base.startswith("text/") or base in TEXT_MEDIA_TYPES:
        return StoragePreviewEnum.TEXT
    return StoragePreviewEnum.NONE


async def _gather_bounded[T](
    calls: list[Callable[[], Awaitable[T]]],
    limit: int,
) -> list[T]:
    """Run ``calls`` with at most ``limit`` in flight, keeping order.

    Args:
        calls (list[Callable[[], Awaitable[T]]]): Zero-argument coroutine
            factories.
        limit (int): Maximum concurrent calls.

    Returns:
        list[T]: The results, in the order of ``calls``.
    """
    gate = asyncio.Semaphore(limit)

    async def _run(call: Callable[[], Awaitable[T]]) -> T:
        """Await ``call`` once a slot is free.

        Args:
            call (Callable[[], Awaitable[T]]): The call to make.

        Returns:
            T: Its result.
        """
        async with gate:
            return await call()

    return list(await asyncio.gather(*(_run(call) for call in calls)))

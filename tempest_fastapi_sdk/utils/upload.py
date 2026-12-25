"""File upload helpers with validation and local disk persistence.

Requires the ``[upload]`` extra. The dependency is imported lazily so
``import tempest_fastapi_sdk`` keeps working when the extra is not
installed — :class:`UploadUtils` raises :class:`ImportError` on first
instantiation instead.

The framework-free magic-byte sniffing (:func:`sniff_mime`,
:data:`SNIFFABLE_MIMETYPES`, :data:`HEIC_BRANDS`,
:data:`HEIF_STRUCTURAL_BRANDS`) is re-exported from
:mod:`tempest_common.media.sniff` (``tempest-common``): every one of those
names is the object defined there, not a copy. :class:`UploadUtils` and
:func:`read_upload_capped` stay here because they read FastAPI's
``UploadFile``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any
from uuid import uuid4

if TYPE_CHECKING:
    from tempest_fastapi_sdk.storage import ObjectStorageClient
    from tempest_fastapi_sdk.utils.storage_backends import UploadStorage

try:
    import aiofiles as _aiofiles_mod

    _aiofiles: ModuleType | None = _aiofiles_mod
except ImportError:  # pragma: no cover - guarded by extras
    _aiofiles = None

from fastapi import UploadFile
from tempest_common.media.sniff import _MAGIC_SIGNATURES as _MAGIC_SIGNATURES
from tempest_common.media.sniff import _MIME_ALIASES as _MIME_ALIASES
from tempest_common.media.sniff import HEIC_BRANDS as HEIC_BRANDS
from tempest_common.media.sniff import (
    HEIF_STRUCTURAL_BRANDS as HEIF_STRUCTURAL_BRANDS,
)
from tempest_common.media.sniff import SNIFFABLE_MIMETYPES as SNIFFABLE_MIMETYPES
from tempest_common.media.sniff import _canonical_mime as _canonical_mime
from tempest_common.media.sniff import _is_heic_ftyp as _is_heic_ftyp
from tempest_common.media.sniff import sniff_mime as sniff_mime
from tempest_common.media.sniff_audio import (
    SNIFFABLE_AUDIO_MIMETYPES as SNIFFABLE_AUDIO_MIMETYPES,
)
from tempest_common.media.sniff_audio import (
    canonical_audio_mime as canonical_audio_mime,
)
from tempest_common.media.sniff_audio import sniff_audio as sniff_audio

from tempest_fastapi_sdk.exceptions.upload import (
    InvalidFileTypeException,
    UploadTooLargeException,
)


class UploadUtils:
    """Persist uploads to disk or to an object store, with opt-in validation.

    Validation is incremental: extension and MIME type are checked
    against the configured whitelists before reading any bytes; the
    file's real content is optionally sniffed from its first bytes
    (``verify_magic_bytes``); and size is enforced as the stream is
    consumed so oversized uploads don't fill the disk before being
    rejected.

    Saved files are streamed in chunks so memory usage stays
    bounded regardless of the upload size.

    Attributes:
        upload_dir (Path | None): Local base directory when constructed
            with a path; ``None`` with a storage client.
        max_size_bytes (int | None): Reject uploads larger than this.
            ``None`` disables the size check; a constructor value of
            ``0`` is stored as ``None``.
        allowed_extensions (set[str] | None): Whitelist of file
            extensions (lowercase, no dot). ``None`` disables the
            extension check; an empty constructor set is stored as
            ``None``.
        allowed_mimetypes (set[str] | None): Whitelist of MIME types
            (lowercase). ``None`` disables the MIME check; an empty
            constructor set is stored as ``None``.
        require_known_signature (bool): With ``verify_magic_bytes`` on,
            whether an upload whose signature is unrecognized is
            rejected. ``True`` (the default, and the behaviour before
            this option existed) rejects it; ``False`` rejects only a
            **contradiction** — the declared type is one
            :func:`sniff_mime` knows and the bytes do not carry it.
        verify_magic_bytes (bool): When ``True``, the first bytes of
            every upload are sniffed (:func:`sniff_mime`) and the
            detected type must be consistent with the declared type /
            allow-list. Defends against polyglots and content/MIME
            mismatches. Only enable when every accepted format is one
            :func:`sniff_mime` recognizes (images, PDF) — otherwise a
            legitimate but unsniffable upload is rejected.
    """

    def __init__(
        self,
        source: str | Path | ObjectStorageClient | None = None,
        *,
        backend: UploadStorage | None = None,
        max_size_bytes: int | None = None,
        allowed_extensions: set[str] | None = None,
        allowed_mimetypes: set[str] | None = None,
        verify_magic_bytes: bool = False,
        require_known_signature: bool = True,
        chunk_size: int = 1024 * 1024,
    ) -> None:
        """Initialize with a local directory, a storage client, or a backend.

        Args:
            source (str | Path | ObjectStorageClient | None): Where uploads
                are persisted. A directory path stores files on local disk
                (created if missing); an ``AsyncS3Client``, a
                ``LocalObjectStorageClient`` or any other
                :class:`~tempest_fastapi_sdk.storage.ObjectStorageClient`
                stores them in its default bucket. The backend is fixed
                here, so callers never pass it per :meth:`save`. May be
                ``None`` only when a ready-made ``backend`` is supplied.
            backend (UploadStorage | None): A pre-built storage backend to
                use directly, bypassing the ``source``-based selection.
                Lets a facade such as
                :class:`~tempest_fastapi_sdk.utils.FileStoreUtils` construct one
                backend and share it. When given, ``source`` is used only
                to expose :attr:`upload_dir` (set from a path, ``None``
                otherwise) and no backend is built here.
            max_size_bytes (int | None): Reject uploads larger than
                this. ``None`` or ``0`` disables the size check -- ``0``
                means "no limit", matching ``UPLOAD_MAX_SIZE_BYTES`` in
                :class:`~tempest_fastapi_sdk.settings.UploadSettings`, so
                ``UploadUtils(**settings.upload_kwargs())`` honours the
                documented setting instead of rejecting every non-empty
                file.
            allowed_extensions (set[str] | None): Whitelist of file
                extensions. Leading dots and case are normalized
                internally so ``{"PNG", ".jpg"}`` works as expected.
                ``None`` or an empty set disables the check: an empty
                allow-list would refuse every upload, and the settings
                mixin documents an empty ``UPLOAD_ALLOWED_EXTENSIONS``
                as "any extension".
            allowed_mimetypes (set[str] | None): Whitelist of MIME
                types (case-insensitive, e.g. ``{"image/png"}``).
                ``None`` or an empty set disables the check, for the
                same reason as ``allowed_extensions``.
            verify_magic_bytes (bool): Sniff the first bytes of each
                upload and reject content that does not match its
                declared type / the allow-list. See the class
                attribute docs for the caveat. Default ``False``.
            require_known_signature (bool): Whether an upload whose
                signature :func:`sniff_mime` does not recognize is
                rejected. Only consulted when ``verify_magic_bytes`` is
                on. ``True`` is the historical behaviour and the safe
                default for an image-only allow-list; ``False`` is what
                a general file store wants, because plain text, CSV and
                JSON carry no signature at all and would otherwise be
                refused outright. With ``False`` a contradiction is
                still refused: declaring ``image/jpeg`` and sending
                bytes with no JPEG signature fails, because
                ``image/jpeg`` is in :data:`SNIFFABLE_MIMETYPES`.
            chunk_size (int): Stream read chunk in bytes. Defaults to
                1 MiB; raise to trade memory for fewer syscalls.

        Raises:
            ValueError: When neither ``source`` nor ``backend`` is given.
            ImportError: When the local backend is selected but the
                ``[upload]`` extra is not installed.
        """
        from tempest_fastapi_sdk.utils._upload_backend import upload_backend_for
        from tempest_fastapi_sdk.utils.storage_backends import LocalUploadStorage

        if backend is not None:
            self.upload_dir: Path | None = (
                Path(source) if isinstance(source, (str, Path)) else None
            )
            self._storage: UploadStorage = backend
        elif isinstance(source, (str, Path)):
            if _aiofiles is None:
                raise ImportError(
                    "UploadUtils requires the [upload] extra. "
                    "Install with `pip install tempest-fastapi-sdk[upload]`."
                )
            self.upload_dir = Path(source)
            self._storage = LocalUploadStorage(source)
        elif source is not None:
            self.upload_dir = None
            self._storage = upload_backend_for(source)
        else:
            raise ValueError("UploadUtils requires either `source` or `backend`.")
        self.max_size_bytes: int | None = max_size_bytes or None
        self.allowed_extensions: set[str] | None = (
            {ext.lower().lstrip(".") for ext in allowed_extensions}
            if allowed_extensions
            else None
        )
        self.allowed_mimetypes: set[str] | None = (
            {mime.lower() for mime in allowed_mimetypes} if allowed_mimetypes else None
        )
        self.verify_magic_bytes: bool = verify_magic_bytes
        self.require_known_signature: bool = require_known_signature
        self._chunk_size: int = chunk_size

    def validate(self, file: UploadFile) -> None:
        """Validate extension and MIME type before reading the stream.

        Size and content (magic bytes) cannot be checked here because
        they require reading the stream; they are enforced incrementally
        in :meth:`save` as bytes are consumed.

        Args:
            file (UploadFile): The FastAPI upload to validate.

        Raises:
            InvalidFileTypeException: If the extension or MIME type
                is not in the configured whitelist.
        """
        if self.allowed_extensions is not None:
            ext = Path(file.filename or "").suffix.lower().lstrip(".")
            if ext not in self.allowed_extensions:
                raise InvalidFileTypeException(
                    details={
                        "extension": ext,
                        "allowed": sorted(self.allowed_extensions),
                    },
                )
        if self.allowed_mimetypes is not None:
            mime = (file.content_type or "").lower()
            if mime not in self.allowed_mimetypes:
                raise InvalidFileTypeException(
                    details={
                        "mimetype": mime,
                        "allowed": sorted(self.allowed_mimetypes),
                    },
                )

    def _verify_content(
        self,
        prefix: bytes,
        file: UploadFile,
        content_validator: Callable[[bytes], bool] | None,
    ) -> None:
        """Run content checks against the first chunk of an upload.

        Applies the caller-supplied ``content_validator`` first, then —
        when ``verify_magic_bytes`` is enabled — sniffs the bytes and
        confirms the detected type is consistent with the allow-list (or,
        absent one, the declared ``Content-Type``).

        Args:
            prefix (bytes): The first chunk read from the stream.
            file (UploadFile): The upload being saved (for its declared
                ``Content-Type``).
            content_validator (Callable[[bytes], bool] | None): Optional
                caller predicate; returning ``False`` rejects the upload.

        Raises:
            InvalidFileTypeException: If a validator rejects the bytes,
                the signature is unrecognized, or the detected type does
                not match the declared type / allow-list.
        """
        if content_validator is not None and not content_validator(prefix):
            raise InvalidFileTypeException(
                details={
                    "reason": "content_validator rejected the upload bytes",
                },
            )

        if not self.verify_magic_bytes:
            return

        detected = sniff_mime(prefix)
        declared = _canonical_mime((file.content_type or "").lower())
        if detected is None:
            if self.require_known_signature or declared in SNIFFABLE_MIMETYPES:
                raise InvalidFileTypeException(
                    details={
                        "reason": "unrecognized file signature; declared content"
                        " type cannot be verified against the file's bytes",
                        "declared": declared,
                    },
                )
            return

        if self.allowed_mimetypes is not None:
            if detected not in self.allowed_mimetypes:
                raise InvalidFileTypeException(
                    details={
                        "reason": "file content does not match an allowed type",
                        "detected": detected,
                        "declared": declared,
                        "allowed": sorted(self.allowed_mimetypes),
                    },
                )
        elif declared and detected != declared:
            raise InvalidFileTypeException(
                details={
                    "reason": "file content does not match the declared content type",
                    "detected": detected,
                    "declared": declared,
                },
            )

    async def save(
        self,
        file: UploadFile,
        *,
        subdir: str = "",
        filename: str | None = None,
        keep_original_name: bool = False,
        content_validator: Callable[[bytes], bool] | None = None,
        hasher: Any | None = None,
    ) -> Path:
        """Validate and persist ``file`` to the configured backend.

        The backend is the one chosen at
        construction — the validation pipeline (extension / MIME / size /
        magic bytes / ``content_validator``) is identical for either.

        Args:
            file (UploadFile): The FastAPI upload.
            subdir (str): Optional sub-directory / key prefix
                (e.g. ``"avatars"``). Created on demand for local; used as
                a key prefix with a storage client.
            filename (str | None): Explicit final filename (e.g.
                ``f"{user_id}.jpg"``) for deterministic, addressable
                names. Reduced to its basename and guarded against path
                traversal. Takes precedence over ``keep_original_name``.
            keep_original_name (bool): When ``True`` (and ``filename`` is
                not given), preserves the upload's original filename;
                otherwise generates a UUID-based name with the original
                extension. Default ``False`` so collisions are
                impossible.
            content_validator (Callable[[bytes], bool] | None): Optional
                predicate run on the first chunk read from the stream.
                Returning ``False`` aborts the save (and removes the
                partial object) before any further bytes are written —
                e.g. ``lambda b: sniff_mime(b) in {"image/png"}``.

                It sees **only that first chunk**, which is what makes
                rejecting early cheap — and what makes it useless for
                anything that must read the whole file. Accumulating a
                SHA-256 inside it digests the first chunk and nothing
                else, and the result looks like a valid digest of the
                upload. Pass ``hasher`` for that.
            hasher (Any | None): A ``hashlib`` object fed **every** chunk
                as the file streams past, so the caller can read
                ``hasher.hexdigest()`` after ``save`` returns without a
                second pass over the stored object. Left ``None``,
                nothing is hashed.

        Returns:
            Path: ``Path(storage_key)`` — the key to read the file back
            (``downloads.download(str(result))``). Call ``str(result)``
            for the bare key.

        Raises:
            InvalidFileTypeException: If the extension/MIME violates the
                whitelist, the ``content_validator`` rejects the bytes,
                or ``verify_magic_bytes`` detects a content mismatch.
            FileTooLargeException: If the stream exceeds
                ``max_size_bytes`` mid-write; the partial object is
                removed before raising.
        """
        self.validate(file)

        resolved_name = self._resolve_filename(
            file,
            filename=filename,
            keep_original_name=keep_original_name,
        )
        return await self._save_via_storage(
            file,
            storage=self._storage,
            subdir=subdir,
            resolved_name=resolved_name,
            content_validator=content_validator,
            hasher=hasher,
        )

    async def _save_via_storage(
        self,
        file: UploadFile,
        *,
        storage: UploadStorage,
        subdir: str,
        resolved_name: str,
        content_validator: Callable[[bytes], bool] | None,
        hasher: Any | None = None,
    ) -> Path:
        """Validate + persist through an :class:`UploadStorage` backend.

        The first chunk read from ``file`` runs through
        :meth:`_verify_content` and then through the backend, so
        magic-byte + caller validators stay aligned with the local path.

        Args:
            file (UploadFile): Inbound upload.
            storage (UploadStorage): Backend conforming to :class:`UploadStorage`.
            subdir (str): Optional key prefix.
            resolved_name (str): Sanitized basename from
                :meth:`_resolve_filename`.
            content_validator (Callable[[bytes], bool] | None): Caller
                predicate forwarded to :meth:`_verify_content`.
            hasher (Any | None): ``hashlib`` object fed every chunk, or
                ``None``.

        Returns:
            Path: ``Path(storage_key)`` so the return type stays
            consistent with the local branch.
        """
        from collections.abc import AsyncIterator as _AsyncIterator

        key = f"{subdir.strip('/')}/{resolved_name}" if subdir else resolved_name

        first_chunk_verified = False

        async def _chunks() -> _AsyncIterator[bytes]:
            nonlocal first_chunk_verified
            while True:
                chunk = await file.read(self._chunk_size)
                if not chunk:
                    return
                if not first_chunk_verified:
                    first_chunk_verified = True
                    self._verify_content(chunk, file, content_validator)
                if hasher is not None:
                    hasher.update(chunk)
                yield chunk

        await storage.write_stream(
            key,
            _chunks(),
            content_type=file.content_type or "application/octet-stream",
            max_size_bytes=self.max_size_bytes,
        )
        return Path(key)

    def _resolve_filename(
        self,
        file: UploadFile,
        *,
        filename: str | None,
        keep_original_name: bool,
    ) -> str:
        """Compute the on-disk filename for an upload.

        Args:
            file (UploadFile): The upload being saved.
            filename (str | None): Explicit name override.
            keep_original_name (bool): Preserve the original name when
                no override is given.

        Returns:
            str: The basename to write under ``upload_dir``.

        Raises:
            InvalidFileTypeException: If ``filename`` reduces to an empty
                or path-only value (``""``, ``"."``, ``".."``).
        """
        original = Path(file.filename or "upload")

        if filename is not None:
            safe = Path(filename).name
            if not safe or safe in {".", ".."}:
                raise InvalidFileTypeException(
                    details={"filename": filename, "reason": "invalid name"},
                )
            return safe

        if keep_original_name:
            safe = Path(original.name).name
            if not safe or safe in {".", ".."}:
                return f"{uuid4().hex}{original.suffix}"
            return safe

        return f"{uuid4().hex}{original.suffix}"

    async def delete(self, key: Path | str) -> bool:
        """Delete a previously saved object via the configured backend.

        For the local backend the key resolves under the base directory
        (path-traversal attempts raise ``InvalidFileTypeException``); for
        a storage client it is the object key.

        Args:
            key (Path | str): The storage key returned by :meth:`save`.

        Returns:
            bool: ``True`` if the object existed and was deleted,
            ``False`` when it was already missing. With an
            ``AsyncS3Client`` it is always ``True``: S3 answers both cases
            the same way.

        Raises:
            InvalidFileTypeException: Local backend, when ``key`` resolves
                outside the base directory (path traversal attempt).
        """
        return await self._storage.delete(str(key))

    async def replace(
        self,
        old_key: Path | str | None,
        file: UploadFile,
        *,
        subdir: str = "",
        filename: str | None = None,
        keep_original_name: bool = False,
        content_validator: Callable[[bytes], bool] | None = None,
        hasher: Any | None = None,
    ) -> Path:
        """Save a new object and delete the one it replaces.

        The common "swap the user's avatar / attachment" flow in one call:
        the new file is persisted **first** (so a validation error or a
        write failure leaves the old object untouched), then ``old_key``
        is deleted through the same configured backend — avoiding the
        mistake of saving through one backend and deleting through another.

        Args:
            old_key (Path | str | None): Storage key of the object being
                replaced (typically the value currently stored on the
                model). ``None`` or empty skips the delete, so the same
                call works for the first upload and for replacements.
            file (UploadFile): The new FastAPI upload.
            subdir (str): Optional sub-directory / key prefix.
            filename (str | None): Explicit final filename. Same rules as
                :meth:`save`.
            keep_original_name (bool): Preserve the upload's original
                filename when ``filename`` is not given.
            content_validator (Callable[[bytes], bool] | None): Optional
                predicate run on the first chunk; see :meth:`save`.

        Returns:
            Path: ``Path(storage_key)`` of the newly saved object.

        Raises:
            InvalidFileTypeException: If validation rejects the new file
                (the old object is left intact).
            FileTooLargeException: If the new stream exceeds
                ``max_size_bytes`` (the old object is left intact).
        """
        new_key = await self.save(
            file,
            subdir=subdir,
            filename=filename,
            keep_original_name=keep_original_name,
            content_validator=content_validator,
            hasher=hasher,
        )
        if old_key and str(old_key) != str(new_key):
            await self.delete(old_key)
        return new_key


UPLOAD_READ_CHUNK_BYTES: int = 1 << 20
"""Chunk size :func:`read_upload_capped` reads with (1 MiB).

The ceiling is checked after every chunk, so an oversized upload costs at
most ``max_bytes`` plus one chunk of memory before it is refused.
"""


async def read_upload_capped(
    upload: UploadFile,
    *,
    max_bytes: int,
    label: str = "upload",
) -> bytes:
    """Read an uploaded file into memory, refusing one that is too large.

    Reads in :data:`UPLOAD_READ_CHUNK_BYTES` chunks and stops at the
    ceiling instead of calling ``await upload.read()`` and measuring
    afterwards: measuring afterwards means the oversized upload already
    occupied the memory it was meant to be denied. This is the reader
    every route of the SDK that takes a whole file into memory uses
    (``make_genai_router``'s ``/transcribe``, ``make_voice_router``, and
    ``make_vision_router``).

    Args:
        upload (UploadFile): The uploaded file.
        max_bytes (int): The largest accepted size, in bytes.
        label (str): What the file is, used in the error message
            (``"audio is larger than ... bytes"``). Defaults to
            ``"upload"``.

    Returns:
        bytes: The whole upload.

    Raises:
        UploadTooLargeException: When the upload exceeds ``max_bytes``
            (``413``, ``code="UPLOAD_TOO_LARGE"``); the ``details`` carry
            ``max_bytes``. Up to 0.348.0 this was a ``ValidationException``
            (``422``).
    """
    chunks: list[bytes] = []
    total = 0
    while chunk := await upload.read(UPLOAD_READ_CHUNK_BYTES):
        total += len(chunk)
        if total > max_bytes:
            raise UploadTooLargeException(
                message=f"{label} is larger than {max_bytes} bytes",
                details={"max_bytes": max_bytes},
            )
        chunks.append(chunk)
    return b"".join(chunks)


__all__: list[str] = [
    "HEIC_BRANDS",
    "HEIF_STRUCTURAL_BRANDS",
    "SNIFFABLE_MIMETYPES",
    "UPLOAD_READ_CHUNK_BYTES",
    "UploadUtils",
    "read_upload_capped",
    "sniff_mime",
]

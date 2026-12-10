"""File upload helpers with validation and local disk persistence.

Requires the ``[upload]`` extra. The dependency is imported lazily so
``import tempest_fastapi_sdk`` keeps working when the extra is not
installed — :class:`UploadUtils` raises :class:`ImportError` on first
instantiation instead.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any
from uuid import uuid4

if TYPE_CHECKING:
    from tempest_fastapi_sdk.storage.minio_client import AsyncMinIOClient
    from tempest_fastapi_sdk.utils.storage_backends import UploadStorage

try:
    import aiofiles as _aiofiles_mod

    _aiofiles: ModuleType | None = _aiofiles_mod
except ImportError:  # pragma: no cover - guarded by extras
    _aiofiles = None

from fastapi import UploadFile

from tempest_fastapi_sdk.exceptions.upload import (
    InvalidFileTypeException,
    UploadTooLargeException,
)

# Magic-byte signatures, compared against the first bytes of an upload.
# Used by :func:`sniff_mime` to detect what a file ACTUALLY is, so a
# polyglot declared as a benign MIME (e.g. an HTML+JS payload sent with
# ``Content-Type: image/jpeg``) can be rejected before it is trusted.
_MAGIC_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
    (b"%PDF-", "application/pdf"),
)

HEIC_BRANDS: frozenset[bytes] = frozenset(
    {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"hevm", b"hevs"},
)
"""ISO-BMFF ``ftyp`` brands of an HEVC-coded HEIF file (HEIC).

Ported from libheif's ``heif_get_file_mime_type``
(``libheif/api/libheif/heif_brands.cc``, commit ``1b2a9a8``), which maps
``heic``/``heix``/``heim``/``heis`` to ``image/heic`` and
``hevc``/``hevx``/``hevm``/``hevs`` to ``image/heic-sequence``: the
HEVC-coded brands of HEIF (ISO/IEC 23008-12). :func:`sniff_mime` folds
both groups into ``image/heic``, so an image sequence
declared as ``image/heic`` is not refused as a contradiction.

AV1 brands (``avif``, ``avis``) are deliberately absent: an AVIF file is
a HEIF container too, but not HEIC.
"""

HEIF_STRUCTURAL_BRANDS: frozenset[bytes] = frozenset({b"mif1", b"msf1"})
"""Codec-neutral HEIF brands (image item, image sequence).

Ported from libheif's ``heif_get_file_mime_type``
(``libheif/api/libheif/heif_brands.cc``, commit ``1b2a9a8``), which reports
them as the generic ``image/heif``/``image/heif-sequence``. Some encoders
write one of them as the major brand of an HEIC file, and others of an
AVIF file, so on their own they do not say which codec is inside:
:func:`sniff_mime` reports ``image/heic`` for them only when a compatible
brand of the ``ftyp`` box is in :data:`HEIC_BRANDS`.
"""

SNIFFABLE_MIMETYPES: frozenset[str] = frozenset(
    {mime for _signature, mime in _MAGIC_SIGNATURES} | {"image/webp", "image/heic"},
)
"""The MIME types :func:`sniff_mime` can recognize from the bytes.

A type outside this set carries no signature to check — plain text, CSV,
JSON, most office and archive formats — so "no signature found" says
nothing about it. Membership is what lets
``require_known_signature=False`` tell a contradiction (declared
``image/jpeg``, no JPEG signature) apart from an unverifiable upload
(declared ``text/csv``, and text has no magic bytes).
"""

# MIME aliases treated as equivalent when comparing a sniffed type
# against the declared ``Content-Type`` (no ``allowed_mimetypes`` set).
_MIME_ALIASES: dict[str, str] = {
    "image/jpg": "image/jpeg",
    "image/pjpeg": "image/jpeg",
    "image/x-png": "image/png",
}


def _canonical_mime(mime: str) -> str:
    """Return the canonical form of a MIME type, resolving known aliases.

    Args:
        mime (str): A (possibly lowercased) MIME type.

    Returns:
        str: The canonical MIME type (e.g. ``image/jpg`` → ``image/jpeg``).
    """
    return _MIME_ALIASES.get(mime, mime)


def sniff_mime(prefix: bytes) -> str | None:
    """Detect a file's MIME type from its leading bytes.

    Performs magic-byte sniffing on the first bytes read from an upload
    stream and returns the MIME the bytes actually represent — regardless
    of the ``Content-Type`` the client declared. Compare the result with
    the declared type (or an allow-list) to reject content/declaration
    mismatches such as an HTML payload uploaded as ``image/jpeg``.

    Recognizes JPEG, PNG, GIF, BMP, WebP, HEIC and PDF. Returns ``None``
    for anything else (text, archives, office documents, audio/video
    containers, AVIF, …) — absence of a match means "not one of the
    sniffable binary formats", not "invalid".

    HEIC is an ISO-BMFF ``ftyp`` box: ``prefix[4:8]`` is ``ftyp`` and
    ``prefix[8:12]`` the major brand. A major brand in
    :data:`HEIC_BRANDS` is HEIC; a codec-neutral one
    (:data:`HEIF_STRUCTURAL_BRANDS`) is HEIC only when a compatible brand
    of the box (from byte 16 up to the box size) is in
    :data:`HEIC_BRANDS`. An AVIF file (major brand ``avif``, or ``mif1``
    with only AV1 compatible brands) returns ``None``.

    Args:
        prefix (bytes): The first bytes of the file (≥32 bytes
            recommended so the WebP ``RIFF…WEBP`` marker and the
            compatible brands of an HEIF ``ftyp`` box can be checked;
            shorter inputs still match the fixed-prefix signatures).

    Returns:
        str | None: The detected MIME type, or ``None`` when no known
            signature matches.
    """
    for signature, mime in _MAGIC_SIGNATURES:
        if prefix.startswith(signature):
            return mime
    if prefix[:4] == b"RIFF" and prefix[8:12] == b"WEBP":
        return "image/webp"
    if prefix[4:8] == b"ftyp" and _is_heic_ftyp(prefix):
        return "image/heic"
    return None


def _is_heic_ftyp(prefix: bytes) -> bool:
    """Tell whether an ISO-BMFF ``ftyp`` box declares an HEIC file.

    Args:
        prefix (bytes): The first bytes of the file, already known to
            carry ``ftyp`` at ``prefix[4:8]``.

    Returns:
        bool: ``True`` when the major brand is in :data:`HEIC_BRANDS`, or
        when it is in :data:`HEIF_STRUCTURAL_BRANDS` and a compatible
        brand (read up to the box size, bounded by ``prefix``) is in
        :data:`HEIC_BRANDS`.
    """
    major = prefix[8:12]
    if major in HEIC_BRANDS:
        return True
    if major not in HEIF_STRUCTURAL_BRANDS:
        return False
    box_end = min(int.from_bytes(prefix[:4], "big"), len(prefix))
    return any(
        prefix[offset : offset + 4] in HEIC_BRANDS
        for offset in range(16, box_end - 3, 4)
    )


class UploadUtils:
    """Persist uploaded files to local disk with opt-in validation.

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
            with a path; ``None`` in MinIO mode.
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
        source: str | Path | AsyncMinIOClient | None = None,
        *,
        backend: UploadStorage | None = None,
        max_size_bytes: int | None = None,
        allowed_extensions: set[str] | None = None,
        allowed_mimetypes: set[str] | None = None,
        verify_magic_bytes: bool = False,
        require_known_signature: bool = True,
        chunk_size: int = 1024 * 1024,
    ) -> None:
        """Initialize with a local directory, a MinIO client, or a backend.

        Args:
            source (str | Path | AsyncMinIOClient | None): Where uploads
                are persisted. A directory path stores files on local disk
                (created if missing); an ``AsyncMinIOClient`` stores them
                in its bucket. The backend is fixed here, so callers never
                pass it per :meth:`save`. May be ``None`` only when a
                ready-made ``backend`` is supplied.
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
        from tempest_fastapi_sdk.utils.storage_backends import (
            LocalUploadStorage,
            MinIOUploadStorage,
        )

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
            self._storage = MinIOUploadStorage(source)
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

        The backend (local disk or MinIO) is the one chosen at
        construction — the validation pipeline (extension / MIME / size /
        magic bytes / ``content_validator``) is identical for either.

        Args:
            file (UploadFile): The FastAPI upload.
            subdir (str): Optional sub-directory / key prefix
                (e.g. ``"avatars"``). Created on demand for local; used as
                a key prefix for MinIO.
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
        MinIO it is the object key.

        Args:
            key (Path | str): The storage key returned by :meth:`save`.

        Returns:
            bool: ``True`` if the object existed and was deleted,
            ``False`` when it was already missing.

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

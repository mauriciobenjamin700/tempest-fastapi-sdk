"""Tests for tempest_fastapi_sdk.utils.upload.UploadUtils."""

from io import BytesIO
from pathlib import Path

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from tempest_fastapi_sdk.exceptions import (
    FileTooLargeException,
    InvalidFileTypeException,
    UploadTooLargeException,
)
from tempest_fastapi_sdk.settings import UploadSettings
from tempest_fastapi_sdk.utils import (
    HEIC_BRANDS,
    HEIF_STRUCTURAL_BRANDS,
    SNIFFABLE_MIMETYPES,
    UPLOAD_READ_CHUNK_BYTES,
    UploadUtils,
    read_upload_capped,
    sniff_mime,
)

# Minimal valid magic-byte prefixes for the formats sniff_mime knows.
_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01" + b"\x00" * 16
_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
_GIF = b"GIF89a" + b"\x00" * 16
_WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 8
_PDF = b"%PDF-1.7\n" + b"\x00" * 16

# First 40 bytes of an 8x8 image saved by pillow-heif 1.8.1 (libheif 1.23.6,
# x265) as HEIF and by Pillow 13.0.0 as AVIF.
_HEIC_PILLOW_HEIF = (
    b"\x00\x00\x00\x1cftypheic\x00\x00\x00\x00mif1heicmiaf"
    b"\x00\x00\x01|meta\x00\x00\x00\x00"
)
_AVIF_PILLOW = (
    b"\x00\x00\x00 ftypavif\x00\x00\x00\x00avifmif1miafMA1B\x00\x00\x00\xebmeta"
)


def _ftyp(major: bytes, *compatible: bytes) -> bytes:
    """Build an ISO-BMFF ``ftyp`` box followed by the start of a ``meta`` box."""
    size = 16 + 4 * len(compatible)
    box = size.to_bytes(4, "big") + b"ftyp" + major + b"\x00\x00\x00\x00"
    return box + b"".join(compatible) + b"\x00\x00\x01\x00meta"


def _make_upload(
    content: bytes,
    *,
    filename: str = "test.png",
    content_type: str = "image/png",
) -> UploadFile:
    """Build a FastAPI UploadFile backed by an in-memory buffer."""
    return UploadFile(
        file=BytesIO(content),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


class TestSave:
    async def test_persists_to_disk(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path)
        upload = _make_upload(b"hello world")
        # save() returns the storage KEY (relative); the file lives under
        # the backend's base dir.
        key = await utils.save(upload)
        assert (tmp_path / key).read_bytes() == b"hello world"

    async def test_uuid_filename_by_default(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path)
        upload = _make_upload(b"x", filename="original.png")
        path = await utils.save(upload)
        # The hashed filename keeps the original extension only.
        assert path.suffix == ".png"
        assert path.name != "original.png"

    async def test_keep_original_name(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path)
        upload = _make_upload(b"x", filename="original.png")
        path = await utils.save(upload, keep_original_name=True)
        assert path.name == "original.png"

    async def test_subdir_creates_directory(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path)
        upload = _make_upload(b"x")
        path = await utils.save(upload, subdir="avatars")
        assert path.parent.name == "avatars"


class TestValidation:
    async def test_rejects_disallowed_extension(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path, allowed_extensions={"jpg"})
        upload = _make_upload(
            b"x",
            filename="bad.exe",
            content_type="application/octet-stream",
        )
        with pytest.raises(InvalidFileTypeException):
            await utils.save(upload)

    async def test_accepts_allowed_extension_case_insensitive(
        self, tmp_path: Path
    ) -> None:
        utils = UploadUtils(tmp_path, allowed_extensions={"PNG"})
        upload = _make_upload(b"x", filename="img.png")
        key = await utils.save(upload)
        assert (tmp_path / key).exists()

    async def test_rejects_disallowed_mimetype(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path, allowed_mimetypes={"image/png"})
        upload = _make_upload(
            b"x",
            filename="virus.exe",
            content_type="application/octet-stream",
        )
        with pytest.raises(InvalidFileTypeException):
            await utils.save(upload)

    async def test_rejects_oversize_upload(self, tmp_path: Path) -> None:
        utils = UploadUtils(
            tmp_path,
            max_size_bytes=10,
            chunk_size=4,
        )
        upload = _make_upload(b"x" * 100)
        with pytest.raises(FileTooLargeException):
            await utils.save(upload)
        # Partial file must be cleaned up on overflow.
        leftovers = list(tmp_path.iterdir())
        assert leftovers == []


class TestHeicVerification:
    async def test_verify_magic_bytes_accepts_declared_heic(
        self,
        tmp_path: Path,
    ) -> None:
        """Before ``sniff_mime`` knew HEIC, this upload was a 415."""
        utils = UploadUtils(
            tmp_path,
            allowed_mimetypes={"image/heic"},
            verify_magic_bytes=True,
        )
        key = await utils.save(
            _make_upload(
                _HEIC_PILLOW_HEIF,
                filename="photo.heic",
                content_type="image/heic",
            ),
        )
        assert (tmp_path / key).read_bytes() == _HEIC_PILLOW_HEIF

    async def test_verify_magic_bytes_rejects_avif_declared_as_heic(
        self,
        tmp_path: Path,
    ) -> None:
        utils = UploadUtils(
            tmp_path,
            allowed_mimetypes={"image/heic"},
            verify_magic_bytes=True,
        )
        with pytest.raises(InvalidFileTypeException):
            await utils.save(
                _make_upload(
                    _AVIF_PILLOW,
                    filename="photo.heic",
                    content_type="image/heic",
                ),
            )


class TestUnrestrictedSentinels:
    """Empty allow-lists and a zero size cap mean "no restriction".

    ``UploadSettings`` documents ``UPLOAD_ALLOWED_EXTENSIONS=set()`` and
    ``UPLOAD_ALLOWED_MIMETYPES=set()`` as "any" and
    ``UPLOAD_MAX_SIZE_BYTES=0`` as "disables the check", and
    ``upload_kwargs()`` forwards those values verbatim. Before the fix the
    constructor treated an empty set as an allow-list that matches
    nothing, so the settings defaults refused every upload with 415.
    """

    async def test_empty_allowlists_accept_any_file(self, tmp_path: Path) -> None:
        utils = UploadUtils(
            tmp_path,
            allowed_extensions=set(),
            allowed_mimetypes=set(),
        )
        upload = _make_upload(b"hello", filename="a.txt", content_type="text/plain")
        key = await utils.save(upload)
        assert (tmp_path / key).read_bytes() == b"hello"
        assert utils.allowed_extensions is None
        assert utils.allowed_mimetypes is None

    async def test_zero_size_cap_disables_the_check(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path, max_size_bytes=0, chunk_size=4)
        upload = _make_upload(b"x" * 100)
        key = await utils.save(upload)
        assert (tmp_path / key).read_bytes() == b"x" * 100
        assert utils.max_size_bytes is None

    async def test_settings_defaults_accept_an_upload(self, tmp_path: Path) -> None:
        settings = UploadSettings(UPLOAD_DIR=str(tmp_path), UPLOAD_MAX_SIZE_BYTES=0)
        utils = UploadUtils(**settings.upload_kwargs())
        upload = _make_upload(b"hello", filename="a.txt", content_type="text/plain")
        key = await utils.save(upload)
        assert (tmp_path / key).read_bytes() == b"hello"


class TestDelete:
    async def test_delete_removes_file(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path)
        key = await utils.save(_make_upload(b"x"))
        assert await utils.delete(key) is True
        assert not (tmp_path / key).exists()

    async def test_delete_missing_returns_false(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path)
        assert await utils.delete("ghost") is False

    async def test_delete_rejects_relative_traversal(self, tmp_path: Path) -> None:
        upload_dir = tmp_path / "uploads"
        upload_dir.mkdir()
        outside = tmp_path / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        utils = UploadUtils(upload_dir)
        with pytest.raises(InvalidFileTypeException):
            await utils.delete("../outside.txt")
        assert outside.exists()


class TestReplace:
    async def test_saves_new_and_deletes_old(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path)
        old_key = await utils.save(_make_upload(b"old"))
        assert (tmp_path / old_key).exists()

        new_key = await utils.replace(old_key, _make_upload(b"new"))
        assert (tmp_path / new_key).read_bytes() == b"new"
        # The old object is gone.
        assert not (tmp_path / old_key).exists()
        assert new_key != old_key

    async def test_none_old_key_just_saves(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path)
        new_key = await utils.replace(None, _make_upload(b"first"))
        assert (tmp_path / new_key).read_bytes() == b"first"

    async def test_old_object_kept_when_new_file_invalid(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path, allowed_extensions={"png"})
        old_key = await utils.save(_make_upload(b"old"))
        # New file has a disallowed extension → save fails before delete.
        with pytest.raises(InvalidFileTypeException):
            await utils.replace(
                old_key,
                _make_upload(b"new", filename="evil.exe", content_type="image/png"),
            )
        # The old object must survive a rejected replacement.
        assert (tmp_path / old_key).exists()


class TestSniffMime:
    def test_recognizes_jpeg(self) -> None:
        assert sniff_mime(_JPEG) == "image/jpeg"

    def test_recognizes_png(self) -> None:
        assert sniff_mime(_PNG) == "image/png"

    def test_recognizes_gif(self) -> None:
        assert sniff_mime(_GIF) == "image/gif"

    def test_recognizes_webp(self) -> None:
        assert sniff_mime(_WEBP) == "image/webp"

    def test_recognizes_pdf(self) -> None:
        assert sniff_mime(_PDF) == "application/pdf"

    def test_recognizes_heic_written_by_libheif(self) -> None:
        assert sniff_mime(_HEIC_PILLOW_HEIF) == "image/heic"

    def test_heic_brands_are_the_hevc_brands_of_libheif(self) -> None:
        """Pinned against libheif's ``heif_get_file_mime_type`` (commit 1b2a9a8)."""
        assert (
            frozenset(
                {
                    b"heic",
                    b"heix",
                    b"heim",
                    b"heis",
                    b"hevc",
                    b"hevx",
                    b"hevm",
                    b"hevs",
                },
            )
            == HEIC_BRANDS
        )
        assert frozenset({b"mif1", b"msf1"}) == HEIF_STRUCTURAL_BRANDS

    @pytest.mark.parametrize("brand", sorted(HEIC_BRANDS))
    def test_recognizes_every_heic_major_brand(self, brand: bytes) -> None:
        assert sniff_mime(_ftyp(brand, b"mif1", brand)) == "image/heic"

    @pytest.mark.parametrize("structural", sorted(HEIF_STRUCTURAL_BRANDS))
    def test_structural_major_brand_with_heic_compatible_brand(
        self,
        structural: bytes,
    ) -> None:
        assert sniff_mime(_ftyp(structural, structural, b"heic")) == "image/heic"

    @pytest.mark.parametrize(
        "payload",
        [
            _AVIF_PILLOW,
            _ftyp(b"avif", b"avif", b"mif1", b"miaf"),
            _ftyp(b"avis", b"avis", b"msf1", b"miaf"),
            _ftyp(b"mif1", b"mif1", b"avif", b"miaf"),
            _ftyp(b"msf1", b"msf1", b"avis"),
            _ftyp(b"mif1"),
            _ftyp(b"isom", b"isom", b"mp41"),
        ],
    )
    def test_avif_and_other_iso_bmff_are_not_heic(self, payload: bytes) -> None:
        """AVIF shares the HEIF container (and often ``mif1``) but is not HEIC."""
        assert sniff_mime(payload) is None

    def test_compatible_brands_past_the_box_size_are_ignored(self) -> None:
        """A ``heic`` inside the next box does not make a bare ``mif1`` HEIC."""
        payload = b"\x00\x00\x00\x10ftypmif1\x00\x00\x00\x00heic"
        assert sniff_mime(payload) is None

    def test_sniffable_mimetypes_lists_heic(self) -> None:
        assert "image/heic" in SNIFFABLE_MIMETYPES

    @pytest.mark.parametrize(
        "payload",
        [
            b"<!DOCTYPE html><script>alert(1)</script>",
            b"GIF",  # too short / not a full signature
            b"plain text content here",
            b"",
        ],
    )
    def test_returns_none_for_unknown_bytes(self, payload: bytes) -> None:
        assert sniff_mime(payload) is None


class TestFilenameOverride:
    async def test_explicit_filename_is_used(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path)
        path = await utils.save(
            _make_upload(_PNG, filename="whatever.png"),
            filename="42.jpg",
        )
        assert path.name == "42.jpg"

    async def test_filename_reduced_to_basename(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path)
        key = await utils.save(
            _make_upload(_PNG),
            filename="../../etc/passwd",
        )
        assert key.name == "passwd"
        assert (tmp_path / key).exists()

    @pytest.mark.parametrize("bad", [".", "..", "/"])
    async def test_invalid_filename_rejected(self, tmp_path: Path, bad: str) -> None:
        utils = UploadUtils(tmp_path)
        with pytest.raises(InvalidFileTypeException):
            await utils.save(_make_upload(_PNG), filename=bad)


class TestContentValidator:
    async def test_passing_validator_saves(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path)
        key = await utils.save(
            _make_upload(_PNG),
            content_validator=lambda b: sniff_mime(b) == "image/png",
        )
        assert (tmp_path / key).exists()

    async def test_failing_validator_rejects_and_cleans_up(
        self, tmp_path: Path
    ) -> None:
        utils = UploadUtils(tmp_path)
        with pytest.raises(InvalidFileTypeException):
            await utils.save(
                _make_upload(b"<script>", filename="x.png"),
                content_validator=lambda b: sniff_mime(b) == "image/png",
            )
        assert list(tmp_path.iterdir()) == []


class TestVerifyMagicBytes:
    async def test_matching_content_passes(self, tmp_path: Path) -> None:
        utils = UploadUtils(
            tmp_path,
            allowed_mimetypes={"image/png", "image/jpeg"},
            verify_magic_bytes=True,
        )
        upload = _make_upload(_PNG, filename="a.png", content_type="image/png")
        key = await utils.save(upload)
        assert (tmp_path / key).exists()

    async def test_polyglot_declared_as_image_rejected(self, tmp_path: Path) -> None:
        """HTML+JS payload sent as image/png must be rejected."""
        utils = UploadUtils(
            tmp_path,
            allowed_mimetypes={"image/png"},
            verify_magic_bytes=True,
        )
        upload = _make_upload(
            b"<!DOCTYPE html><script>alert(1)</script>" + b"\x00" * 16,
            filename="evil.png",
            content_type="image/png",
        )
        with pytest.raises(InvalidFileTypeException):
            await utils.save(upload)
        assert list(tmp_path.iterdir()) == []

    async def test_real_image_but_not_in_allowlist_rejected(
        self, tmp_path: Path
    ) -> None:
        """A genuine PNG is rejected when only JPEG is allowed."""
        utils = UploadUtils(
            tmp_path,
            allowed_mimetypes={"image/jpeg"},
            verify_magic_bytes=True,
        )
        # Extension/MIME checks happen first; declare jpeg so we reach
        # the magic-byte stage, where the PNG signature is caught.
        upload = _make_upload(_PNG, filename="a.jpg", content_type="image/jpeg")
        with pytest.raises(InvalidFileTypeException):
            await utils.save(upload)

    async def test_jpg_jpeg_alias_accepted(self, tmp_path: Path) -> None:
        """Declared image/jpg matches the sniffed image/jpeg."""
        utils = UploadUtils(tmp_path, verify_magic_bytes=True)
        upload = _make_upload(_JPEG, filename="a.jpg", content_type="image/jpg")
        key = await utils.save(upload)
        assert (tmp_path / key).exists()

    async def test_mismatch_without_allowlist_rejected(self, tmp_path: Path) -> None:
        """Without an allow-list, sniffed type must match declared."""
        utils = UploadUtils(tmp_path, verify_magic_bytes=True)
        upload = _make_upload(_PNG, filename="a.jpg", content_type="image/jpeg")
        with pytest.raises(InvalidFileTypeException):
            await utils.save(upload)

    async def test_unrecognized_signature_rejected(self, tmp_path: Path) -> None:
        utils = UploadUtils(tmp_path, verify_magic_bytes=True)
        upload = _make_upload(
            b"just plain text" + b"\x00" * 16,
            filename="a.png",
            content_type="image/png",
        )
        with pytest.raises(InvalidFileTypeException):
            await utils.save(upload)


class TestReadUploadCapped:
    async def test_reads_an_upload_at_the_ceiling(self) -> None:
        upload = _make_upload(b"x" * 32)
        assert await read_upload_capped(upload, max_bytes=32) == b"x" * 32

    async def test_refuses_one_byte_over_with_the_label(self) -> None:
        upload = _make_upload(b"x" * 33)
        with pytest.raises(UploadTooLargeException) as info:
            await read_upload_capped(upload, max_bytes=32, label="image")
        assert info.value.status_code == 413
        assert info.value.code == "UPLOAD_TOO_LARGE"
        assert info.value.details == {"max_bytes": 32}
        assert "image is larger than 32 bytes" in str(info.value.detail)

    async def test_stops_reading_after_the_chunk_that_crosses(self) -> None:
        upload = _make_upload(b"x" * (UPLOAD_READ_CHUNK_BYTES * 4))
        with pytest.raises(UploadTooLargeException, match="larger than"):
            await read_upload_capped(upload, max_bytes=10)
        assert upload.file.tell() == UPLOAD_READ_CHUNK_BYTES

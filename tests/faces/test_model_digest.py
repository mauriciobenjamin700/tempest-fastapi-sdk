"""The model packs are pinned by SHA-256, downloaded or cached.

The archive is served from a ``file://`` URL, so nothing touches the
network: what is under test is what :func:`ensure_models` does with bytes
it did not expect.
"""

from __future__ import annotations

import dataclasses
import hashlib
import zipfile
from pathlib import Path

import pytest

from tempest_fastapi_sdk.faces import (
    LARGE_PACK,
    LIGHT_PACK,
    FaceModelPack,
    ensure_models,
)

DETECTOR_BYTES: bytes = b"ARBITRARY-DETECTOR-BYTES"
RECOGNIZER_BYTES: bytes = b"ARBITRARY-RECOGNIZER-BYTES"


def _archive(tmp_path: Path, pack: FaceModelPack) -> str:
    """Build a zip holding arbitrary bytes under the pack's model names.

    Args:
        tmp_path (Path): Where to write the archive.
        pack (FaceModelPack): Whose member names to use.

    Returns:
        str: A ``file://`` URL to the archive.
    """
    path = tmp_path / "upstream" / f"{pack.name}.zip"
    path.parent.mkdir(parents=True)
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr(f"{pack.name}/{pack.detector}", DETECTOR_BYTES)
        bundle.writestr(f"{pack.name}/{pack.recognizer}", RECOGNIZER_BYTES)
    return path.as_uri()


class TestPinnedPacks:
    def test_the_built_in_packs_pin_both_models(self) -> None:
        """Each built-in pack names the digest of both models.

        Taken from the models this SDK downloaded from the insightface
        v0.7 release into the maintainer's cache; ``ensure_models``
        accepted that cache with these values pinned.
        """
        assert LIGHT_PACK.detector_sha256 == (
            "5e4447f50245bbd7966bd6c0fa52938c61474a04ec7def48753668a9d8b4ea3a"
        )
        assert LIGHT_PACK.recognizer_sha256 == (
            "9cc6e4a75f0e2bf0b1aed94578f144d15175f357bdc05e815e5c4a02b319eb4f"
        )
        assert LARGE_PACK.detector_sha256 == (
            "5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91"
        )
        assert LARGE_PACK.recognizer_sha256 == (
            "4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43"
        )


class TestDownload:
    def test_a_swapped_archive_is_refused_and_not_cached(self, tmp_path: Path) -> None:
        """Arbitrary bytes behind the pack URL never reach the cache.

        Args:
            tmp_path (Path): Scratch directory.
        """
        pack = dataclasses.replace(LIGHT_PACK, url=_archive(tmp_path, LIGHT_PACK))
        cache = tmp_path / "cache"
        with pytest.raises(OSError, match="SHA-256"):
            ensure_models(pack, cache)
        assert not (cache / pack.name / pack.detector).exists()
        assert not (cache / pack.name / pack.recognizer).exists()
        assert not (cache / f"{pack.name}.zip").exists()

    def test_matching_digests_are_cached(self, tmp_path: Path) -> None:
        """Bytes whose digests match the pack land in the cache.

        Args:
            tmp_path (Path): Scratch directory.
        """
        pack = dataclasses.replace(
            LIGHT_PACK,
            url=_archive(tmp_path, LIGHT_PACK),
            detector_sha256=hashlib.sha256(DETECTOR_BYTES).hexdigest(),
            recognizer_sha256=hashlib.sha256(RECOGNIZER_BYTES).hexdigest(),
        )
        detector, recognizer = ensure_models(pack, tmp_path / "cache")
        assert detector.read_bytes() == DETECTOR_BYTES
        assert recognizer.read_bytes() == RECOGNIZER_BYTES

    def test_a_pack_without_digests_is_not_checked(self, tmp_path: Path) -> None:
        """A pack built without the new fields keeps the old behavior.

        Args:
            tmp_path (Path): Scratch directory.
        """
        pack = FaceModelPack(
            name="custom",
            url=_archive(tmp_path, LIGHT_PACK),
            detector=LIGHT_PACK.detector,
            recognizer=LIGHT_PACK.recognizer,
            embedding_dimensions=512,
            megabytes=1,
        )
        detector, _ = ensure_models(pack, tmp_path / "cache")
        assert detector.read_bytes() == DETECTOR_BYTES


class TestCache:
    def test_a_tampered_cache_is_refused(self, tmp_path: Path) -> None:
        """A cached model that changed since it was written raises.

        Args:
            tmp_path (Path): Scratch directory.
        """
        directory = tmp_path / LIGHT_PACK.name
        directory.mkdir()
        (directory / LIGHT_PACK.detector).write_bytes(DETECTOR_BYTES)
        (directory / LIGHT_PACK.recognizer).write_bytes(b"TAMPERED-CACHE")
        with pytest.raises(OSError, match="SHA-256"):
            ensure_models(LIGHT_PACK, tmp_path)

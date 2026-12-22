"""The ONNX models the face pipeline runs, and fetching them.

Two models do the work: a detector that finds faces and their five
landmarks, and a recognizer that turns an aligned crop into a comparable
vector. Neither is bundled — weights do not belong in a wheel most
services install for other reasons — and :func:`ensure_models` fetches
them once into a cache the deployment can bake into an image.

**Why not insightface, which packages this already.** Measured: it
installs 558 MB across 24 packages, and its ``opencv-python`` dependency
links against five GL libraries, so a slim container needs system
graphics libraries to recognise a face. Running the same ONNX models
directly needs ``onnxruntime``, NumPy and Pillow — which this SDK already
carries for other features — and no system libraries at all. The
detection decoding and the alignment transform are the code that buys
that, and they are closed-form geometry rather than a long tail.
"""

from __future__ import annotations

import hashlib
import logging
import os
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

_LOGGER: logging.Logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class FaceModelPack:
    """A downloadable pair of detection and recognition models.

    Attributes:
        name (str): Pack name, used as the cache directory.
        url (str): Archive to fetch.
        detector (str): Detection model file inside the archive.
        recognizer (str): Recognition model file inside the archive.
        embedding_dimensions (int): Length of the vectors it produces.
        megabytes (int): Approximate size of the two models on disk,
            for the log line and the docs.
        detector_sha256 (str | None): Expected SHA-256 (hex) of the
            detection model. :func:`ensure_models` refuses a file whose
            digest differs, freshly extracted or already cached. ``None``
            skips the check, which is what a pack built before the field
            existed gets.
        recognizer_sha256 (str | None): Expected SHA-256 (hex) of the
            recognition model, checked the same way.
    """

    name: str
    url: str
    detector: str
    recognizer: str
    embedding_dimensions: int
    megabytes: int
    detector_sha256: str | None = None
    recognizer_sha256: str | None = None


_RELEASE: str = "https://github.com/deepinsight/insightface/releases/download/v0.7"

LIGHT_PACK: FaceModelPack = FaceModelPack(
    name="buffalo_s",
    url=f"{_RELEASE}/buffalo_s.zip",
    detector="det_500m.onnx",
    recognizer="w600k_mbf.onnx",
    embedding_dimensions=512,
    megabytes=16,
    detector_sha256="5e4447f50245bbd7966bd6c0fa52938c61474a04ec7def48753668a9d8b4ea3a",
    recognizer_sha256="9cc6e4a75f0e2bf0b1aed94578f144d15175f357bdc05e815e5c4a02b319eb4f",
)
"""The default pack: SCRFD-500M detection plus MobileFaceNet recognition.

Measured against the large pack with ``scripts/face_separation.py``, over
six generated portraits: same person 0.898-0.991 against 0.932-0.992, and
different people at most 0.285 against 0.231 — a gap of 0.614 against
0.701. Detection ran at 23 ms per image against 178 ms on the machine that
took the numbers, so read the ratio rather than the absolute times.

Twelve times smaller, seven times faster, for a gap that stays wide enough
to leave the 0.45 threshold uncontested. The large pack earns its size
where the margin narrows: on a tight 112x112 crop it found one face fewer
than this one (``n=29`` against ``n=30``), which is the kind of case its
heavier detector exists for.
"""

LARGE_PACK: FaceModelPack = FaceModelPack(
    name="buffalo_l",
    url=f"{_RELEASE}/buffalo_l.zip",
    detector="det_10g.onnx",
    recognizer="w600k_r50.onnx",
    embedding_dimensions=512,
    megabytes=191,
    detector_sha256="5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91",
    recognizer_sha256="4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43",
)
"""SCRFD-10G plus a ResNet50 recognizer.

Tighter separation than :data:`LIGHT_PACK` — a 0.701 gap against 0.614,
measured by ``scripts/face_separation.py`` — at twelve times the size and
roughly eight times the detection latency on the machine that took the
numbers. Worth it when faces are small, poorly lit or partially turned:
the cases where the margin matters, and where the lighter detector starts
missing faces the heavier one still finds.
"""

PACKS: Mapping[str, FaceModelPack] = {
    LIGHT_PACK.name: LIGHT_PACK,
    LARGE_PACK.name: LARGE_PACK,
}
"""Pack name to definition, for the CLI and for ``pack=`` by string."""


def default_cache_dir() -> Path:
    """Return where model packs are cached.

    Honors ``TEMPEST_FACE_MODEL_DIR`` first so a deployment can point at
    a baked image layer or a mounted volume.

    Returns:
        Path: The cache root. Not created here.
    """
    override = os.environ.get("TEMPEST_FACE_MODEL_DIR")
    if override:
        return Path(override)
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "tempest" / "faces"


def resolve_pack(pack: FaceModelPack | str) -> FaceModelPack:
    """Accept a pack or its name.

    Args:
        pack (FaceModelPack | str): The pack, or a key of :data:`PACKS`.

    Returns:
        FaceModelPack: The resolved pack.

    Raises:
        ValueError: When the name is unknown. The message lists the ones
            that exist, so a typo is one read away from fixed.
    """
    if isinstance(pack, FaceModelPack):
        return pack
    try:
        return PACKS[pack]
    except KeyError as exc:
        available = ", ".join(sorted(PACKS))
        raise ValueError(f"unknown pack {pack!r}; available: {available}") from exc


def ensure_models(
    pack: FaceModelPack | str = LIGHT_PACK,
    cache_dir: str | Path | None = None,
) -> tuple[Path, Path]:
    """Download a model pack if it is not cached, and return both paths.

    Call it at build or startup time. Leaving it to the first request
    means one caller pays the download inside their timeout.

    The built-in packs pin the SHA-256 of both models. Every file is
    checked each time it is resolved, freshly extracted or already
    cached: a model swapped in the upstream release, or a cache someone
    else wrote to, raises instead of changing what the face pipeline
    matches. An extracted file that fails the check is never written to
    the cache. A pack whose digest fields are ``None`` skips the check.

    Args:
        pack (FaceModelPack | str): Which pack to ensure.
        cache_dir (str | Path | None): Where to keep it. ``None`` uses
            :func:`default_cache_dir`.

    Returns:
        tuple[Path, Path]: ``(detector, recognizer)`` paths on disk.

    Raises:
        OSError: When the download fails, the archive lacks a model, or a
            model's SHA-256 differs from the one the pack pins.
    """
    resolved = resolve_pack(pack)
    root = Path(cache_dir) if cache_dir is not None else default_cache_dir()
    directory = root / resolved.name
    detector = directory / resolved.detector
    recognizer = directory / resolved.recognizer
    expected = {
        resolved.detector: resolved.detector_sha256,
        resolved.recognizer: resolved.recognizer_sha256,
    }
    if not (detector.is_file() and recognizer.is_file()):
        directory.mkdir(parents=True, exist_ok=True)
        archive = root / f"{resolved.name}.zip"
        _download(resolved.url, archive)
        try:
            with zipfile.ZipFile(archive) as bundle:
                for member in (resolved.detector, resolved.recognizer):
                    _extract_verified(
                        bundle, member, directory, resolved.name, expected[member]
                    )
        finally:
            archive.unlink(missing_ok=True)
    for path in (detector, recognizer):
        if not path.is_file():
            raise OSError(f"{resolved.name}: {path} missing after download")
        _verify_digest(
            _file_sha256(path),
            expected[path.name],
            f"{resolved.name}: {path}",
        )
    return detector, recognizer


def _extract_verified(
    bundle: zipfile.ZipFile,
    member: str,
    directory: Path,
    pack_name: str,
    sha256: str | None,
) -> None:
    """Write one model out of the archive only if its digest matches.

    The archives nest inconsistently across packs, so the member is
    matched on its file name rather than on a fixed prefix. The bytes go
    to a sibling ``.partial`` file that is renamed only after the digest
    check passes, so a rejected model never lands in the cache.

    Args:
        bundle (zipfile.ZipFile): The downloaded archive.
        member (str): Model file name to extract.
        directory (Path): Pack cache directory.
        pack_name (str): Pack name, for the error message.
        sha256 (str | None): Expected digest, or ``None`` to skip.

    Raises:
        OSError: When the member is missing or its digest differs.
    """
    names = [n for n in bundle.namelist() if n.endswith(member)]
    if not names:
        raise OSError(f"{pack_name}: {member} missing from the archive")
    with bundle.open(names[0]) as source:
        payload = source.read()
    _verify_digest(
        hashlib.sha256(payload).hexdigest(),
        sha256,
        f"{pack_name}: {member} from {names[0]}",
    )
    target = directory / member
    partial = target.with_suffix(target.suffix + ".partial")
    partial.write_bytes(payload)
    partial.replace(target)


def _file_sha256(path: Path) -> str:
    """Hash a file in 1 MiB chunks, so a 174 MB model is not held at once.

    Args:
        path (Path): File to hash.

    Returns:
        str: Hex SHA-256 of the file.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_digest(actual: str, expected: str | None, label: str) -> None:
    """Refuse a model whose SHA-256 is not the pinned one.

    Args:
        actual (str): Digest of the bytes on hand.
        expected (str | None): Pinned digest, or ``None`` to skip.
        label (str): What is being checked, for the error message.

    Raises:
        OSError: When ``expected`` is set and differs from ``actual``.
    """
    if expected is not None and actual != expected.lower():
        raise OSError(
            f"{label}: SHA-256 {actual} does not match the pinned {expected};"
            " refusing to load a model that is not the one the pack names"
        )


def _download(url: str, destination: Path) -> None:
    """Fetch ``url`` into ``destination`` atomically.

    Downloads to a sibling temporary file and renames, so an interrupted
    fetch never leaves a half-written archive that unzips to a truncated
    model.

    Args:
        url (str): Source URL.
        destination (Path): Final path.

    Raises:
        OSError: When the download fails.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".partial")
    _LOGGER.info("downloading face model pack from %s", url)
    with urllib.request.urlopen(url) as response, partial.open("wb") as handle:
        while chunk := response.read(1 << 20):
            handle.write(chunk)
    partial.replace(destination)


__all__: list[str] = [
    "LARGE_PACK",
    "LIGHT_PACK",
    "PACKS",
    "FaceModelPack",
    "default_cache_dir",
    "ensure_models",
    "resolve_pack",
]

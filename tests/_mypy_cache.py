"""mypy caches for the tests that type-check a consumer's code.

About thirty tests run mypy over a snippet that imports the SDK. Cold, each run
analyses the SDK and its dependencies again: 28.7 s for a two-line module,
against 0.5 s with the cache warm (``mypy --strict``, 2026-12-26). The caches
used to be per checkout, so the first suite of every new worktree paid it in
full, all of them at once.

:func:`mypy_cache` gives each test its own directory inside the checkout,
copied the first time from a seed shared by every checkout of the machine. The
seed is a run over the package itself, made once per set of installed versions.

Starting from an old cache cannot change a result: mypy compares every module
with what the cache recorded and analyses again what differs. A cache made in
one worktree serves another (1.1 s), and one made with other options only costs
the cold run (measured: 28.5 s when the configuration file changed).
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import distributions
from pathlib import Path
from typing import Final

ROOT: Final[Path] = Path(__file__).resolve().parent.parent
CACHES: Final[Path] = ROOT / ".mypy_cache" / "tests"
"""Inside the checkout: removing a worktree removes its caches."""

SEEDS: Final[Path] = (
    Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    / "tempest-fastapi-sdk"
    / "mypy-seeds"
)
KEPT_SEEDS: Final[int] = 6
"""How many seeds stay on disk, about 100 MB each."""

STRICT: Final[tuple[str, ...]] = ("--strict",)
"""Options of a test that runs mypy from the repository root."""

SILENT: Final[tuple[str, ...]] = ("--strict", "--follow-imports=silent")
"""Options of a test that ignores errors in the modules it imports."""

BARE: Final[tuple[str, ...]] = ("--strict", "--config-file", "")
"""Options of a test that runs mypy where there is no configuration file."""


def _environment(options: tuple[str, ...]) -> str:
    """Name the installed versions and the options a seed was made with.

    Args:
        options (tuple[str, ...]): mypy options.

    Returns:
        str: A short digest.
    """
    installed = sorted(
        f"{item.name}=={item.version}"
        for item in distributions()
        if item.name != "tempest-fastapi-sdk"
    )
    relative = [option.replace(str(ROOT), "") for option in options]
    text = "\n".join([sys.version, *relative, *installed])
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _make_seed(seed: Path, options: tuple[str, ...]) -> None:
    """Run mypy over the package and publish its cache as ``seed``.

    Written elsewhere and renamed, so an interrupted run leaves no half seed.
    The exit code is ignored: what matters is the cache, and the tests report
    the type errors.

    Args:
        seed (Path): Directory to create.
        options (tuple[str, ...]): mypy options.
    """
    building = Path(tempfile.mkdtemp(prefix="building-", dir=SEEDS))
    subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            *options,
            "--cache-dir",
            str(building),
            str(ROOT / "tempest_fastapi_sdk"),
        ],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    building.rename(seed)
    made = sorted(
        (path for path in SEEDS.iterdir() if path.is_dir()),
        key=lambda path: path.stat().st_mtime,
    )
    for old in made[:-KEPT_SEEDS]:
        shutil.rmtree(old, ignore_errors=True)


def mypy_cache(tag: str, options: tuple[str, ...] = STRICT) -> Path:
    """Return a warm cache directory for one test.

    Args:
        tag (str): Names the directory. Two tests that may run at the same
            time need different ones: mypy does not share a cache between
            processes that write.
        options (tuple[str, ...]): The options the test passes that change
            what mypy records (:data:`STRICT`, :data:`SILENT`, :data:`BARE` or its
            own).

    Returns:
        Path: The directory for ``--cache-dir``.
    """
    cache = CACHES / tag
    if cache.exists():
        return cache
    SEEDS.mkdir(parents=True, exist_ok=True)
    CACHES.mkdir(parents=True, exist_ok=True)
    name = _environment(options)
    seed = SEEDS / name
    with (SEEDS / f"{name}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not seed.exists():
            _make_seed(seed, options)
        os.utime(seed)
        copying = Path(tempfile.mkdtemp(prefix=f"{tag}-", dir=CACHES))
        shutil.copytree(seed, copying, dirs_exist_ok=True)
    try:
        copying.rename(cache)
    except OSError:
        shutil.rmtree(copying, ignore_errors=True)
    return cache


__all__: list[str] = ["BARE", "SILENT", "STRICT", "mypy_cache"]

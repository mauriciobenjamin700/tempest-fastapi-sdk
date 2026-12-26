"""Guard: every mypy run in the suite names its cache with ``mypy_cache``.

A run with no ``--cache-dir`` writes ``.mypy_cache``, which ``make type`` uses
at the same time under ``make check``; one under ``tmp_path`` starts cold and
analyses the SDK again (28.7 s against 0.5 s, see :mod:`tests._mypy_cache`).

Blind spot: a mypy run built from pieces no string of the file names, like the
tools ``test_scaffold_quality`` runs in the project it generates.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests._mypy_cache import mypy_cache

TESTS: Path = Path(__file__).resolve().parent

RUNS_MYPY: re.Pattern[str] = re.compile(
    r"mypy_api\.run\(|\"-m\",\s*\"mypy\"|\bapi\.run\("
)

ALLOWED: dict[str, str] = {
    "test_mypy_enum_plugin.py": (
        "checks the plugin itself, whose cached results must not be reused"
    ),
}
"""File name to the reason it does not use the helper."""


def without_the_helper(source: str) -> bool:
    """Tell whether a test runs mypy and does not use the helper.

    Args:
        source (str): The file's content.

    Returns:
        bool: ``True`` for a violation.
    """
    return bool(RUNS_MYPY.search(source)) and "mypy_cache(" not in source


def test_every_mypy_run_uses_the_helper() -> None:
    found = {
        path.name
        for path in TESTS.rglob("test_*.py")
        if path != Path(__file__) and without_the_helper(path.read_text("utf-8"))
    }

    assert found == set(ALLOWED)


@pytest.mark.parametrize(
    "source",
    [
        'mypy_api.run(["--cache-dir", str(tmp_path / "cache")])',
        'subprocess.run([sys.executable, "-m", "mypy", str(probe)])',
    ],
)
def test_fires_on_the_forms_that_shipped(source: str) -> None:
    assert without_the_helper(source)


def test_the_cache_is_copied_once_and_then_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeds = tmp_path / "seeds"
    monkeypatch.setattr("tests._mypy_cache.SEEDS", seeds)
    monkeypatch.setattr("tests._mypy_cache.CACHES", tmp_path / "caches")

    def seed(path: Path, options: tuple[str, ...]) -> None:
        """Stand in for the mypy run."""
        path.mkdir()
        (path / "made").write_text(" ".join(options), encoding="utf-8")

    monkeypatch.setattr("tests._mypy_cache._make_seed", seed)

    first = mypy_cache("one")
    (first / "made").write_text("mine", encoding="utf-8")

    assert (mypy_cache("one") / "made").read_text("utf-8") == "mine"
    assert (mypy_cache("two") / "made").read_text("utf-8") == "--strict"

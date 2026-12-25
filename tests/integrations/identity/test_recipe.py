"""The recipe's application and its suite run as the page prints them."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

RECIPES: Path = Path(__file__).parents[3] / "docs" / "recipes"
"""Where the pages live."""


def _blocks(page: str) -> list[str]:
    """Return the Python blocks of a recipe.

    Args:
        page (str): File name under ``docs/recipes``.

    Returns:
        list[str]: The blocks: the application, its tests, and three scripts.
    """
    text = (RECIPES / page).read_text(encoding="utf-8")
    return re.findall(r"```python\n(.*?)```", text, re.DOTALL)


@pytest.mark.parametrize("page", ["keycloak.md", "keycloak.en.md"])
def test_the_application_passes_the_tests_on_the_page(
    page: str, tmp_path: Path
) -> None:
    application, suite, *_ = _blocks(page)
    (tmp_path / "main.py").write_text(application, encoding="utf-8")
    (tmp_path / "test_producers.py").write_text(suite, encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            *("-m", "pytest", "-q", "-p", "no:cacheprovider"),
            *("--rootdir", str(tmp_path), str(tmp_path)),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout
    assert "2 passed" in result.stdout


@pytest.mark.parametrize("page", ["keycloak.md", "keycloak.en.md"])
def test_the_scripts_print_what_their_comments_say(page: str) -> None:
    scripts = _blocks(page)[2:]
    assert len(scripts) == 3
    for script in scripts:
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True
        )
        assert result.returncode == 0, result.stderr
        promised = re.findall(r"print\(.*\)  # (.*)", script)
        assert result.stdout.splitlines() == promised

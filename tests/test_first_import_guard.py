"""Every subpackage can be the first thing a process imports from the SDK.

Up to 1.10.0, ``import tempest_fastapi_sdk.flags`` raised ``ImportError`` when
nothing of the SDK had been loaded yet: ``flags`` imported ``api``, whose
handlers imported ``flags`` back. The suite never saw it, because some other
test had already loaded ``api``. Hence one fresh process per subpackage.
"""

from __future__ import annotations

import pkgutil
import subprocess
import sys
from pathlib import Path

import pytest

import tempest_fastapi_sdk

SUBPACKAGES: list[str] = sorted(
    module.name
    for module in pkgutil.iter_modules(tempest_fastapi_sdk.__path__)
    if module.ispkg
)
"""The first-level subpackages, found by listing the package."""


def _import_alone(module: str, cwd: Path | None = None) -> str:
    """Import a module in a process that loaded nothing else.

    Args:
        module (str): The dotted name to import.
        cwd (Path | None): Where to run, for a module written by a test.

    Returns:
        str: What the import printed as an error, empty when it worked.
    """
    result = subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
    )
    return "" if result.returncode == 0 else result.stderr


def test_the_list_is_not_empty() -> None:
    """A listing that finds nothing would pass every case below."""
    assert {"api", "flags", "utils"} <= set(SUBPACKAGES)


@pytest.mark.parametrize("name", SUBPACKAGES)
def test_a_subpackage_imports_first(name: str) -> None:
    """No import cycle depends on another module having been loaded before."""
    assert _import_alone(f"tempest_fastapi_sdk.{name}") == ""


def test_the_check_catches_a_cycle(tmp_path: Path) -> None:
    """The shape that shipped: each side needs a name of the other.

    Python 3.13 no longer says "circular import" when the module sits in the
    working directory, so the check reads the part every version prints.
    """
    (tmp_path / "left.py").write_text("from right import b\na = 1\n")
    (tmp_path / "right.py").write_text("from left import a\nb = 1\n")

    assert "cannot import name 'a' from" in _import_alone("left", tmp_path)

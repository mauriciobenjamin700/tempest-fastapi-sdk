"""The path-parameter rules under the oldest fastmcp the extra accepts.

``[fastmcp]`` installs ``tempest-agents[mcp]``, which declares a floor and no
ceiling, so a consumer runs anything between the two. The lock resolves the
newest one, where fastmcp refuses slashes by itself and takes
``allow_path_slashes``; the floor does neither, and passing it the option is
a ``TypeError``. Each case reruns the two route modules in a subprocess with
one fastmcp overlaid by ``uv run --with``, the mold of
``tests/db/test_integrity_sqlalchemy_matrix.py``: ``python -m pytest`` (the
``pytest`` script's shebang would import the lock's fastmcp), the version
probed before the run, ``--no-sync`` so the extras survive.

Marked ``network``: the overlay resolves the pin from the index on a cold
cache.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from importlib.metadata import requires
from pathlib import Path

import pytest

ROOT: Path = Path(__file__).resolve().parents[2]
MODULES: tuple[str, ...] = (
    "tests/mcp/test_route_paths.py",
    "tests/mcp/test_server_boundary.py",
)
LAST_WITHOUT_THE_OPTION: str = "4.2.9"
"""The last release that neither refuses slashes nor knows the option."""


def _declared_floor() -> str:
    """Return the fastmcp floor ``tempest-agents[mcp]`` declares.

    Returns:
        str: The version after ``>=`` in the extra's requirement.

    Raises:
        AssertionError: When the extra declares no floor.
    """
    for requirement in requires("tempest-agents") or []:
        match = re.match(r"fastmcp>=([\w.]+)\s*;.*extra == ['\"]mcp['\"]", requirement)
        if match:
            return match.group(1)
    raise AssertionError("tempest-agents[mcp] declares no fastmcp floor")


def _uv_run(version: str, *command: str) -> subprocess.CompletedProcess[str]:
    """Run ``command`` with ``fastmcp==version`` overlaid on the project.

    Args:
        version (str): The fastmcp version to overlay.
        *command (str): The command, starting with ``python``.

    Returns:
        subprocess.CompletedProcess[str]: The finished process.
    """
    return subprocess.run(
        ["uv", "run", "--no-sync", "--with", f"fastmcp=={version}", *command],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=280,
    )


@pytest.mark.network
@pytest.mark.parametrize("version", [_declared_floor(), LAST_WITHOUT_THE_OPTION])
def test_the_route_modules_pass_under(version: str) -> None:
    """Every assertion about slashes holds under ``version``.

    Args:
        version (str): The fastmcp version under test.
    """
    if shutil.which("uv") is None:
        pytest.skip("uv not installed")

    probe = _uv_run(
        version, "python", "-c", "import fastmcp; print(fastmcp.__version__)"
    )
    assert probe.returncode == 0, probe.stderr
    assert probe.stdout.strip() == version

    run = _uv_run(
        version,
        "python",
        "-m",
        "pytest",
        *MODULES,
        "-p",
        "no:cacheprovider",
        "-q",
    )
    assert run.returncode == 0, f"fastmcp=={version}\n{run.stdout}\n{run.stderr}"
    assert " passed" in run.stdout

"""The ``scaffolded`` fixture survives being set up twice in one process (#1101).

``make check`` runs the suite with ``--dist worksteal``: a worker that already
ran ``test_scaffold_runtime`` can steal more of its tests after another module
ran, which tears the module-scoped ``scaffolded`` fixture down and sets it up
again in the same interpreter. Before the fix the second setup imported the
generated ``src`` package onto a ``BaseModel.metadata`` that still held the
first copy's ``users`` table, so three tests failed with ``Table 'users' is
already defined`` and ``cannot import name ... from partially initialized
module``. The order here forces that sequence deterministically, in a child
interpreter so the parent worker's metadata and ``sys.modules`` stay clean.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
"""Repository root the child pytest runs from."""

RUNTIME_MODULE: str = "tests/cli/test_scaffold_runtime.py"
"""Module whose module-scoped fixture is set up twice."""

REENTRY_ORDER: tuple[str, ...] = (
    f"{RUNTIME_MODULE}::test_claude_md_recipe_produces_a_working_domain",
    "tests/cli/test_routes.py",
    f"{RUNTIME_MODULE}::test_table_names_come_from_one_symbol",
    f"{RUNTIME_MODULE}::test_claude_md_pagination_block_matches_the_sdk_envelope",
    f"{RUNTIME_MODULE}::test_generated_app_mounts_logs_only_with_a_secret",
)
"""Node ids that tear ``scaffolded`` down and set it up again in one process.

The three tests after ``test_routes.py`` are the ones #1101 reported failing.
"""


def test_scaffolded_fixture_can_be_set_up_twice_in_one_process() -> None:
    """Re-entering the scaffold module in the same interpreter passes.

    Runs the order in a child ``python -m pytest`` with xdist and coverage off,
    so pytest keeps the given order and one interpreter runs it all.
    """
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:xdist",
            "-p",
            "no:cacheprovider",
            "--no-cov",
            *REENTRY_ORDER,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=280,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "already defined" not in output, output
    assert "partially initialized" not in output, output

"""Helpers shared by the ``SVC*``, ``REPO*``, ``ENUM*`` and ``RTR*`` test modules."""

from __future__ import annotations

import re
import textwrap
from pathlib import Path

from typer.testing import CliRunner

from tempest_fastapi_sdk.cli.layer_lint import LayerFinding, lint_layers

runner = CliRunner()


_BLOCK = re.compile(r"```python\n(# ((?:src|tests)/[\w/]+\.py)\n.*?)```", re.DOTALL)


RULES_UNDER_TEST: frozenset[str] = frozenset(
    {"SVC001", "SVC002", "SVC003", "REPO001", "ENUM001", "RTR001", "RTR002"}
)
"""The rules ``test_layer_lint`` and ``test_layer_lint_router_rules`` pin.

The #616 families have their own test files.
Their fixtures keep the flat ``services/news.py`` shape the issue that
introduced each rule describes, which ``LAY002`` would also report.
"""


def _lint(target: Path) -> list[LayerFinding]:
    """Run only :data:`RULES_UNDER_TEST` over ``target``.

    Args:
        target (Path): The project root.

    Returns:
        list[LayerFinding]: The findings of the rules those modules pin.
    """
    return lint_layers(target, rules=RULES_UNDER_TEST)


def _write(root: Path, relative: str, source: str) -> Path:
    """Write a dedented source file under ``root``.

    Args:
        root (Path): The project root.
        relative (str): Path of the file below ``root``.
        source (str): The file content (dedented before writing).

    Returns:
        Path: The written file.
    """
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source).lstrip(), encoding="utf-8")
    return path


def _codes(findings: list[LayerFinding]) -> list[tuple[str, int, str]]:
    """Reduce findings to ``(file name, line, code)`` triples.

    Args:
        findings (list[LayerFinding]): The checker output.

    Returns:
        list[tuple[str, int, str]]: One triple per finding, in order.
    """
    return [(finding.path.name, finding.line, finding.code) for finding in findings]

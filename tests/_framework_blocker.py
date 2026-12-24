"""Import modules in a fresh interpreter that refuses the web and ORM frameworks.

Shared by the guards that keep a tree of ``tempest_fastapi_sdk`` importable
without FastAPI: ``tests/test_ai_core_framework_free_guard.py`` (the AI core)
and ``tests/test_integrations_framework_free_guard.py`` (the integration
clients). One subprocess imports every module it is given, so a guard pays
for one interpreter, not for one per module: a refused import raises again
each time it is tried, so one module's failure does not hide another's.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT: Path = Path(__file__).resolve().parent.parent
"""Repository root."""

BLOCKED: tuple[str, ...] = ("fastapi", "starlette", "sqlalchemy", "alembic")
"""Top-level packages the guarded modules must import without."""

PROBE: str = textwrap.dedent(
    """
    import importlib, json, sys

    class _Blocker:
        def find_spec(self, name, path=None, target=None):
            if name.split(".")[0] in BLOCKED:
                raise ImportError(f"blocked: {name}")
            return None

    BLOCKED = set(json.loads(sys.argv[1]))
    sys.meta_path.insert(0, _Blocker())
    errors = {}
    for module in json.loads(sys.argv[2]):
        try:
            importlib.import_module(module)
        except Exception as exc:
            errors[module] = f"{type(exc).__name__}: {exc}"
    print(json.dumps(errors))
    """
)
"""Imports each module with :data:`BLOCKED` refused; prints module → error."""


def blocked_imports(
    modules: list[str], extra_path: Path | None = None
) -> dict[str, str]:
    """Import ``modules`` in a fresh interpreter that refuses :data:`BLOCKED`.

    Args:
        modules (list[str]): Dotted module names, imported in order.
        extra_path (Path | None): A directory prepended to ``sys.path``, for
            the fixture packages of a guard's own tests.

    Returns:
        dict[str, str]: Module → the error its import raised, for the
        modules that failed; empty when all imported.
    """
    code = PROBE
    if extra_path is not None:
        code = f"import sys\nsys.path.insert(0, {str(extra_path)!r})\n" + code
    completed = subprocess.run(
        [sys.executable, "-c", code, json.dumps(BLOCKED), json.dumps(modules)],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )
    errors: dict[str, str] = json.loads(completed.stdout)
    return errors


def loaded_frameworks(modules: list[str]) -> list[str]:
    """Import ``modules`` with the frameworks available and list the loaded ones.

    :func:`blocked_imports` misses a module-level ``try: import fastapi /
    except ImportError``, which swallows the refusal. Here nothing is
    refused, so that module leaves the framework in ``sys.modules``.

    Args:
        modules (list[str]): Dotted module names, imported in order.

    Returns:
        list[str]: The entries of :data:`BLOCKED` present afterwards.
    """
    code = (
        "import importlib, json, sys\n"
        "for module in json.loads(sys.argv[2]):\n"
        "    importlib.import_module(module)\n"
        "blocked = json.loads(sys.argv[1])\n"
        "print(json.dumps([name for name in blocked if name in sys.modules]))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code, json.dumps(BLOCKED), json.dumps(modules)],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )
    loaded: list[str] = json.loads(completed.stdout)
    return loaded


def tree_modules(tree: str) -> set[str]:
    """List every module under one subpackage of ``tempest_fastapi_sdk``.

    Args:
        tree (str): The subpackage name, such as ``"genai"``.

    Returns:
        set[str]: Dotted names, packages included.
    """
    found: set[str] = set()
    for path in (ROOT / "tempest_fastapi_sdk" / tree).rglob("*.py"):
        parts = list(path.relative_to(ROOT).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        found.add(".".join(parts))
    return found

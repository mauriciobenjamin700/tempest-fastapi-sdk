"""Guard: no SDK module builds on ``starlette.middleware.base``.

``BaseHTTPMiddleware`` runs the downstream app in a child task, pipes the
body through a memory stream and rebuilds the response on every request.
Measured in the benchmark that opened #948: a ``dispatch`` that only
returns ``await call_next(request)`` cost ~70 µs per request on top of
FastAPI, and ``RequestIDMiddleware`` alone brought one worker's ceiling to
~25% of plain FastAPI. Every SDK middleware was rewritten as pure ASGI;
this guard keeps a new one from being written on the old base.

Read from source with ``ast``: an ``import`` or ``from ... import`` of
``starlette.middleware.base`` (or of ``BaseHTTPMiddleware`` from
``starlette.middleware``) anywhere in the package fails. Prose that only
names the class in a docstring is not an import and is not flagged.

Blind spot: a dynamic import (``importlib.import_module``) or a
third-party middleware the SDK re-exports is not seen.
"""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE: Path = Path(__file__).resolve().parents[1] / "tempest_fastapi_sdk"
"""The package the guard scans."""

FORBIDDEN_MODULE: str = "starlette.middleware.base"
"""Module whose import the guard refuses."""


def _offenders(source: str) -> list[int]:
    """Return the line numbers that import ``BaseHTTPMiddleware``.

    Args:
        source (str): Python source.

    Returns:
        list[int]: One line number per offending import.
    """
    lines: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            if any(alias.name == FORBIDDEN_MODULE for alias in node.names):
                lines.append(node.lineno)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == FORBIDDEN_MODULE or (
                module == "starlette.middleware"
                and any(
                    alias.name in {"base", "BaseHTTPMiddleware"} for alias in node.names
                )
            ):
                lines.append(node.lineno)
    return lines


def test_no_module_imports_base_http_middleware() -> None:
    """Every SDK middleware stays pure ASGI."""
    found: list[str] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        for line in _offenders(path.read_text(encoding="utf-8")):
            found.append(f"{path.relative_to(PACKAGE.parent)}:{line}")
    assert not found, "BaseHTTPMiddleware imported (write pure ASGI): " + ", ".join(
        found
    )


def test_guard_fires_on_the_shape_that_shipped() -> None:
    """The import ``request_id.py`` carried until #948 is flagged."""
    shipped = (
        "from starlette.middleware.base import BaseHTTPMiddleware\n"
        "class RequestIDMiddleware(BaseHTTPMiddleware):\n"
        "    pass\n"
    )
    assert _offenders(shipped) == [1]
    assert _offenders("import starlette.middleware.base\n") == [1]
    assert _offenders("from starlette.middleware import BaseHTTPMiddleware\n") == [1]


def test_guard_ignores_prose() -> None:
    """A docstring naming the class is not an import."""
    assert _offenders('"""Not a ``BaseHTTPMiddleware`` any more."""\n') == []

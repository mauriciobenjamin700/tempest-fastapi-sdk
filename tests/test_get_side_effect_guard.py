"""A ``GET`` route of the SDK that changes something refuses ``HEAD``.

Since FastAPI 0.170.0 a ``HEAD`` runs the ``GET`` endpoint, so the filter that
checks the link of an e-mail would spend its token. The route passes
``dependencies=NO_HEAD``.

Blind spot: only the calls in :data:`CHANGING_CALLS`, made in the body of the
endpoint, are seen. A change inside a helper is not.
"""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE: Path = Path(__file__).resolve().parents[1] / "tempest_fastapi_sdk"

CHANGING_CALLS: tuple[str, ...] = ("commit", "exchange_code", "exchange_google_drive")
"""Starts of the names of calls that write, or that spend a code."""


def _name(call: ast.Call) -> str:
    """Return the last segment of what a call calls.

    Args:
        call (ast.Call): The call.

    Returns:
        str: The name, or ``""``.
    """
    func = call.func
    return getattr(func, "attr", getattr(func, "id", ""))


def violations(source: str) -> list[str]:
    """Return the ``GET`` endpoints that change something and accept ``HEAD``.

    Args:
        source (str): Python source.

    Returns:
        list[str]: Names of the endpoints.
    """
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef):
            continue
        routes = [
            call
            for decorator in node.decorator_list
            for call in ast.walk(decorator)
            if isinstance(call, ast.Call) and _name(call) == "get"
        ]
        guarded = any(
            keyword.arg == "dependencies" and ast.unparse(keyword.value) == "NO_HEAD"
            for route in routes
            for keyword in route.keywords
        )
        changes = any(
            isinstance(call, ast.Call) and _name(call).startswith(CHANGING_CALLS)
            for statement in node.body
            for call in ast.walk(statement)
        )
        if routes and changes and not guarded:
            found.append(node.name)
    return found


def test_every_changing_get_refuses_head() -> None:
    found = {
        str(path.relative_to(PACKAGE)): names
        for path in PACKAGE.rglob("*.py")
        if (names := violations(path.read_text(encoding="utf-8")))
    }
    assert found == {}


def test_it_fires_on_the_form_that_shipped() -> None:
    source = (
        '@mount(router.get("/activate/{token}"%s))\n'
        "async def activate(session):\n"
        "    await session.commit()\n"
    )
    assert violations(source % "") == ["activate"]
    assert violations(source % ", dependencies=NO_HEAD") == []

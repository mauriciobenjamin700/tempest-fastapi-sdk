"""Guard: a test that overlaps sessions does not run on in-memory SQLite.

An in-memory SQLite engine hands every session one shared connection, so two
sessions whose transactions overlap are not isolated: the second writer fails
with ``cannot start a transaction within a transaction`` under
``create_test_engine``, and a plain ``create_async_engine`` over ``:memory:``
silently drops the write (``tests/testing/test_database_sessions.py``). The
chat stream harness of #810 shipped that way and failed intermittently.

The check is a heuristic over each test module's AST. A module that builds an
in-memory database (a string literal holding both ``sqlite`` and
``:memory:``, so a docstring that names ``:memory:`` does not count) and has a
function that starts concurrent work (``asyncio.gather``, ``create_task``,
``ensure_future``, ``TaskGroup``) fails unless that function takes or names
``tmp_path`` — the marker of a file database — or is listed in
:data:`ALLOWED` with a reason.

Blind spots, written down so nobody assumes the check exists: the in-memory
URL built in another module (a shared conftest fixture, a helper package) is
not seen, and neither is concurrency started by code the test calls rather
than by the test body itself. An allowed function that later starts writing
from two sessions at once is not re-checked; the reason in :data:`ALLOWED`
says what made it safe.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

TESTS_ROOT: Path = Path(__file__).resolve().parent
REPO_ROOT: Path = TESTS_ROOT.parent
CONCURRENCY_NAMES: frozenset[str] = frozenset(
    {"gather", "create_task", "ensure_future", "TaskGroup"}
)
FILE_DATABASE_MARKER: str = "tmp_path"
MEMORY_MARKER: str = ":memory:"
SQLITE_MARKER: str = "sqlite"

ALLOWED: dict[str, str] = {
    "tests/core/test_lifespan_recipe.py::_peak_with": (
        "The burst measures a max_concurrency slot with no database; the "
        "in-memory database belongs to a sequential test of the module."
    ),
    (
        "tests/core/test_lifespan_recipe.py::"
        "test_include_router_slot_bounds_every_route"
    ): (
        "The burst measures a router-wide max_concurrency slot with no "
        "database; the in-memory database belongs to a sequential test."
    ),
    (
        "tests/auth/test_login_throttle.py::"
        "test_concurrent_logins_cannot_overrun_the_ip_budget"
    ): (
        "The burst calls throttled_login over a fake service with no session; "
        "the in-memory database belongs to other tests of the module."
    ),
    "tests/auth/test_password_offload.py::_LoopProbe.run": (
        "The task is a loop heartbeat beside one session; no second session opens."
    ),
    "tests/auth/test_password_offload.py::_seed_without_gate": (
        "The task is a loop heartbeat beside one session; no second session opens."
    ),
    (
        "tests/core/test_timing.py::"
        "TestLayerTimingsContext.test_concurrent_tasks_do_not_bleed_timings"
    ): ("The gathered workers only touch context variables, not the database."),
    (
        "tests/sse/test_router.py::"
        "TestOpenStreamOutlivesTheTicket.test_stream_keeps_flowing_after_expiry"
    ): (
        "The stream task authenticates by ticket and holds no session while "
        "the test body only waits on events."
    ),
    "tests/sse/test_router.py::TestStreamHoldsNoSession._sessions_while_streaming": (
        "The stream task releases its session before streaming; the test body "
        "only counts open sessions, it does not open one."
    ),
}


def _relative(path: Path) -> str:
    """Return ``path`` relative to the repository root, POSIX style.

    Args:
        path (Path): A file under the repository.

    Returns:
        str: The relative path.
    """
    return path.relative_to(REPO_ROOT).as_posix()


def _has_memory_literal(tree: ast.AST) -> bool:
    """Tell whether a module mentions an in-memory SQLite database.

    Args:
        tree (ast.AST): The parsed module.

    Returns:
        bool: Whether a string literal holds an in-memory SQLite URL.
    """
    return any(
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and MEMORY_MARKER in node.value
        and SQLITE_MARKER in node.value
        for node in ast.walk(tree)
    )


def _starts_concurrency(function: ast.AST) -> bool:
    """Tell whether a function body starts concurrent work.

    Args:
        function (ast.AST): A function definition, nested ones included.

    Returns:
        bool: Whether it calls one of :data:`CONCURRENCY_NAMES`.
    """
    for node in ast.walk(function):
        if not isinstance(node, ast.Call):
            continue
        callee = node.func
        if isinstance(callee, ast.Attribute) and callee.attr in CONCURRENCY_NAMES:
            return True
        if isinstance(callee, ast.Name) and callee.id in CONCURRENCY_NAMES:
            return True
    return False


def _uses_file_database(function: ast.AST) -> bool:
    """Tell whether a function takes or names ``tmp_path``.

    Args:
        function (ast.AST): A function definition.

    Returns:
        bool: Whether ``tmp_path`` appears as a name or parameter.
    """
    for node in ast.walk(function):
        if isinstance(node, ast.arg) and node.arg == FILE_DATABASE_MARKER:
            return True
        if isinstance(node, ast.Name) and node.id == FILE_DATABASE_MARKER:
            return True
    return False


def _outer_functions(tree: ast.Module) -> list[tuple[str, ast.AST]]:
    """List module-level functions and class methods with their qualnames.

    Nested functions count as part of the function that defines them.

    Args:
        tree (ast.Module): The parsed module.

    Returns:
        list[tuple[str, ast.AST]]: ``(qualname, node)`` pairs.
    """
    found: list[tuple[str, ast.AST]] = []
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    for node in tree.body:
        if isinstance(node, functions):
            found.append((node.name, node))
        elif isinstance(node, ast.ClassDef):
            found.extend(
                (f"{node.name}.{item.name}", item)
                for item in node.body
                if isinstance(item, functions)
            )
    return found


def find_overlaps(source: str, relative: str) -> list[str]:
    """Return the flagged functions of one test module.

    Args:
        source (str): The module source.
        relative (str): Its path relative to the repository root.

    Returns:
        list[str]: ``path::qualname`` keys of the functions that start
        concurrent work in a module with an in-memory database and do not
        use ``tmp_path``.
    """
    tree = ast.parse(source)
    if not _has_memory_literal(tree):
        return []
    return [
        f"{relative}::{qualname}"
        for qualname, function in _outer_functions(tree)
        if _starts_concurrency(function) and not _uses_file_database(function)
    ]


def _scan_suite() -> list[str]:
    """Run :func:`find_overlaps` over every Python file under ``tests/``.

    Returns:
        list[str]: Every flagged key, sorted.
    """
    flagged: list[str] = []
    for path in sorted(TESTS_ROOT.rglob("*.py")):
        if path.resolve() == Path(__file__).resolve():
            continue
        flagged.extend(find_overlaps(path.read_text(encoding="utf-8"), _relative(path)))
    return sorted(flagged)


class TestSuite:
    def test_no_unlisted_overlap_on_memory(self) -> None:
        unlisted = [key for key in _scan_suite() if key not in ALLOWED]
        assert not unlisted, (
            "These functions start concurrent work in a module that builds an "
            "in-memory SQLite database. Overlapping sessions there share one "
            "connection: pass a file URL under tmp_path, or list the function "
            f"in ALLOWED with the reason it is safe: {unlisted}"
        )

    def test_no_stale_allowance(self) -> None:
        flagged = set(_scan_suite())
        stale = sorted(key for key in ALLOWED if key not in flagged)
        assert not stale, f"Remove these entries from ALLOWED: {stale}"


SHIPPED_810: str = """
import asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

async def test_stream_persists_both_messages() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine)
    async def send(text: str) -> None:
        async with factory() as session:
            await session.commit()
    await asyncio.gather(send("a"), send("b"))
"""


class TestTheCheckFires:
    def test_on_the_form_that_shipped_in_810(self) -> None:
        assert find_overlaps(SHIPPED_810, "tests/x.py") == [
            "tests/x.py::test_stream_persists_both_messages"
        ]

    def test_on_a_method_with_a_bare_task_group(self) -> None:
        source = (
            "from asyncio import TaskGroup\n"
            "URL = 'sqlite+aiosqlite:///:memory:'\n"
            "class TestX:\n"
            "    async def test_y(self) -> None:\n"
            "        async with TaskGroup() as group:\n"
            "            group.create_task(work())\n"
        )
        assert find_overlaps(source, "tests/x.py") == ["tests/x.py::TestX.test_y"]

    @pytest.mark.parametrize(
        "source",
        [
            SHIPPED_810.replace(
                "-> None:\n    engine = create_async_engine("
                '"sqlite+aiosqlite:///:memory:")',
                "-> None:\n    engine = create_async_engine("
                'f"sqlite+aiosqlite:///{tmp_path}/x.db")',
            ).replace("()", "(tmp_path)", 1),
            SHIPPED_810.replace(":memory:", "/tmp/x.db"),
            SHIPPED_810.replace(
                'await asyncio.gather(send("a"), send("b"))', 'await send("a")'
            ),
        ],
        ids=["file-database", "no-memory-literal", "no-concurrency"],
    )
    def test_not_on_the_safe_forms(self, source: str) -> None:
        assert find_overlaps(source, "tests/x.py") == []

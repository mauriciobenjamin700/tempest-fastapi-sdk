"""AST scanner for destructive operations inside Alembic revisions.

Replaces naive substring matching so batch aliases, whitespace before ``(``,
imported ``drop_*`` helpers, and raw DDL strings passed to ``execute()`` are
all detected with their line numbers, while comments, docstrings,
``downgrade()``, and ``drop_index()`` are ignored.
"""

from __future__ import annotations

import ast
import re

DESTRUCTIVE_CALL_NAMES: frozenset[str] = frozenset(
    {"drop_table", "drop_column", "drop_constraint"}
)
"""Alembic operation names considered destructive."""

_RAW_SQL_DDL_PATTERN: re.Pattern[str] = re.compile(
    r"\b(DROP\s+TABLE|DROP\s+COLUMN|DROP\s+CONSTRAINT|TRUNCATE)\b",
    re.IGNORECASE,
)
"""Case-insensitive matcher for destructive DDL inside SQL string literals."""


def _import_aliases(tree: ast.Module) -> dict[str, str]:
    """Map imported local names to destructive operation names.

    Handles ``from alembic.op import drop_table as dt`` so aliased imports
    are still caught.

    Args:
        tree (ast.Module): Parsed revision module AST.

    Returns:
        dict[str, str]: Local alias mapped to canonical operation name.
    """
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for entry in node.names:
                if entry.name in DESTRUCTIVE_CALL_NAMES:
                    local = entry.asname or entry.name
                    aliases[local] = entry.name
    return aliases


def _dotted_name(expr: ast.expr) -> str | None:
    """Format a simple dotted name expression for display.

    Args:
        expr (ast.expr): Call target expression.

    Returns:
        str | None: Dotted name such as ``op.drop_table``, or ``None`` for
        complex expressions.
    """
    parts: list[str] = []
    current: ast.expr = expr
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
        return ".".join(reversed(parts))
    return None


def _sql_literal(node: ast.expr) -> str | None:
    """Extract a SQL string literal from an ``execute()`` argument.

    Accepts a plain string literal (``"DROP TABLE ..."``) or a ``text()``
    wrapper call (``sa.text("...")``, ``text("...")``).

    Args:
        node (ast.expr): First positional argument to ``execute()``.

    Returns:
        str | None: SQL text when statically known, otherwise ``None``.
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Call) and node.args:
        func = node.func
        is_text_call = (isinstance(func, ast.Name) and func.id == "text") or (
            isinstance(func, ast.Attribute) and func.attr == "text"
        )
        if is_text_call:
            inner = node.args[0]
            if isinstance(inner, ast.Constant) and isinstance(inner.value, str):
                return inner.value
    return None


def _upgrade_nodes(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    """Return top-level ``upgrade`` function definitions in a revision.

    Args:
        tree (ast.Module): Parsed revision module AST.

    Returns:
        list[ast.FunctionDef | ast.AsyncFunctionDef]: Matching function nodes.
    """
    return [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "upgrade"
    ]


def _call_label(call: ast.Call, aliases: dict[str, str]) -> str | None:
    """Classify a single call node as destructive, returning its label.

    Args:
        call (ast.Call): Call expression inside ``upgrade()``.
        aliases (dict[str, str]): Local aliases of imported ``drop_*`` names.

    Returns:
        str | None: Operation label including line number, or ``None`` if safe.
    """
    func = call.func
    lineno = call.lineno

    if isinstance(func, ast.Attribute):
        if func.attr in DESTRUCTIVE_CALL_NAMES:
            display = _dotted_name(func) or func.attr
            return f"{display} (line {lineno})"
        if func.attr == "execute" and call.args:
            sql = _sql_literal(call.args[0])
            if sql is not None:
                match = _RAW_SQL_DDL_PATTERN.search(sql)
                if match is not None:
                    keyword = " ".join(match.group(1).upper().split())
                    display = _dotted_name(func) or "execute"
                    return f"{display}: {keyword} (line {lineno})"
        return None

    if isinstance(func, ast.Name):
        if func.id in DESTRUCTIVE_CALL_NAMES or func.id in aliases:
            return f"{func.id} (line {lineno})"
        if func.id == "execute" and call.args:
            sql = _sql_literal(call.args[0])
            if sql is not None:
                match = _RAW_SQL_DDL_PATTERN.search(sql)
                if match is not None:
                    keyword = " ".join(match.group(1).upper().split())
                    return f"execute: {keyword} (line {lineno})"

    return None


def scan_destructive_ops(source: str) -> list[str]:
    """Scan a revision module's ``upgrade()`` for destructive operations.

    Flags calls whose attribute or name is ``drop_table``, ``drop_column``, or
    ``drop_constraint`` (regardless of receiver alias or spacing before ``(``),
    aliased imports of those helpers, and raw SQL DDL (``DROP TABLE``,
    ``DROP COLUMN``, ``DROP CONSTRAINT``, ``TRUNCATE``) in ``execute()`` calls
    taking a string literal or ``sa.text(<literal>)``.

    Args:
        source (str): Full Python source of the migration revision file.

    Returns:
        list[str]: Detected operation descriptions with line numbers, in source
        order. Empty when no destructive operation is found.
    """
    tree = ast.parse(source)
    aliases = _import_aliases(tree)
    upgrades = _upgrade_nodes(tree)
    found: list[str] = []
    for fn in upgrades:
        calls = sorted(
            (node for node in ast.walk(fn) if isinstance(node, ast.Call)),
            key=lambda node: (node.lineno, node.col_offset),
        )
        for call in calls:
            label = _call_label(call, aliases)
            if label is not None:
                found.append(label)
    return found


def read_destructive_approval(source: str) -> str | None:
    """Read a module-level ``destructive`` approval reason without executing it.

    A revision opts into an intentional drop by declaring a non-empty string
    literal at module scope:

    .. code-block:: python

        destructive: str = "rows copied to new_events in a1b2c3d4e5f6"

    Args:
        source (str): Full Python source of the migration revision file.

    Returns:
        str | None: Stripped approval reason when present and non-empty,
        otherwise ``None``.
    """
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.AnnAssign):
            if (
                isinstance(node.target, ast.Name)
                and node.target.id == "destructive"
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                reason = node.value.value.strip()
                return reason or None
        elif isinstance(node, ast.Assign):
            targets_destructive = any(
                isinstance(target, ast.Name) and target.id == "destructive"
                for target in node.targets
            )
            if (
                targets_destructive
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                reason = node.value.value.strip()
                return reason or None
    return None


__all__: list[str] = [
    "DESTRUCTIVE_CALL_NAMES",
    "read_destructive_approval",
    "scan_destructive_ops",
]

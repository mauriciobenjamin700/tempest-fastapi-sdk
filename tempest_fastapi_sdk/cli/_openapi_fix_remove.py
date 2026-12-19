"""The removing half of ``openapi-errors --fix`` (#1097).

:mod:`tempest_fastapi_sdk.cli.openapi_fix` only ever inserted text before a
closing parenthesis. Taking a name *out* of a declaration and out of an
import needs a different edit: a replacement of a known span. Each helper
here returns ``(start, end, text)`` spans over the original source, and
:func:`~tempest_fastapi_sdk.cli.openapi_fix.render_file` applies them with the
insertions.

Two spans are rewritten whole rather than edited token by token:

* **A declaration call that loses an argument** —
  ``error_responses(A, B, C)`` minus ``B`` — is rewritten from its argument
  list: the kept arguments, the names being added and the keywords, joined by
  ``", "``. ``ruff format`` re-wraps it afterwards. A comment *inside* that
  call is lost; the rest of the file is untouched.
* **An import that loses a name** is rewritten as one ``from m import ...``
  statement with the names that stay, or deleted when none does.

A call left with no argument stays as ``error_responses()`` / ``@raises()``:
both are valid and declare nothing, the helper import stays used, and no
``responses=`` keyword or decorator line is ever deleted — the smallest edit
that keeps the module importable.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Collection

Span = tuple[int, int, str]
"""A replacement: ``(start offset, end offset, new text)`` over the source."""


def line_offsets(source: str) -> list[int]:
    """Return the offset at which each 1-indexed line starts.

    Args:
        source (str): The file contents.

    Returns:
        list[int]: ``offsets[n]`` is where line ``n`` starts; index ``0`` is
        unused padding.
    """
    offsets = [0, 0]
    for index, char in enumerate(source):
        if char == "\n":
            offsets.append(index + 1)
    return offsets


def node_offset(source: str, offsets: list[int], line: int, col: int) -> int:
    """Convert an ``ast`` ``(line, byte column)`` to a string offset.

    Args:
        source (str): The file contents.
        offsets (list[int]): :func:`line_offsets` of ``source``.
        line (int): 1-indexed line.
        col (int): UTF-8 byte column, as ``ast`` reports it.

    Returns:
        int: The offset into ``source``.
    """
    start = offsets[line]
    end = source.find("\n", start)
    raw = source[start : end if end != -1 else len(source)]
    return start + len(raw.encode("utf-8")[:col].decode("utf-8", errors="ignore"))


def argument_name(node: ast.expr) -> str | None:
    """Return the class name a declaration argument names.

    Args:
        node (ast.expr): A positional argument of a declaration call.

    Returns:
        str | None: ``X`` for ``X`` and ``pkg.X``; ``None`` for anything
        else (a starred expression, a call), which is never removed.
    """
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def rewrite_call(
    source: str,
    offsets: list[int],
    call: ast.Call,
    removals: Collection[str],
    additions: list[str],
) -> tuple[Span, list[ast.Name]]:
    """Rewrite a declaration call's arguments without ``removals``.

    Args:
        source (str): The file contents.
        offsets (list[int]): :func:`line_offsets` of ``source``.
        call (ast.Call): The ``error_responses(...)`` / ``raises(...)`` call.
        removals (Collection[str]): Class names to take out.
        additions (list[str]): Names to append after the kept ones.

    Returns:
        tuple[Span, list[ast.Name]]: The span replacing everything between
        the parentheses, and the ``Name`` nodes that were dropped — the
        caller needs them to tell whether an import is still used.
    """
    kept: list[str] = []
    dropped: list[ast.Name] = []
    for arg in call.args:
        name = argument_name(arg)
        if name is not None and name in removals:
            if isinstance(arg, ast.Name):
                dropped.append(arg)
            continue
        kept.append(ast.get_source_segment(source, arg) or ast.unparse(arg))
    kept.extend(additions)
    for keyword in call.keywords:
        kept.append(ast.get_source_segment(source, keyword) or ast.unparse(keyword))
    func_end = node_offset(
        source, offsets, call.func.end_lineno or 0, call.func.end_col_offset or 0
    )
    open_paren = source.index("(", func_end)
    close_paren = (
        node_offset(source, offsets, call.end_lineno or 0, call.end_col_offset or 0) - 1
    )
    return (open_paren + 1, close_paren, ", ".join(kept)), dropped


_WORD = r"(?<![\w.]){name}(?!\w)"
"""A name as a whole word in a string — ``"X"``, ``"list[X]"``, not ``"XY"``."""


def unused_names(
    tree: ast.Module, names: Collection[str], dropped: Collection[ast.Name]
) -> set[str]:
    """Return the names nothing in the module uses once ``dropped`` is gone.

    Conservative on purpose: a ``Name`` anywhere else — another decorator,
    a ``raise``, an annotation, ``isinstance`` — keeps the name in use, and
    so does any string constant holding it as a word (``__all__``, a quoted
    annotation), since a removed import there is a runtime or type-check
    failure the reader did not ask for.

    Args:
        tree (ast.Module): The parsed module, before the edit.
        names (Collection[str]): Candidates for removal.
        dropped (Collection[ast.Name]): The argument nodes the edit removes.

    Returns:
        set[str]: The candidates with no remaining use.
    """
    dropped_ids = {id(node) for node in dropped}
    used: set[str] = set()
    patterns = {name: re.compile(_WORD.format(name=re.escape(name))) for name in names}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in names:
            if id(node) not in dropped_ids:
                used.add(node.id)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            used.update(
                name for name, pattern in patterns.items() if pattern.search(node.value)
            )
    return set(names) - used


def rewrite_imports(
    source: str,
    offsets: list[int],
    tree: ast.Module,
    drop: Collection[str],
    joins: dict[str, list[str]],
    blocks: dict[str, ast.ImportFrom],
) -> tuple[list[Span], set[str]]:
    """Remove ``drop`` from the module's top-level ``from ... import``.

    Only statements directly in the module body are edited: an import under
    ``if TYPE_CHECKING:`` or inside a function is left alone, since deleting
    the last statement of a block would leave it empty.

    Args:
        source (str): The file contents.
        offsets (list[int]): :func:`line_offsets` of ``source``.
        tree (ast.Module): The parsed module.
        drop (Collection[str]): Bound names to remove.
        joins (dict[str, list[str]]): Names queued to join an existing import
            block, by module. A rewritten block takes its joins in, so the
            two edits never overlap.
        blocks (dict[str, ast.ImportFrom]): The block each join targets.

    Returns:
        tuple[list[Span], set[str]]: The spans, and the modules whose joins
        were absorbed (the caller must not insert those again).
    """
    spans: list[Span] = []
    absorbed: set[str] = set()
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom):
            continue
        if not any((alias.asname or alias.name) in drop for alias in node.names):
            continue
        kept = [
            f"{alias.name} as {alias.asname}" if alias.asname else alias.name
            for alias in node.names
            if (alias.asname or alias.name) not in drop
        ]
        module = node.module or ""
        if node.module is not None and blocks.get(node.module) is node:
            kept.extend(joins.get(node.module, []))
            absorbed.add(node.module)
        start = node_offset(source, offsets, node.lineno, node.col_offset)
        end = node_offset(
            source, offsets, node.end_lineno or node.lineno, node.end_col_offset or 0
        )
        if kept:
            text = f"from {'.' * node.level}{module} import {', '.join(kept)}"
            spans.append((start, end, text))
            continue
        line_start = offsets[node.lineno]
        line_end = source.find("\n", end)
        line_end = len(source) if line_end == -1 else line_end + 1
        alone = (
            not source[line_start:start].strip() and not source[end:line_end].strip()
        )
        if alone:
            spans.append((line_start, line_end, ""))
        else:
            spans.append((start, end, "pass"))
    return spans, absorbed


__all__: list[str] = [
    "Span",
    "argument_name",
    "line_offsets",
    "node_offset",
    "rewrite_call",
    "rewrite_imports",
    "unused_names",
]

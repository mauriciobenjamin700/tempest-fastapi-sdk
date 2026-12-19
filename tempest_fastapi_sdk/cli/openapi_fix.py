"""Write the missing error declarations back into the routes that need them.

:mod:`tempest_fastapi_sdk.cli.openapi_errors` finds routes whose reachable
exceptions are not declared. This module closes the loop: it injects
``responses=error_responses(...)`` into the route decorator, appends to a
declaration that already exists, and adds whatever imports the new names
need.

Four properties make an automatic source rewrite defensible here:

* **Edits are anchored on AST positions, never on a regex.** Every insertion
  point is the closing parenthesis of a call node, so nothing depends on how
  the decorator happens to be formatted, and comments and layout elsewhere in
  the file are untouched. A call or import that *loses* a name is rewritten
  whole (:mod:`~tempest_fastapi_sdk.cli._openapi_fix_remove`).
* **It removes only what a complete analysis proves.** An ``unreachable``
  name leaves the declaration only when every call and raise on the route's
  flow was resolved (:attr:`RouteFinding.incomplete` is empty); otherwise it
  stays and is reported as ``kept``. Its import goes too, and only when
  nothing else in the file uses the name. ``--keep-unreachable`` turns
  removal off, back to the add-only behaviour of 1.1 (#1097).
* **The file never keeps a bare name.** A declared name the file does not
  define or import (``undefined``) is imported when it resolves and taken
  out of the declaration when it does not, so the module imports again.
* **A dirty working tree is refused.** With a clean tree, ``git diff`` is the
  review and ``git checkout`` is the undo — which is the real safety net for
  a tool that edits code the user wrote.
"""

from __future__ import annotations

import ast
import difflib
import importlib.util
import io
import shutil
import subprocess
import sys
import tokenize
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path

from tempest_fastapi_sdk.cli._openapi_errors_ast import declaration_calls
from tempest_fastapi_sdk.cli._openapi_fix_remove import (
    Span,
    argument_name,
    line_offsets,
    rewrite_call,
    rewrite_imports,
    unused_names,
)
from tempest_fastapi_sdk.cli.openapi_errors import RouteFinding

DECLARATION_HELPER: str = "error_responses"
"""The helper injected when a route declares nothing yet.

Chosen over ``@raises`` because it works with a plain ``fastapi.APIRouter``.
``@raises`` is only read by ``TempestAPIRouter``, so injecting it into a
project using a plain router would produce a decorator that silently does
nothing — the worst possible outcome for a tool meant to close a
documentation gap. An existing ``@raises`` **is** extended, since its
presence proves the project already opted into that style.
"""

HELPER_IMPORT: str = "from tempest_fastapi_sdk.api import error_responses"
"""Import added when a file gains its first ``error_responses`` call."""

SDK_EXCEPTIONS_MODULE: str = "tempest_fastapi_sdk.exceptions"
"""The public package an SDK exception is imported from.

The package, not the submodule that defines the class
(``tempest_fastapi_sdk.exceptions.conflict``): the same import-from-the-package
rule ``IMP002`` enforces for project code (#722).
"""


class DirtyWorkingTreeError(RuntimeError):
    """Raised when ``--fix`` is asked to edit a repository with local changes."""


@dataclass(slots=True)
class FilePlan:
    """The edits queued for one source file.

    Attributes:
        path (Path): The file to rewrite.
        insertions (list[tuple[int, str]]): ``(byte offset, text)`` pairs,
            applied from the end backwards so earlier offsets stay valid.
        imports (list[str]): Import statements the file is missing.
        routes (list[str]): Human-readable ``METHOD path`` labels, for the
            summary.
        unresolved (list[str]): Exception names that could not be imported,
            so the caller can report them instead of writing a ``NameError``.
        replacements (list[Span]): ``(start, end, text)`` spans over the
            original source — a declaration call or an import losing a name.
        added (list[str]): Undocumented names written, once per route.
        removed (list[str]): Unreachable names taken out, once per route.
        undefined_imported (list[str]): Undefined names given an import.
        undefined_removed (list[str]): Undefined names that resolve nowhere
            and were taken out of the declaration.
        kept (list[tuple[str, list[str], str]]): ``(route label, names,
            reason)`` for unreachable names left in place — the analysis was
            incomplete, or removal was turned off.
        dropped_imports (list[str]): Names whose import was removed because
            nothing else in the file used them.
    """

    path: Path
    insertions: list[tuple[int, str]] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    routes: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    replacements: list[Span] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    undefined_imported: list[str] = field(default_factory=list)
    undefined_removed: list[str] = field(default_factory=list)
    kept: list[tuple[str, list[str], str]] = field(default_factory=list)
    dropped_imports: list[str] = field(default_factory=list)


def sdk_exception_names() -> frozenset[str]:
    """Return the exception classes ``tempest_fastapi_sdk.exceptions`` exports.

    Read from the package's ``__all__`` and filtered to
    :class:`BaseException` subclasses, so the constants and factories that
    package also exports are never offered as an import for a decorator.
    Nothing outside the SDK is scanned — ``site-packages`` is not walked.

    Returns:
        frozenset[str]: The importable SDK exception class names.
    """
    import tempest_fastapi_sdk.exceptions as sdk_exceptions

    names: set[str] = set()
    for name in sdk_exceptions.__all__:
        value: object = getattr(sdk_exceptions, name, None)
        if isinstance(value, type) and issubclass(value, BaseException):
            names.add(name)
    return frozenset(names)


def ensure_clean_worktree(root: Path) -> None:
    """Refuse to continue when the repository has uncommitted changes.

    Args:
        root (Path): Directory inside the repository to check.

    Raises:
        DirtyWorkingTreeError: When ``git status --porcelain`` reports
            anything. A clean tree is what makes ``git diff`` a usable
            review of the rewrite and ``git checkout`` a usable undo.
    """
    completed = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        return
    if completed.stdout.strip():
        raise DirtyWorkingTreeError(
            "the working tree has uncommitted changes. Commit or stash them "
            "first — with a clean tree, `git diff` reviews what this wrote "
            "and `git checkout` undoes it."
        )


def _offset_of(source: str, line: int, col: int) -> int:
    """Convert a 1-indexed ``(line, col)`` AST position to a string offset.

    Args:
        source (str): The file contents.
        line (int): 1-indexed line number.
        col (int): 0-indexed **UTF-8 byte** column, as ``ast`` reports it.

    Returns:
        int: The offset into ``source``.
    """
    start = 0
    for _ in range(line - 1):
        start = source.index("\n", start) + 1
    # ast columns are byte offsets; decode the prefix to land on a character
    # boundary when the line holds non-ASCII text.
    line_end = source.find("\n", start)
    raw = source[start : line_end if line_end != -1 else len(source)]
    return start + len(raw.encode("utf-8")[:col].decode("utf-8", errors="ignore"))


_LAYOUT_TOKENS: frozenset[int] = frozenset(
    {
        tokenize.COMMENT,
        tokenize.DEDENT,
        tokenize.ENCODING,
        tokenize.INDENT,
        tokenize.NEWLINE,
        tokenize.NL,
    }
)
"""Token types that carry layout, not code, and so cannot end an argument."""


def _char_offset_of(source: str, line: int, col: int) -> int:
    """Convert a 1-indexed ``(line, col)`` ``tokenize`` position to an offset.

    Distinct from :func:`_offset_of` because the two libraries disagree on what
    a column is: ``ast`` reports UTF-8 byte columns, ``tokenize`` reports
    character columns. Feeding a ``tokenize`` position to :func:`_offset_of`
    lands past the intended character on any line holding non-ASCII text.

    Args:
        source (str): The file contents.
        line (int): 1-indexed line number.
        col (int): 0-indexed character column.

    Returns:
        int: The offset into ``source``.
    """
    start = 0
    for _ in range(line - 1):
        start = source.index("\n", start) + 1
    return start + col


def _separator_before(source: str, offset: int) -> str:
    """Return the separator an argument inserted at ``offset`` needs.

    The insertion point is the closing parenthesis of a call, and what sits
    before it decides whether a comma is needed. A decorator formatted over
    several lines carries a **trailing comma** — the shape ``ruff format`` and
    ``black`` produce, and therefore the shape most real routes have::

        @router.put(
            "/me",
            status_code=200,
        )

    Prefixing an unconditional ``", "`` there emits ``status_code=200,\\n,
    responses=...`` — two commas in a row, a ``SyntaxError`` that took down the
    whole ``--fix`` run on the first route it met.

    Tokenizing is what makes the check trustworthy: a ``,`` or ``#`` inside a
    string literal (``description="a, b"``) is a token of its own, so scanning
    backwards over raw text would mistake it for real punctuation.

    Args:
        source (str): The file contents.
        offset (int): The insertion point — the closing parenthesis.

    Returns:
        str: ``""`` when the call already ends with a comma or is empty,
        ``", "`` when the new argument must be separated from the previous one.
    """
    last: str | None = None
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type in _LAYOUT_TOKENS:
                continue
            if _char_offset_of(source, *token.end) > offset:
                break
            last = token.string
    except (IndentationError, tokenize.TokenError):
        return ", "
    return "" if last in {",", "("} else ", "


def _module_path(file: Path, root: Path) -> str | None:
    """Return the dotted import path for ``file`` under ``root``.

    Args:
        file (Path): The defining module.
        root (Path): The project root the import is written relative to.

    Returns:
        str | None: A dotted path such as ``"src.core.exceptions"``, or
        ``None`` when the file lies outside ``root`` and no import can be
        derived.
    """
    try:
        relative = file.resolve().relative_to(root.resolve())
    except ValueError:
        return None
    parts = list(relative.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts) if parts else None


def _reexports(init: Path, name: str) -> bool:
    """Tell whether a package's ``__init__.py`` re-exports ``name``.

    Args:
        init (Path): The ``__init__.py`` to read.
        name (str): The exported name.

    Returns:
        bool: ``True`` when the file imports ``name`` (``from .x import
        Name``, with or without ``as Name``) or lists it in ``__all__``. A
        wildcard import does not count: it cannot be checked by reading.
    """
    try:
        tree = ast.parse(init.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return False
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and any(
            (alias.asname or alias.name) == name for alias in node.names
        ):
            return True
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign):
            targets, value = [node.target], node.value
        if any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets) and (
            isinstance(value, ast.List | ast.Tuple)
            and any(
                isinstance(item, ast.Constant) and item.value == name
                for item in value.elts
            )
        ):
            return True
    return False


def _import_module_for(defining: Path, name: str, root: Path) -> str | None:
    """Return the shallowest package ``name`` can be imported from.

    The project rule is to import from the package, never from the module
    that defines the class: ``from src.core.exceptions import X``, not
    ``from src.core.exceptions.bad_request import X``, with every
    ``__init__.py`` re-exporting. The ``lint-layers`` ``IMP002`` check
    reports the submodule form, so writing it here made ``--fix`` produce
    code the next gate flags (#722).

    Starting from the defining module, this climbs while the enclosing
    package's ``__init__.py`` re-exports the name and stays under ``root``,
    and keeps the shallowest one reached.

    Args:
        defining (Path): The file that defines ``name``.
        name (str): The exception class name.
        root (Path): The project root.

    Returns:
        str | None: The dotted import path, or ``None`` when the defining
        file lies outside ``root``.
    """
    best = defining
    current = (
        defining.parent.parent if defining.name == "__init__.py" else defining.parent
    )
    resolved_root = root.resolve()
    while True:
        init = current / "__init__.py"
        if not init.is_file() or not current.resolve().is_relative_to(resolved_root):
            break
        if not _reexports(init, name):
            break
        best = init
        current = current.parent
    return _module_path(best, root)


def _import_blocks(tree: ast.Module) -> dict[str, ast.ImportFrom]:
    """Return the first absolute ``from <module> import ...`` per module.

    Args:
        tree (ast.Module): The parsed module.

    Returns:
        dict[str, ast.ImportFrom]: Module path to its top-level import node,
        so a new name can join the block instead of opening a second one.
    """
    blocks: dict[str, ast.ImportFrom] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.ImportFrom)
            and node.level == 0
            and node.module
            and not any(alias.name == "*" for alias in node.names)
        ):
            blocks.setdefault(node.module, node)
    return blocks


def _existing_names(tree: ast.Module) -> set[str]:
    """Return every name already imported or defined at module level.

    Args:
        tree (ast.Module): The parsed module.

    Returns:
        set[str]: Names the module can already reference without a new
        import.
    """
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.update(alias.asname or alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            names.update(
                (alias.asname or alias.name).split(".")[0] for alias in node.names
            )
        elif isinstance(node, ast.ClassDef):
            names.add(node.name)
    return names


def _import_anchor(source: str, tree: ast.Module) -> int:
    """Return the offset where a new import block should be inserted.

    Args:
        source (str): The file contents.
        tree (ast.Module): The parsed module.

    Returns:
        int: Offset just past the last top-level import, or past the module
        docstring when the file imports nothing.
    """
    last = None
    for node in tree.body:
        if isinstance(node, ast.Import | ast.ImportFrom):
            last = node
        elif last is not None:
            break
    if last is not None:
        end = last.end_lineno or last.lineno
        return _offset_of(source, end, 0) + len(
            source.splitlines(keepends=True)[end - 1]
        )
    if tree.body and isinstance(tree.body[0], ast.Expr):
        end = tree.body[0].end_lineno or 1
        return _offset_of(source, end, 0) + len(
            source.splitlines(keepends=True)[end - 1]
        )
    return 0


def _resolve_import(
    name: str, locations: dict[str, Path], sdk: Collection[str], root: Path
) -> str | None:
    """Return the module a missing exception name is imported from.

    Args:
        name (str): The exception class name.
        locations (dict[str, Path]): Project class name to defining file.
        sdk (Collection[str]): Names importable from
            :data:`SDK_EXCEPTIONS_MODULE`.
        root (Path): Project root.

    Returns:
        str | None: The project package that re-exports it
        (:func:`_import_module_for`), :data:`SDK_EXCEPTIONS_MODULE`, or
        ``None`` when neither has it.
    """
    defining = locations.get(name)
    if defining is not None:
        return _import_module_for(defining, name, root)
    if name in sdk:
        return SDK_EXCEPTIONS_MODULE
    return None


def plan_file(
    path: Path,
    findings: list[RouteFinding],
    locations: dict[str, Path],
    root: Path,
    *,
    sdk_names: Collection[str] | None = None,
    remove_unreachable: bool = False,
) -> FilePlan:
    """Build the edit plan for one file.

    Args:
        path (Path): The file to rewrite.
        findings (list[RouteFinding]): Its routes with undocumented
            exceptions.
        locations (dict[str, Path]): Exception class name to defining file.
        root (Path): Project root, used to derive import paths.
        sdk_names (Collection[str] | None): Exception names importable from
            :data:`SDK_EXCEPTIONS_MODULE`. ``None`` reads them from the SDK
            (:func:`sdk_exception_names`). A caller that knows every class
            the project defines passes this set minus those names, so a
            project class the scan could not place (defined in two files)
            stays unresolved instead of silently becoming the SDK's.
        remove_unreachable (bool): Take ``unreachable`` names out of the
            declaration when the route's analysis is complete. Off by default
            here; the command turns it on unless ``--keep-unreachable``.

    Each route position recorded by the analyzer is the closing parenthesis
    of a call, and the new argument is inserted just before it. A missing
    exception is resolved in this order: a name the file already has; a
    project class, imported from the shallowest package that re-exports it
    (:func:`_import_module_for`); an SDK exception, imported from
    :data:`SDK_EXCEPTIONS_MODULE`. When the file already imports from that
    package, the name joins that block instead of a second ``from`` line.

    A name none of these resolves is **never** written into a decorator —
    doing so produced a module that raises ``NameError`` on import (#1094).
    It goes to :attr:`FilePlan.unresolved` and the route keeps its drift; a
    route left with nothing resolvable is not touched at all.

    An ``undefined`` name (#1097) is resolved the same way and imported; one
    that resolves nowhere is taken out of the declaration, as is every
    ``unreachable`` name of a route whose analysis is complete when
    ``remove_unreachable`` is on. A declaration call that loses a name is
    rewritten (:func:`~tempest_fastapi_sdk.cli._openapi_fix_remove.rewrite_call`),
    names being added to it included, and the import of a removed name goes
    when nothing else in the file uses it.

    Returns:
        FilePlan: The queued insertions, imports and labels. A route whose
        decorator position is unknown is skipped rather than guessed at.
    """
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    offsets = line_offsets(source)
    plan = FilePlan(path=path)
    known = _existing_names(tree)
    sdk = sdk_exception_names() if sdk_names is None else frozenset(sdk_names)
    wanted: dict[str, str] = {}
    handlers = {
        node.lineno: node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }
    dropped: list[ast.Name] = []
    removed_names: set[str] = set()

    for finding in findings:
        route = finding.route
        label = f"{route.method} {route.path}"
        handler = handlers.get(finding.function.lineno)
        if route.error_responses_end is not None:
            anchor: tuple[int, int] | None = route.error_responses_end
            wrap = False
        elif route.raises_end is not None:
            anchor = route.raises_end
            wrap = False
        else:
            anchor = route.decorator_end
            wrap = True
        imports: dict[str, str] = {}
        removals: set[str] = set()
        if finding.unreachable:
            if remove_unreachable and not finding.incomplete and handler is not None:
                removals.update(finding.unreachable)
                plan.removed.extend(finding.unreachable)
            else:
                reason = (
                    f"incomplete analysis: {', '.join(finding.incomplete)}"
                    if finding.incomplete
                    else "--keep-unreachable"
                )
                plan.kept.append((label, list(finding.unreachable), reason))
        for name in finding.undefined:
            if name in removals:
                continue
            module = _resolve_import(name, locations, sdk, root)
            if module is not None:
                imports[name] = f"from {module} import {name}"
                plan.undefined_imported.append(name)
            elif handler is not None:
                removals.add(name)
                plan.undefined_removed.append(name)
        resolved: list[str] = []
        if anchor is not None:
            for name in finding.undocumented:
                if name in known:
                    resolved.append(name)
                    continue
                module = _resolve_import(name, locations, sdk, root)
                if module is None:
                    plan.unresolved.append(name)
                    continue
                resolved.append(name)
                imports[name] = f"from {module} import {name}"
        calls = [
            call
            for decorator in (handler.decorator_list if handler else [])
            for call in declaration_calls(decorator)
        ]
        touched = [
            call
            for call in calls
            if any(argument_name(arg) in removals for arg in call.args)
        ]
        appended = False
        for call in touched:
            is_anchor = not wrap and anchor == (
                call.end_lineno or 0,
                call.end_col_offset or 0,
            )
            span, gone = rewrite_call(
                source, offsets, call, removals, resolved if is_anchor else []
            )
            plan.replacements.append(span)
            dropped.extend(gone)
            removed_names.update(node.id for node in gone)
            appended = appended or is_anchor
        if resolved and not appended and anchor is not None:
            joined = ", ".join(resolved)
            addition = f"responses={DECLARATION_HELPER}({joined})" if wrap else joined
            offset = _offset_of(source, anchor[0], anchor[1]) - 1
            plan.insertions.append(
                (offset, f"{_separator_before(source, offset)}{addition}")
            )
            if wrap and DECLARATION_HELPER not in known:
                wanted[DECLARATION_HELPER] = HELPER_IMPORT
        plan.added.extend(resolved)
        if resolved or touched:
            plan.routes.append(label)
        wanted.update(imports)

    blocks = _import_blocks(tree)
    by_module: dict[str, list[str]] = {}
    joining: dict[str, list[str]] = {}
    for name, statement in wanted.items():
        if statement == HELPER_IMPORT:
            by_module.setdefault(HELPER_IMPORT, [])
            continue
        module = statement.split(" import ")[0]
        if module.removeprefix("from ") in blocks:
            joining.setdefault(module.removeprefix("from "), []).append(name)
            continue
        by_module.setdefault(module, []).append(name)
    drop = unused_names(tree, removed_names - wanted.keys(), dropped)
    import_spans, absorbed = rewrite_imports(
        source, offsets, tree, drop, joining, blocks
    )
    plan.replacements.extend(import_spans)
    plan.dropped_imports.extend(sorted(drop))
    for module in absorbed:
        joining.pop(module, None)
    for module, names in joining.items():
        node = blocks[module]
        end = _offset_of(
            source, node.end_lineno or node.lineno, node.end_col_offset or 0
        )
        added = ", ".join(sorted(names))
        if source[end - 1] == ")":
            plan.insertions.append(
                (end - 1, f"{_separator_before(source, end - 1)}{added}")
            )
        else:
            plan.insertions.append((end, f", {added}"))
    for module, names in sorted(by_module.items()):
        if module == HELPER_IMPORT:
            plan.imports.append(HELPER_IMPORT)
        else:
            plan.imports.append(f"{module} import {', '.join(sorted(names))}")
    return plan


def render_file(plan: FilePlan) -> str:
    """Apply a plan to its file's text and return the result.

    Args:
        plan (FilePlan): The queued edits.

    Returns:
        str: The rewritten source. Insertions and replacements are applied
        from the highest offset down, so earlier offsets stay valid as the
        string changes.

    Raises:
        ValueError: When two edits overlap — a planning defect, refused
            rather than written as mangled source.
    """
    source = plan.path.read_text(encoding="utf-8")
    edits: list[Span] = [
        *((offset, offset, text) for offset, text in plan.insertions),
        *plan.replacements,
    ]
    edits.sort(key=lambda item: (item[0], item[1]), reverse=True)
    floor = len(source) + 1
    for start, end, text in edits:
        if end > floor:
            raise ValueError(f"{plan.path}: overlapping edits at offset {start}")
        source = source[:start] + text + source[end:]
        floor = start
    if plan.imports:
        tree = ast.parse(source)
        anchor = _import_anchor(source, tree)
        block = "".join(f"{line}\n" for line in plan.imports)
        source = source[:anchor] + block + source[anchor:]
    return source


def ruff_runner() -> list[str] | None:
    """Return an argv prefix that really runs ruff, or ``None``.

    Resolution order, widest-reaching first:

    1. ``ruff`` on ``PATH`` — an activated venv or a global install.
    2. ``<current interpreter> -m ruff`` when the module is importable. This
       is the case ``PATH`` misses: ``tempest`` invoked by absolute path from
       a venv that also has ruff, so its ``bin/`` never joined ``PATH``.
    3. ``uv run ruff``, for a project-local venv that is not activated.

    Every candidate is probed with ``--version`` and only accepted on exit
    ``0``. The probe is what makes the answer trustworthy: ``uv run`` resolves
    from the *target project's* directory, so outside a uv project it exists
    on ``PATH`` yet cannot run anything, and an unprobed candidate would make
    the caller believe the source was normalized when it was not.

    Returns:
        list[str] | None: argv prefix to extend with ruff arguments, or
        ``None`` when no working ruff could be found.
    """
    candidates: list[list[str]] = []
    direct = shutil.which("ruff")
    if direct is not None:
        candidates.append([direct])
    if importlib.util.find_spec("ruff") is not None:
        candidates.append([sys.executable, "-m", "ruff"])
    uv = shutil.which("uv")
    if uv is not None:
        candidates.append([uv, "run", "ruff"])
    for candidate in candidates:
        probe = subprocess.run(
            [*candidate, "--version"],
            capture_output=True,
            check=False,
        )
        if probe.returncode == 0:
            return candidate
    return None


def normalize(source: str, suffix: str = ".py", near: Path | None = None) -> str:
    """Run ``ruff format`` and the import sorter over rewritten source.

    The insertion is a single-line splice, so a decorator that was already
    wrapped comes out over-long, and a new import lands wherever the anchor
    was rather than in sorted position. Both are fixed here rather than by
    the caller, so the ``--dry-run`` diff shows exactly what a real write
    would produce — a preview that differs from the write is worse than no
    preview.

    Args:
        source (str): The rewritten file contents.
        suffix (str): Extension for the temporary file ruff is pointed at.
        near (Path | None): Directory to place that temporary file in —
            pass the directory of the file being rewritten. Ruff discovers
            its settings by walking up from the path it is given, so a
            scratch file in the system temp directory is formatted with
            ruff's defaults instead of the project's ``line-length`` and
            ``isort`` sections, and the result then fails the project's own
            ``ruff format --check``. Defaults to the system temp directory
            when the caller has no better place to point at.

    Returns:
        str: The formatted source, or ``source`` unchanged when no working
        ruff was found (see :func:`ruff_runner`). Degrading is safe — the
        splice is already valid Python, just unsorted and possibly over-long
        — but the caller should say so, because the project's own
        ``ruff check`` will then flag the file this command just wrote.
    """
    import tempfile

    runner = ruff_runner()
    if runner is None:
        return source
    with tempfile.TemporaryDirectory(dir=near) as directory:
        scratch = Path(directory) / f"scratch{suffix}"
        scratch.write_text(source, encoding="utf-8")
        subprocess.run(
            [*runner, "check", "--fix", "--quiet", "--select", "I", str(scratch)],
            check=False,
            capture_output=True,
        )
        subprocess.run(
            [*runner, "format", "--quiet", str(scratch)],
            check=False,
            capture_output=True,
        )
        return scratch.read_text(encoding="utf-8")


def unified_diff(path: Path, before: str, after: str, root: Path) -> str:
    """Render a unified diff between two versions of a file.

    Args:
        path (Path): The file, for the diff header.
        before (str): Original contents.
        after (str): Rewritten contents.
        root (Path): Project root, so the header shows a relative path.

    Returns:
        str: The diff, empty when the two are identical.
    """
    try:
        label = path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        label = path.as_posix()
    return "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"a/{label}",
            tofile=f"b/{label}",
        )
    )


__all__: list[str] = [
    "DECLARATION_HELPER",
    "HELPER_IMPORT",
    "SDK_EXCEPTIONS_MODULE",
    "DirtyWorkingTreeError",
    "FilePlan",
    "ensure_clean_worktree",
    "normalize",
    "plan_file",
    "render_file",
    "ruff_runner",
    "sdk_exception_names",
    "unified_diff",
]

"""File discovery and AST helpers shared by the ``tempest lint-layers`` checks."""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from pathlib import Path

from tempest_fastapi_sdk.cli._layer_lint_rules import (
    EXCEPTIONS_PATH,
    NO_BASE_SERVICE_MARKER,
    SKIPPED_DIRS,
    SOURCE_ROOTS,
    _ParsedModule,
)


def scan_roots(target: Path) -> list[Path]:
    """Return the directories to scan for a check target.

    Args:
        target (Path): The path handed to ``tempest check`` /
            ``tempest lint-layers`` — usually the project root.

    Returns:
        list[Path]: ``target/src`` and/or ``target/app`` when present,
        otherwise ``target`` itself (so ``tempest lint-layers src``
        works too). A file target yields an empty list.
    """
    if not target.is_dir():
        return []
    roots = [target / name for name in SOURCE_ROOTS if (target / name).is_dir()]
    return roots or [target]


def _layer_dirs(root: Path, name: str) -> Iterator[Path]:
    """Yield every directory called ``name`` under ``root``.

    Hidden directories and the ones in :data:`SKIPPED_DIRS` are not
    descended into, so a virtualenv inside the target is never read.

    Args:
        root (Path): Directory to walk.
        name (str): Directory name to look for.

    Yields:
        Path: Each matching directory, in sorted order.
    """
    if root.name == name:
        yield root
        return
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if child.name in SKIPPED_DIRS:
            continue
        yield from _layer_dirs(child, name)


def _source_files(root: Path) -> Iterator[Path]:
    """Yield every ``.py`` file under ``root``, skipping what is never source.

    Hidden directories and the ones in :data:`SKIPPED_DIRS` are not
    descended into, the same way :func:`_layer_dirs` walks.

    Args:
        root (Path): Directory to walk.

    Yields:
        Path: Each Python file, in sorted order.
    """
    for child in sorted(root.iterdir()):
        if child.name.startswith("."):
            continue
        if child.is_dir():
            if child.name not in SKIPPED_DIRS:
                yield from _source_files(child)
        elif child.suffix == ".py":
            yield child


def _python_files(directories: Iterable[Path]) -> list[Path]:
    """List the ``.py`` files under the given directories.

    A hidden directory is skipped only below the layer directory being
    walked: the check looks at the path relative to it, so a project that
    itself lives under a hidden directory (a ``.claude/worktrees/<task>``
    checkout, ``~/.cache/...``) is still linted in full instead of
    silently yielding no files.

    Args:
        directories (Iterable[Path]): Layer directories.

    Returns:
        list[Path]: Sorted, de-duplicated file paths.
    """
    files: set[Path] = set()
    for directory in directories:
        files.update(
            path
            for path in directory.rglob("*.py")
            if not any(
                part.startswith(".") for part in path.relative_to(directory).parts
            )
        )
    return sorted(files)


def _parse(path: Path) -> _ParsedModule | None:
    """Parse one file, skipping it when it is not valid Python.

    A file that does not parse is ``ruff``'s finding, not this checker's,
    and ``tempest check`` runs ``ruff`` first.

    Args:
        path (Path): The file.

    Returns:
        _ParsedModule | None: The parsed module, or ``None`` on a syntax
        or decoding error.
    """
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return None
    return _ParsedModule(path=path, tree=tree, lines=source.splitlines())


def _public_classes(module: ast.Module) -> list[ast.ClassDef]:
    """Return the module's top-level classes whose name is public.

    Args:
        module (ast.Module): The parsed module.

    Returns:
        list[ast.ClassDef]: Classes whose name does not start with ``_``.
    """
    return [
        node
        for node in module.body
        if isinstance(node, ast.ClassDef) and not node.name.startswith("_")
    ]


def _base_name(expression: ast.expr) -> str | None:
    """Return the class name a base expression refers to.

    Args:
        expression (ast.expr): One entry of ``ClassDef.bases`` —
            ``Name``, ``module.Name`` or either subscripted.

    Returns:
        str | None: The bare class name, or ``None`` for anything else.
    """
    if isinstance(expression, ast.Subscript):
        expression = expression.value
    if isinstance(expression, ast.Name):
        return expression.id
    if isinstance(expression, ast.Attribute):
        return expression.attr
    return None


def _sdk_imports(module: ast.Module) -> dict[str, str]:
    """Map local names imported from ``tempest_fastapi_sdk`` to their origin.

    Args:
        module (ast.Module): The parsed module.

    Returns:
        dict[str, str]: Local name (after ``as``) to the imported name.
    """
    names: dict[str, str] = {}
    for node in ast.walk(module):
        if not isinstance(node, ast.ImportFrom) or node.module is None:
            continue
        if node.module.split(".")[0] != "tempest_fastapi_sdk":
            continue
        for alias in node.names:
            names[alias.asname or alias.name] = alias.name
    return names


def _has_marker(parsed: _ParsedModule, node: ast.ClassDef) -> bool:
    """Tell whether a class header carries :data:`NO_BASE_SERVICE_MARKER`.

    The header runs from the ``class`` keyword to the line before the
    first body statement, so a base list split across lines works.

    Args:
        parsed (_ParsedModule): The module the class is in.
        node (ast.ClassDef): The class.

    Returns:
        bool: True when any header line holds the marker.
    """
    last = max(node.lineno, node.body[0].lineno - 1)
    header = parsed.lines[node.lineno - 1 : last]
    return any(NO_BASE_SERVICE_MARKER in line for line in header)


def _accepted_services(modules: list[_ParsedModule]) -> set[str]:
    """Resolve which service class names inherit ``BaseService``.

    Iterates to a fixed point so a service extending another project
    service is accepted once its parent is, whatever the file order.

    Args:
        modules (list[_ParsedModule]): Every module in ``services/``.

    Returns:
        set[str]: Names of the project classes that pass ``SVC001``.
    """
    candidates: list[tuple[str, list[str]]] = []
    accepted: set[str] = set()
    for parsed in modules:
        sdk_names = _sdk_imports(parsed.tree)
        for node in _public_classes(parsed.tree):
            bases: list[str] = []
            for expression in node.bases:
                name = _base_name(expression)
                if name is None:
                    continue
                original = sdk_names.get(name, name)
                if original == "BaseService" or (
                    name in sdk_names and original.endswith("Service")
                ):
                    accepted.add(node.name)
                bases.append(name)
            candidates.append((node.name, bases))
    changed = True
    while changed:
        changed = False
        for name, bases in candidates:
            if name not in accepted and any(base in accepted for base in bases):
                accepted.add(name)
                changed = True
    return accepted


def _parameter_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    """List a function's parameter names, ``self`` excluded.

    Args:
        function (ast.FunctionDef | ast.AsyncFunctionDef): The function.

    Returns:
        list[str]: Every named parameter after the first positional one,
        plus ``*args`` / ``**kwargs`` names.
    """
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args][1:]
    names = [argument.arg for argument in [*positional, *arguments.kwonlyargs]]
    for variadic in (arguments.vararg, arguments.kwarg):
        if variadic is not None:
            names.append(variadic.arg)
    return names


def _is_docstring(statement: ast.stmt) -> bool:
    """Tell whether a statement is a bare string literal.

    Args:
        statement (ast.stmt): The statement.

    Returns:
        bool: True for a docstring-shaped expression statement.
    """
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )


def _forwarded(call: ast.Call, parameters: set[str]) -> bool:
    """Tell whether every argument of a call is a parameter, unchanged.

    Args:
        call (ast.Call): The call.
        parameters (set[str]): The enclosing function's parameter names.

    Returns:
        bool: True when each positional, ``*`` / ``**`` and keyword value
        is a bare reference to one of ``parameters``.
    """
    values: list[ast.expr] = [
        argument.value if isinstance(argument, ast.Starred) else argument
        for argument in call.args
    ]
    values.extend(keyword.value for keyword in call.keywords)
    return all(
        isinstance(value, ast.Name) and value.id in parameters for value in values
    )


def _is_super_init(statement: ast.stmt, parameters: set[str]) -> bool:
    """Tell whether a statement is ``super().__init__(<parameters>)``.

    Also matches the explicit ``BaseService.__init__(self, ...)`` form.

    Args:
        statement (ast.stmt): The statement.
        parameters (set[str]): The ``__init__`` parameter names.

    Returns:
        bool: True for a base-initialiser call that forwards unchanged.
    """
    if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
        return False
    call = statement.value
    function = call.func
    if not isinstance(function, ast.Attribute) or function.attr != "__init__":
        return False
    receiver = function.value
    if (
        isinstance(receiver, ast.Call)
        and isinstance(receiver.func, ast.Name)
        and receiver.func.id == "super"
    ):
        return _forwarded(call, parameters)
    if _base_name(receiver) == "BaseService" and call.args:
        first = call.args[0]
        if isinstance(first, ast.Name) and first.id == "self":
            trimmed = ast.Call(
                func=function, args=call.args[1:], keywords=call.keywords
            )
            return _forwarded(trimmed, parameters)
    return False


def _is_repository_store(statement: ast.stmt, parameters: set[str]) -> bool:
    """Tell whether a statement is ``self.repository = <parameter>``.

    Args:
        statement (ast.stmt): The statement (annotated or not).
        parameters (set[str]): The ``__init__`` parameter names.

    Returns:
        bool: True for a plain store of a parameter into
        ``self.repository``.
    """
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
        target: ast.expr = statement.targets[0]
        value: ast.expr | None = statement.value
    elif isinstance(statement, ast.AnnAssign):
        target, value = statement.target, statement.value
    else:
        return False
    return (
        isinstance(target, ast.Attribute)
        and target.attr == "repository"
        and isinstance(target.value, ast.Name)
        and target.value.id == "self"
        and isinstance(value, ast.Name)
        and value.id in parameters
    )


def _redundant_init(node: ast.ClassDef) -> ast.FunctionDef | None:
    """Return the class ``__init__`` when it repeats what ``BaseService`` does.

    Args:
        node (ast.ClassDef): The service class.

    Returns:
        ast.FunctionDef | None: The ``__init__`` when every statement
        besides the docstring forwards to the base initialiser or stores
        a parameter as ``self.repository``; ``None`` otherwise.
    """
    for statement in node.body:
        if not isinstance(statement, ast.FunctionDef) or statement.name != "__init__":
            continue
        parameters = set(_parameter_names(statement))
        body = [line for line in statement.body if not _is_docstring(line)]
        if body and all(
            _is_super_init(line, parameters) or _is_repository_store(line, parameters)
            for line in body
        ):
            return statement
    return None


def project_root(target: Path) -> Path:
    """Return the project root a check target belongs to.

    Args:
        target (Path): The path handed to ``tempest lint-layers``.

    Returns:
        Path: The parent of a source-root target (``src`` / ``app``),
        ``target`` itself otherwise.
    """
    return target.parent if target.name in SOURCE_ROOTS else target


def find_exceptions_file(target: Path) -> Path | None:
    """Locate the project's :data:`EXCEPTIONS_PATH` for a check target.

    Args:
        target (Path): The path handed to ``tempest lint-layers``.

    Returns:
        Path | None: :data:`EXCEPTIONS_PATH` under :func:`project_root`,
        or ``None`` when it does not exist.
    """
    candidate = project_root(target) / EXCEPTIONS_PATH
    return candidate if candidate.is_file() else None

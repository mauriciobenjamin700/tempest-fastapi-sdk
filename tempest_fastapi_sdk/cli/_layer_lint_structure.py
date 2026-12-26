"""The import, structure, package-init and module-size layer checks."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from tempest_fastapi_sdk.cli._layer_lint_exceptions import _relative
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    EXPORT_LIST,
    MAX_MODULE_LINES,
    PACKAGE_INIT,
    LayerFinding,
    _ParsedModule,
)
from tempest_fastapi_sdk.cli._layer_lint_scan import _is_docstring
from tempest_fastapi_sdk.cli._layer_lint_wiring import _nested_functions


def _dotted_name(path: Path, root: Path) -> str | None:
    """Return the import path of a module relative to the project root.

    Args:
        path (Path): The module file.
        root (Path): The project root.

    Returns:
        str | None: ``src.services.order`` for
        ``src/services/order/__init__.py`` or ``src/services/order.py``;
        ``None`` outside ``root``.
    """
    relative = _relative(path, root)
    if relative is None:
        return None
    parts = list(Path(relative).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts) or None


def _absolute_module(dotted: str, is_package: bool, node: ast.ImportFrom) -> str | None:
    """Resolve the module an ``import from`` names, relative or not.

    Args:
        dotted (str): The importing module's import path.
        is_package (bool): Whether the importing module is an
            ``__init__.py``.
        node (ast.ImportFrom): The import.

    Returns:
        str | None: The absolute import path, or ``None`` when a relative
        import climbs above the project root.
    """
    if node.level == 0:
        return node.module
    base = dotted.split(".")
    if not is_package:
        base = base[:-1]
    climb = node.level - 1
    if climb > len(base):
        return None
    base = base[: len(base) - climb]
    return ".".join([*base, *(node.module.split(".") if node.module else [])])


@dataclass
class _ExportIndex:
    """The names each project module binds at top level, resolved lazily.

    Attributes:
        modules (dict[str, _ParsedModule]): Import path to parsed module.
        memo (dict[str, set[str]]): Names already resolved per module.
    """

    modules: dict[str, _ParsedModule]
    memo: dict[str, set[str]]

    def exports(self, dotted: str, active: frozenset[str] = frozenset()) -> set[str]:
        """Return the names a module binds, following ``import *``.

        Args:
            dotted (str): The module's import path.
            active (frozenset[str]): Modules being resolved up the stack,
                so a star-import cycle ends instead of recursing.

        Returns:
            set[str]: Every top-level name, imported or defined; empty for
            a module outside the project.
        """
        if dotted in self.memo:
            return self.memo[dotted]
        parsed = self.modules.get(dotted)
        if parsed is None or dotted in active:
            return set()
        is_package = parsed.path.name == "__init__.py"
        names: set[str] = set()
        for statement in parsed.tree.body:
            if isinstance(statement, ast.ImportFrom):
                for alias in statement.names:
                    if alias.name != "*":
                        names.add(alias.asname or alias.name)
                        continue
                    source = _absolute_module(dotted, is_package, statement)
                    if source is not None:
                        names.update(
                            name
                            for name in self.exports(source, active | {dotted})
                            if not name.startswith("_")
                        )
            elif isinstance(statement, ast.Import):
                names.update(
                    alias.asname or alias.name.split(".")[0]
                    for alias in statement.names
                )
            else:
                names.update(_bound_names(statement))
        self.memo[dotted] = names
        return names

    def origin(
        self,
        dotted: str,
        name: str,
        active: frozenset[tuple[str, str]] = frozenset(),
    ) -> tuple[str, str] | None:
        """Return the module a name comes from, following the re-exports.

        Args:
            dotted (str): The import path of the module it is read from.
            name (str): The name.
            active (frozenset[tuple[str, str]]): Lookups up the stack, so a
                cycle ends instead of recursing.

        Returns:
            tuple[str, str] | None: The defining module and the name there;
            the module and ``""`` when the name is a module itself; ``None``
            when the project does not bind it.
        """
        step = (dotted, name)
        submodule = f"{dotted}.{name}"
        fallback = (submodule, "") if submodule in self.modules else None
        parsed = self.modules.get(dotted)
        if parsed is None or step in active:
            return fallback
        is_package = parsed.path.name == "__init__.py"
        for statement in reversed(parsed.tree.body):
            if isinstance(statement, ast.ImportFrom):
                source = _absolute_module(dotted, is_package, statement)
                if source is None:
                    continue
                for alias in statement.names:
                    if alias.name == "*":
                        if name.startswith("_") or name not in self.exports(source):
                            continue
                        return self.origin(source, name, active | {step})
                    if (alias.asname or alias.name) == name:
                        if source not in self.modules:
                            return source, alias.name
                        return self.origin(source, alias.name, active | {step})
            elif isinstance(statement, ast.Import):
                for alias in statement.names:
                    if (alias.asname or alias.name.split(".")[0]) == name:
                        return (alias.name if alias.asname else name), ""
            elif name in _bound_names(statement):
                return dotted, name
        return fallback


def _bound_names(statement: ast.stmt) -> set[str]:
    """Return the names a definition or an assignment binds.

    Args:
        statement (ast.stmt): A module-level statement.

    Returns:
        set[str]: The names; empty for any other statement.
    """
    if isinstance(statement, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
        return {statement.name}
    if isinstance(statement, ast.Assign):
        targets = statement.targets
    elif isinstance(statement, ast.AnnAssign):
        targets = [statement.target]
    else:
        return set()
    return {target.id for target in targets if isinstance(target, ast.Name)}


def _check_imports(modules: list[_ParsedModule], root: Path) -> list[LayerFinding]:
    """Apply ``IMP001`` and ``IMP002`` to source and test modules.

    Args:
        modules (list[_ParsedModule]): Every module under the scan roots
            and the project's ``tests/``.
        root (Path): The project root import paths are relative to.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    named = {
        dotted: parsed
        for parsed in modules
        if (dotted := _dotted_name(parsed.path, root)) is not None
    }
    index = _ExportIndex(modules=named, memo={})
    findings: list[LayerFinding] = []
    for dotted, parsed in named.items():
        is_package = parsed.path.name == "__init__.py"
        for node in parsed.tree.body:
            if not isinstance(node, ast.ImportFrom) or node.level or not node.module:
                continue
            module = node.module
            if is_package and module.startswith(f"{dotted}."):
                rest = module[len(dotted) + 1 :]
                findings.append(
                    LayerFinding(
                        path=parsed.path,
                        line=node.lineno,
                        code="IMP001",
                        subject=module,
                        message=(
                            f"`{module}` is a module of this package; import it "
                            f"relatively in __init__.py: `from .{rest} import ...`."
                        ),
                    )
                )
                continue
            if is_package or module not in named:
                continue
            parts = module.split(".")
            for alias in node.names:
                for size in range(2, len(parts)):
                    package = ".".join(parts[:size])
                    if dotted == package or dotted.startswith(f"{package}."):
                        continue
                    if alias.name not in index.exports(package):
                        continue
                    if index.origin(package, alias.name) != index.origin(
                        module, alias.name
                    ):
                        continue
                    findings.append(
                        LayerFinding(
                            path=parsed.path,
                            line=node.lineno,
                            code="IMP002",
                            subject=alias.name,
                            message=(
                                f"`{alias.name}` is re-exported by `{package}`; "
                                f"import it from there: `from {package} import "
                                f"{alias.name}`."
                            ),
                        )
                    )
                    break
    return findings


def _check_structure(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``STR001`` and ``STR002`` to source and test modules.

    Args:
        modules (list[_ParsedModule]): Every module under the scan roots
            and the project's ``tests/``.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        for function, name in _nested_functions(parsed.tree, None, False):
            findings.append(
                LayerFinding(
                    path=parsed.path,
                    line=function.lineno,
                    code="STR001",
                    subject=name,
                    message=(
                        f"`{name}` is defined inside a function; a callback "
                        f"that keeps state becomes a class with `__call__`, and "
                        f"one that binds an argument goes through "
                        f"functools.partial over a module-level function."
                    ),
                )
            )
        for statement in parsed.tree.body:
            if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            name = statement.name
            if not name.startswith("_") or name.startswith("__"):
                continue
            findings.append(
                LayerFinding(
                    path=parsed.path,
                    line=statement.lineno,
                    code="STR002",
                    subject=name,
                    message=(
                        f"module-level `{name}` is a helper with no home; make "
                        f"it a method of the class that uses it or a public "
                        f"function in utils/ (in tests: a fixture or a public "
                        f"helper module)."
                    ),
                )
            )
    return findings


def _binds_export_list(statement: ast.stmt) -> bool:
    """Tell whether a statement only binds :data:`EXPORT_LIST`.

    Args:
        statement (ast.stmt): A module-level statement.

    Returns:
        bool: True for ``__all__ = ...``, ``__all__: list[str] = ...`` and
        ``__all__ += ...``.
    """
    if isinstance(statement, ast.Assign):
        targets = statement.targets
    elif isinstance(statement, ast.AnnAssign | ast.AugAssign):
        targets = [statement.target]
    else:
        return False
    return all(
        isinstance(target, ast.Name) and target.id == EXPORT_LIST for target in targets
    )


def _only_reexports(statement: ast.stmt) -> bool:
    """Tell whether a statement is allowed in an ``__init__.py``.

    An import, a docstring, ``pass`` and the :data:`EXPORT_LIST` binding
    are; so is an ``if`` (``if TYPE_CHECKING:``) or a ``try`` (an
    optional import) whose every branch holds only those.

    Args:
        statement (ast.stmt): A module-level statement.

    Returns:
        bool: True when the statement only re-exports.
    """
    if isinstance(statement, ast.Import | ast.ImportFrom | ast.Pass):
        return True
    if _is_docstring(statement) or _binds_export_list(statement):
        return True
    if isinstance(statement, ast.If):
        branches = [statement.body, statement.orelse]
    elif isinstance(statement, ast.Try):
        branches = [
            statement.body,
            statement.orelse,
            statement.finalbody,
            *(handler.body for handler in statement.handlers),
        ]
    else:
        return False
    return all(_only_reexports(inner) for branch in branches for inner in branch)


def _check_package_inits(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``INIT001`` to the ``__init__.py`` of source and test packages.

    Args:
        modules (list[_ParsedModule]): Every module under the scan roots
            and the project's ``tests/``.

    Returns:
        list[LayerFinding]: One finding per statement that is not a
        re-export, in file and line order.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        if parsed.path.name != PACKAGE_INIT:
            continue
        for statement in parsed.tree.body:
            if _only_reexports(statement):
                continue
            name = (
                statement.name
                if isinstance(
                    statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
                )
                else None
            )
            what = f"`{name or parsed.lines[statement.lineno - 1].strip()}`"
            findings.append(
                LayerFinding(
                    path=parsed.path,
                    line=statement.lineno,
                    code="INIT001",
                    subject=name,
                    message=(
                        f"{what} does work in __init__.py, which only "
                        f"re-exports (`from .x import Y as Y`) and binds "
                        f"`__all__`; move it to a module of the package "
                        f"(router.py, factory.py, runner.py) and re-export it."
                    ),
                )
            )
    return findings


def _check_module_size(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``SIZE001`` to source and test modules.

    Args:
        modules (list[_ParsedModule]): Every module under the scan roots
            and the project's ``tests/``.

    Returns:
        list[LayerFinding]: One finding per module over
        :data:`MAX_MODULE_LINES`, at the first line past the limit.
    """
    return [
        LayerFinding(
            path=parsed.path,
            line=MAX_MODULE_LINES + 1,
            code="SIZE001",
            message=(
                f"{parsed.path.name} has {len(parsed.lines)} lines, over "
                f"{MAX_MODULE_LINES}; split it by responsibility — a service "
                f"into several services, a test file into one file per theme, "
                f"an __init__.py into a subpackage per domain."
            ),
        )
        for parsed in modules
        if len(parsed.lines) > MAX_MODULE_LINES
    ]

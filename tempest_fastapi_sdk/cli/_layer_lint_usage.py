"""``LAY004``, ``REPO003`` and ``REPO004``: how a layer uses the one below it.

Code that works and still goes around the architecture: a router that imports
a repository, a branch for the ``None`` that ``get`` never returns, a page
assembled by hand next to a ``paginate`` that does it.
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path

from tempest_fastapi_sdk.cli._layer_lint_layers import _call_name
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    API_PACKAGE,
    CONTROLLERS_DIR,
    DB_PACKAGE,
    PAGE_COUNT_KEY,
    PAGE_ENVELOPE_KEYS,
    RAISING_LOOKUPS,
    REPOSITORIES_DIR,
    REPOSITORY_SUFFIX,
    ROUTERS_DIR,
    SERVICES_DIR,
    SKIPPED_LAYERS,
    LayerFinding,
    _ParsedModule,
)
from tempest_fastapi_sdk.cli._layer_lint_scan import _sdk_imports
from tempest_fastapi_sdk.cli._layer_lint_structure import _absolute_module, _dotted_name

_LAYER_SEGMENTS: frozenset[str] = frozenset(
    {API_PACKAGE, CONTROLLERS_DIR, REPOSITORIES_DIR, ROUTERS_DIR, SERVICES_DIR}
)

_Function = ast.FunctionDef | ast.AsyncFunctionDef


def _layer_of(module: str, name: str | None, root: Path) -> str | None:
    """Say which layer of the project an imported name belongs to.

    Args:
        module (str): The absolute import path.
        name (str | None): The name imported from it, ``None`` for a plain
            ``import module``.
        root (Path): The project root.

    Returns:
        str | None: The first layer in the path, so that
        ``src.services.api.client`` is a service; ``None`` for a module of
        another package (``tempest_fastapi_sdk.api``) or of no layer
        (``src.utils.api``: only the ``api`` below the source root is one).
    """
    parts = module.split(".")
    if not (root / parts[0]).is_dir():
        return None
    for depth, part in enumerate(parts):
        if part in _LAYER_SEGMENTS and (part != API_PACKAGE or depth == 1):
            return part
    if name is None or (len(parts) > 1 and parts[-1] != DB_PACKAGE):
        return None
    if name in _LAYER_SEGMENTS:
        return name
    is_repository = name.endswith(REPOSITORY_SUFFIX) and parts[-1] == DB_PACKAGE
    return REPOSITORIES_DIR if is_repository else None


def _imported_names(
    parsed: _ParsedModule, dotted: str
) -> Iterator[tuple[ast.stmt, str, str | None]]:
    """List what a module imports, with relative imports resolved.

    Args:
        parsed (_ParsedModule): The module.
        dotted (str): Its import path.

    Yields:
        tuple[ast.stmt, str, str | None]: The statement, the absolute module
        and the name taken from it (``None`` for ``import module``).
    """
    is_package = parsed.path.name == "__init__.py"
    for node in ast.walk(parsed.tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node, alias.name, None
        elif isinstance(node, ast.ImportFrom):
            module = _absolute_module(dotted, is_package, node)
            for alias in node.names if module else ():
                yield node, module or "", alias.name


def _check_skipped_layers(
    layers: dict[str, list[_ParsedModule]], root: Path
) -> list[LayerFinding]:
    """Apply ``LAY004``.

    Args:
        layers (dict[str, list[_ParsedModule]]): The modules of each layer in
            :data:`SKIPPED_LAYERS`.
        root (Path): The project root import paths are relative to.

    Returns:
        list[LayerFinding]: One per imported name of a layer out of reach.
    """
    findings: list[LayerFinding] = []
    for layer, modules in layers.items():
        for parsed in modules:
            dotted = _dotted_name(parsed.path, root)
            if dotted is None:
                continue
            for node, module, name in _imported_names(parsed, dotted):
                target = _layer_of(module, name, root)
                if target not in SKIPPED_LAYERS[layer]:
                    continue
                advice = (
                    "ask a service for it"
                    if target == REPOSITORIES_DIR
                    else "a service does not know who calls it: move what both "
                    "need to schemas/, core/ or utils/"
                )
                findings.append(
                    LayerFinding(
                        path=parsed.path,
                        line=node.lineno,
                        code="LAY004",
                        subject=name or module,
                        message=(
                            f"imports `{name or module}` from {target}/ into "
                            f"{layer}/; {advice}."
                        ),
                    )
                )
    return findings


def _functions(node: ast.AST, owner: str = "") -> Iterator[tuple[_Function, str]]:
    """Yield every function with its dotted name.

    Args:
        node (ast.AST): The node to descend from.
        owner (str): The dotted name of the enclosing definitions.

    Yields:
        tuple[_Function, str]: The function and ``Class.method``.
    """
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            name = f"{owner}.{child.name}" if owner else child.name
            if not isinstance(child, ast.ClassDef):
                yield child, name
            yield from _functions(child, name)
        else:
            yield from _functions(child, owner)


def _own_nodes(function: _Function) -> Iterator[ast.AST]:
    """Walk a function without entering the ones defined inside it.

    Args:
        function (_Function): The function.

    Yields:
        ast.AST: Each node of its own scope.
    """
    pending: list[ast.AST] = [*function.body]
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            pending.extend(ast.iter_child_nodes(node))


def _uses_sdk_repository(modules: list[_ParsedModule]) -> bool:
    """Tell whether the project builds its repositories on the SDK's base.

    ``REPO003`` and ``REPO004`` describe what ``BaseRepository`` does. In a
    project with a base of its own, ``get`` may well return ``None`` and there
    may be no ``paginate`` to point at.

    Args:
        modules (list[_ParsedModule]): Every source module.

    Returns:
        bool: True when some module imports a ``*Repository`` from
        ``tempest_fastapi_sdk``.
    """
    return any(
        name.endswith(REPOSITORY_SUFFIX)
        for parsed in modules
        for name in _sdk_imports(parsed.tree).values()
    )


def _is_repository(expression: ast.expr) -> bool:
    """Tell whether an expression is a repository, going by its name.

    Args:
        expression (ast.expr): What the lookup is called on.

    Returns:
        bool: True for ``self.repository``, ``order_repository``, ``repo``,
        ``self.user_repo`` and ``UserRepository(session)``.
    """
    if isinstance(expression, ast.Call):
        return (_call_name(expression) or "").endswith(REPOSITORY_SUFFIX)
    if isinstance(expression, ast.Attribute):
        name = expression.attr
    elif isinstance(expression, ast.Name):
        name = expression.id
    else:
        return False
    return name.lower().lstrip("_").endswith(("repository", "repo"))


def _raising_lookup(expression: ast.expr | None) -> str | None:
    """Return the lookup an expression awaits, when it raises on a miss.

    Args:
        expression (ast.expr | None): The expression.

    Returns:
        str | None: ``get`` or ``get_by_id`` for ``await <repository>.get(...)``,
        ``None`` for anything else (``get_or_none`` included).
    """
    if isinstance(expression, ast.NamedExpr):
        expression = expression.value
    if not isinstance(expression, ast.Await) or not isinstance(
        expression.value, ast.Call
    ):
        return None
    function = expression.value.func
    if (
        isinstance(function, ast.Attribute)
        and function.attr in RAISING_LOOKUPS
        and _is_repository(function.value)
    ):
        return function.attr
    return None


def _bindings(function: _Function, nodes: Iterable[ast.AST]) -> dict[str, str]:
    """Find the local names that only ever hold the result of a raising lookup.

    Args:
        function (_Function): The function.
        nodes (Iterable[ast.AST]): The nodes of its own scope.

    Returns:
        dict[str, str]: Name to lookup. A parameter, or a name that anything
        else is stored in (``row = None`` before a ``try``, a loop variable),
        is left out: it may be ``None`` when it is tested.
    """
    lookups: dict[str, list[str]] = {}
    stores: Counter[str] = Counter()
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            stores[node.id] += 1
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target: ast.expr = node.targets[0]
        elif isinstance(node, ast.AnnAssign | ast.NamedExpr):
            target = node.target
        else:
            continue
        lookup = _raising_lookup(node.value)
        if isinstance(target, ast.Name) and lookup is not None:
            lookups.setdefault(target.id, []).append(lookup)
    arguments = function.args
    parameters = {
        argument.arg
        for argument in (
            *arguments.posonlyargs,
            *arguments.args,
            *arguments.kwonlyargs,
        )
    }
    return {
        name: found[0]
        for name, found in lookups.items()
        if stores[name] == len(found) and name not in parameters
    }


def _none_tests(nodes: Iterable[ast.AST]) -> Iterator[ast.expr]:
    """Yield the expressions a function tests for ``None`` or truth.

    Args:
        nodes (Iterable[ast.AST]): The nodes of one function.

    Yields:
        ast.expr: ``x`` of ``x is None``, ``x == None``, ``not x``, ``if x``
        and ``x and y``.
    """
    for node in nodes:
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            right = node.comparators[0]
            if isinstance(node.ops[0], ast.Is | ast.IsNot | ast.Eq | ast.NotEq) and (
                isinstance(right, ast.Constant) and right.value is None
            ):
                yield node.left
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            yield node.operand
        elif isinstance(node, ast.If | ast.IfExp | ast.While):
            yield node.test
        elif isinstance(node, ast.BoolOp):
            yield from node.values


def _check_dead_none(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``REPO003``.

    Args:
        modules (list[_ParsedModule]): Every source module.

    Returns:
        list[LayerFinding]: One per test of a value that cannot be ``None``.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        for function, name in _functions(parsed.tree):
            nodes = [*_own_nodes(function)]
            bindings = _bindings(function, nodes)
            reported: set[int] = set()
            for tested in _none_tests(nodes):
                lookup = _raising_lookup(tested)
                if isinstance(tested, ast.Name):
                    lookup = bindings.get(tested.id)
                if lookup is None or tested.lineno in reported:
                    continue
                reported.add(tested.lineno)
                findings.append(
                    LayerFinding(
                        path=parsed.path,
                        line=tested.lineno,
                        code="REPO003",
                        subject=name,
                        message=(
                            f"`{name}` tests the result of `{lookup}(...)` for "
                            f"None, but `{lookup}` raises when there is no row, "
                            f"so this branch never runs; use `get_or_none(...)`, "
                            f"or drop the branch."
                        ),
                    )
                )
    return findings


def _is_copied(value: ast.expr) -> bool:
    """Tell whether a page count comes from another envelope, or is fixed.

    Args:
        value (ast.expr): The value given for ``pages``.

    Returns:
        bool: True for ``page.pages``, ``page["pages"]`` and a literal (the
        empty page), which count nothing by hand.
    """
    if isinstance(value, ast.Constant):
        return True
    if isinstance(value, ast.Attribute):
        return value.attr == PAGE_COUNT_KEY
    return (
        isinstance(value, ast.Subscript)
        and isinstance(value.slice, ast.Constant)
        and value.slice.value == PAGE_COUNT_KEY
    )


def _envelope_count(node: ast.AST) -> ast.expr | None:
    """Return the page count of an envelope built in place.

    Args:
        node (ast.AST): Any node.

    Returns:
        ast.expr | None: The value of ``pages`` when the node is a call or a
        dict that also carries another of :data:`PAGE_ENVELOPE_KEYS`.
    """
    values: dict[str, ast.expr] = {}
    if isinstance(node, ast.Call):
        values = {item.arg: item.value for item in node.keywords if item.arg}
    elif isinstance(node, ast.Dict):
        values = {
            key.value: value
            for key, value in zip(node.keys, node.values, strict=True)
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        }
    if PAGE_COUNT_KEY in values and PAGE_ENVELOPE_KEYS.intersection(values):
        return values[PAGE_COUNT_KEY]
    return None


def _check_manual_pages(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``REPO004``.

    Args:
        modules (list[_ParsedModule]): Every source module.

    Returns:
        list[LayerFinding]: One per ``.offset(...)`` and per envelope whose
        page count is computed.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        for function, name in _functions(parsed.tree):
            for node in _own_nodes(function):
                count = _envelope_count(node)
                if count is not None and not _is_copied(count):
                    what = f"computes `{PAGE_COUNT_KEY}` for a page envelope"
                    line = count.lineno
                elif (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "offset"
                    and node.args
                ):
                    what = "pages a query with `.offset(...)`"
                    line = node.func.end_lineno or node.lineno
                else:
                    continue
                findings.append(
                    LayerFinding(
                        path=parsed.path,
                        line=line,
                        code="REPO004",
                        subject=name,
                        message=(
                            f"`{name}` {what}; let `BaseRepository.paginate` "
                            f"(or `cursor_paginate`) build the page."
                        ),
                    )
                )
    return findings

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

from tempest_fastapi_sdk.cli._layer_lint_layers import _annotation_names, _call_name
from tempest_fastapi_sdk.cli._layer_lint_repositories import _Repositories
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    API_PACKAGE,
    CONTROLLERS_DIR,
    DB_PACKAGE,
    PAGE_COUNT_KEY,
    PAGE_DIVISIONS,
    PAGE_POSITION_KEYS,
    PAGE_QUERY_METHODS,
    PAGE_TOTAL_KEY,
    QUERY_TYPE,
    RAISING_LOOKUPS,
    REPOSITORIES_DIR,
    REPOSITORY_ALIASES,
    REPOSITORY_SUFFIX,
    ROUTERS_DIR,
    SERVICES_DIR,
    SKIPPED_LAYERS,
    SOURCE_ROOTS,
    LayerFinding,
    _ParsedModule,
)
from tempest_fastapi_sdk.cli._layer_lint_scan import _sdk_imports
from tempest_fastapi_sdk.cli._layer_lint_structure import _absolute_module, _dotted_name

_LAYER_SEGMENTS: frozenset[str] = frozenset(
    {API_PACKAGE, CONTROLLERS_DIR, REPOSITORIES_DIR, ROUTERS_DIR, SERVICES_DIR}
)

_Function = ast.FunctionDef | ast.AsyncFunctionDef


def _is_layer(parts: list[str], depth: int, root: Path) -> bool:
    """Tell whether a segment of an import path is a layer, not a homonym.

    ``src.hardware.controllers`` holds the controllers of a motor. A package
    is taken for a layer below the source root, or next to another layer.

    Args:
        parts (list[str]): The import path, in segments.
        depth (int): The position of the segment.
        root (Path): The project root.

    Returns:
        bool: True for a layer of :data:`_LAYER_SEGMENTS`. ``api`` is one only
        right below the source root, ``repositories`` anywhere.
    """
    part = parts[depth]
    if part not in _LAYER_SEGMENTS:
        return False
    if part == API_PACKAGE:
        return depth == 1
    owner = parts[:depth]
    if owner and owner[-1] in {API_PACKAGE, DB_PACKAGE}:
        owner = owner[:-1]
    if (
        part == REPOSITORIES_DIR
        or not owner
        or owner in [[name] for name in SOURCE_ROOTS]
    ):
        return True
    home = root.joinpath(*owner)
    return any(
        (home / other).is_dir()
        for other in (
            CONTROLLERS_DIR,
            REPOSITORIES_DIR,
            ROUTERS_DIR,
            SERVICES_DIR,
            f"{API_PACKAGE}/{ROUTERS_DIR}",
            f"{DB_PACKAGE}/{REPOSITORIES_DIR}",
        )
        if home / other != root.joinpath(*parts[: depth + 1])
    )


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
        if _is_layer(parts, depth, root):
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
            own = dotted.split(".")
            if layer in own and not _is_layer(own, own.index(layer), root):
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
    return name.lower().endswith(REPOSITORY_ALIASES)


def _raising_lookup(
    expression: ast.expr | None, parsed: _ParsedModule, known: _Repositories
) -> str | None:
    """Return the lookup an expression awaits, when it raises on a miss.

    Args:
        expression (ast.expr | None): The expression.
        parsed (_ParsedModule): The module it is in.
        known (_Repositories): The project's repositories.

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
        and known.raises(parsed, function.value, function.attr)
    ):
        return function.attr
    return None


def _bindings(
    function: _Function,
    nodes: Iterable[ast.AST],
    parsed: _ParsedModule,
    known: _Repositories,
) -> dict[str, str]:
    """Find the local names that only ever hold the result of a raising lookup.

    Args:
        function (_Function): The function.
        nodes (Iterable[ast.AST]): The nodes of its own scope.
        parsed (_ParsedModule): The module it is in.
        known (_Repositories): The project's repositories.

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
        lookup = _raising_lookup(node.value, parsed, known)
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
    known = _Repositories(modules)
    for parsed in modules:
        for function, name in _functions(parsed.tree):
            nodes = [*_own_nodes(function)]
            bindings = _bindings(function, nodes, parsed, known)
            reported: set[int] = set()
            for tested in _none_tests(nodes):
                lookup = _raising_lookup(tested, parsed, known)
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


def _assignments(nodes: Iterable[ast.AST]) -> dict[str, list[ast.expr]]:
    """Collect what each local name is assigned.

    Args:
        nodes (Iterable[ast.AST]): The nodes of one function.

    Returns:
        dict[str, list[ast.expr]]: The values by name, in no order.
    """
    values: dict[str, list[ast.expr]] = {}
    for node in nodes:
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign | ast.NamedExpr):
            targets = [node.target]
        value = getattr(node, "value", None)
        for target in targets:
            if isinstance(target, ast.Name) and isinstance(value, ast.expr):
                values.setdefault(target.id, []).append(value)
    return values


def _resolve(value: ast.expr, assigned: dict[str, list[ast.expr]]) -> ast.expr:
    """Replace a name by what it was assigned, when that happened once.

    Args:
        value (ast.expr): The expression.
        assigned (dict[str, list[ast.expr]]): What :func:`_assignments` found.

    Returns:
        ast.expr: The assigned value, or the expression itself.
    """
    if isinstance(value, ast.Name) and len(assigned.get(value.id, ())) == 1:
        return assigned[value.id][0]
    return value


def _comes_from_elsewhere(total: ast.expr) -> bool:
    """Tell whether a total was not counted by the project's database.

    Args:
        total (ast.expr): The value given for ``total``.

    Returns:
        bool: True for ``data["total"]`` and ``data.get("total")``, the answer
        of another API, and for ``len(rows)``, a list ranked in memory.
        ``paginate`` builds neither page.
    """
    if isinstance(total, ast.Subscript):
        return isinstance(total.slice, ast.Constant)
    if not isinstance(total, ast.Call):
        return False
    if _call_name(total) == "int" and len(total.args) == 1:
        return _comes_from_elsewhere(total.args[0])
    if isinstance(total.func, ast.Attribute):
        return (
            total.func.attr == "get"
            and bool(total.args)
            and isinstance(total.args[0], ast.Constant)
        )
    return _call_name(total) == "len"


def _ranked_totals(
    nodes: Iterable[ast.AST], functions: dict[str, _Function]
) -> set[str]:
    """Find the totals another function of the module took from a list.

    Args:
        nodes (Iterable[ast.AST]): The nodes of one function.
        functions (dict[str, _Function]): The module's functions by bare name.

    Returns:
        set[str]: ``total`` of ``rows, total = await self.search(...)`` when
        every tuple ``search`` returns has ``len(...)`` there.
    """
    found: set[str] = set()
    for node in nodes:
        if not isinstance(node, ast.Assign) or not isinstance(
            node.targets[0], ast.Tuple
        ):
            continue
        value = node.value.value if isinstance(node.value, ast.Await) else node.value
        name = _call_name(value) if isinstance(value, ast.Call) else None
        called = functions.get(name or "")
        if called is None:
            continue
        returned = [
            item.value.elts
            for item in _own_nodes(called)
            if isinstance(item, ast.Return) and isinstance(item.value, ast.Tuple)
        ]
        for position, target in enumerate(node.targets[0].elts):
            if (
                isinstance(target, ast.Name)
                and returned
                and all(
                    len(items) > position and _comes_from_elsewhere(items[position])
                    for items in returned
                )
            ):
                found.add(target.id)
    return found


def _is_computed(count: ast.expr, sources: list[ast.expr]) -> bool:
    """Tell whether a page count is worked out here, not copied.

    Args:
        count (ast.expr): The value given for ``pages``.
        sources (list[ast.expr]): The values given for the total and the size.

    Returns:
        bool: True for a division, and for a call that receives the total or
        the size (``page_count(total, page_size)``).
    """
    given = {
        ast.dump(source) for source in sources if not isinstance(source, ast.Constant)
    }
    for node in ast.walk(count):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div | ast.FloorDiv):
            return True
        if isinstance(node, ast.Call) and (
            _call_name(node) in PAGE_DIVISIONS
            or any(ast.dump(argument) in given for argument in node.args)
            or any(ast.dump(item.value) in given for item in node.keywords)
        ):
            return True
    return False


def _computed_count(
    node: ast.AST, assigned: dict[str, list[ast.expr]], ranked: set[str]
) -> ast.expr | None:
    """Return the page count of an envelope built, and counted, in place.

    Args:
        node (ast.AST): Any node.
        assigned (dict[str, list[ast.expr]]): The local names and their values.
        ranked (set[str]): What :func:`_ranked_totals` found.

    Returns:
        ast.expr | None: The value of ``pages`` when the node is a call or a
        dict that also carries :data:`PAGE_TOTAL_KEY` and one of
        :data:`PAGE_POSITION_KEYS`, and the count is computed from them.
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
    count = values.get(PAGE_COUNT_KEY)
    total = values.get(PAGE_TOTAL_KEY)
    if count is None or total is None or not PAGE_POSITION_KEYS.intersection(values):
        return None
    if isinstance(total, ast.Name) and total.id in ranked:
        return None
    if _comes_from_elsewhere(_resolve(total, assigned)):
        return None
    sources = [total, *(values[key] for key in PAGE_POSITION_KEYS & values.keys())]
    return count if _is_computed(_resolve(count, assigned), sources) else None


def _chain(expression: ast.expr) -> tuple[set[str], list[ast.Call], str | None]:
    """Read a chain of calls, ``select(X).order_by(Y).offset(Z)``.

    Args:
        expression (ast.expr): Its outermost expression.

    Returns:
        tuple[set[str], list[ast.Call], str | None]: The names called, the
        calls, and the variable the chain starts from.
    """
    names: set[str] = set()
    calls: list[ast.Call] = []
    current = expression
    while isinstance(current, ast.Call):
        calls.append(current)
        name = _call_name(current)
        if name is not None:
            names.add(name)
        if not isinstance(current.func, ast.Attribute):
            return names, calls, None
        current = current.func.value
    return names, calls, current.id if isinstance(current, ast.Name) else None


def _paged_queries(
    function: _Function, nodes: list[ast.AST], assigned: dict[str, list[ast.expr]]
) -> set[ast.Call]:
    """Find each ``.offset(...)`` a function applies to a SQL query.

    Args:
        function (_Function): The function.
        nodes (list[ast.AST]): The nodes of its own scope.
        assigned (dict[str, list[ast.expr]]): The local names and their values.

    Returns:
        set[ast.Call]: The calls whose chain has one of
        :data:`PAGE_QUERY_METHODS`, on either side or where its variable was
        assigned, or that start from a parameter annotated as a query. The
        ``.offset(1, 0)`` of a spreadsheet cell has none of them.
    """
    arguments = function.args
    queries = {
        argument.arg
        for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
        if QUERY_TYPE in _annotation_names(argument.annotation)
    }
    found: set[ast.Call] = set()
    for node in nodes:
        if not isinstance(node, ast.Call):
            continue
        names, calls, start = _chain(node)
        for value in assigned.get(start or "", ()):
            names |= _chain(value)[0]
        if start in queries or PAGE_QUERY_METHODS & names:
            found.update(
                call
                for call in calls
                if isinstance(call.func, ast.Attribute)
                and call.func.attr == "offset"
                and (call.args or call.keywords)
            )
    return found


def _check_manual_pages(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``REPO004``.

    Args:
        modules (list[_ParsedModule]): Every source module.

    Returns:
        list[LayerFinding]: One per ``.offset(...)`` of a query and per
        envelope whose page count is computed.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        functions = {item.name: item for item, _ in _functions(parsed.tree)}
        for function, name in _functions(parsed.tree):
            nodes = [*_own_nodes(function)]
            assigned = _assignments(nodes)
            ranked = _ranked_totals(nodes, functions)
            paged = _paged_queries(function, nodes, assigned)
            for node in nodes:
                count = _computed_count(node, assigned, ranked)
                if count is not None:
                    what = f"computes `{PAGE_COUNT_KEY}` for a page envelope"
                    line = count.lineno
                elif isinstance(node, ast.Call) and node in paged:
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

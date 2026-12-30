"""The layer-shape, injection (``DI*``) and router-wiring layer checks."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

from tempest_fastapi_sdk.cli._layer_lint_layers import (
    _annotation_names,
    _call_name,
    _module_has_segment,
    _route_decorator,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    API_PREFIX,
    API_ROUTER_BUILDER,
    LAYER_CLASS_SUFFIXES,
    LAYER_FILE_SUFFIXES,
    LAYER_MODULE_FACTORIES,
    LAYER_MODULE_NAMES,
    REPOSITORIES_DIR,
    REPOSITORY_SUFFIX,
    ROUTE_DECORATORS,
    ROUTE_DOC_KEYWORDS,
    ROUTER_CLASS,
    SELF_ASSEMBLY_METHOD,
    SERVICES_DIR,
    SESSION_TYPE,
    LayerFinding,
    _ParsedModule,
)
from tempest_fastapi_sdk.cli._layer_lint_scan import (
    _base_name,
    _is_docstring,
    _parse,
    _python_files,
)


def _check_layer_shape(
    layers: dict[str, list[Path]],
) -> list[LayerFinding]:
    """Apply ``LAY001`` to ``LAY003`` and ``LAY005`` to the layer directories.

    Args:
        layers (dict[str, list[Path]]): Each :data:`LAYER_DIRS` name to
            the directories of that name found under the scan roots.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    findings: list[LayerFinding] = []
    for name, directories in layers.items():
        for directory in directories:
            for path in _python_files([directory]):
                if path.name == "__init__.py":
                    continue
                bare = path.stem.removesuffix(LAYER_FILE_SUFFIXES[name])
                if bare and bare != path.stem:
                    findings.append(
                        LayerFinding(
                            path=path,
                            line=1,
                            code="LAY003",
                            message=(
                                f"{path.name} repeats the layer its directory "
                                f"already names; rename it to "
                                f"{bare}.py — the class "
                                f"inside keeps its suffix."
                            ),
                        )
                    )
                if path.parent == directory:
                    findings.append(
                        LayerFinding(
                            path=path,
                            line=1,
                            code="LAY002",
                            message=(
                                f"{name}/{path.name} sits at the root of the "
                                f"layer; move it to {name}/<context>/{path.name} "
                                f"(a subpackage per domain context, re-exported "
                                f"by {name}/__init__.py)."
                            ),
                        )
                    )
                parsed = _parse(path)
                if parsed is None:
                    continue
                if name == SERVICES_DIR:
                    findings.extend(_non_layer_classes(parsed, name))
                else:
                    findings.extend(_extra_members(parsed, name))
                findings.extend(_unexpected_statements(parsed, name))
                findings.extend(_module_constants(parsed, name))
    return findings


def _module_constants(parsed: _ParsedModule, layer: str) -> Iterator[LayerFinding]:
    """Yield ``LAY005`` for each name a layer module binds to a value.

    Args:
        parsed (_ParsedModule): A module of a layer directory.
        layer (str): The layer directory name, for the message.

    Yields:
        LayerFinding: One finding per bound name, in line order.
    """
    for statement in parsed.tree.body:
        targets: list[ast.expr]
        if isinstance(statement, ast.Assign):
            targets = statement.targets
        elif isinstance(statement, ast.AnnAssign | ast.AugAssign):
            targets = [statement.target]
        elif isinstance(statement, ast.TypeAlias):
            targets = [statement.name]
        else:
            continue
        value = statement.value
        if (
            isinstance(value, ast.Call)
            and _base_name(value.func) in LAYER_MODULE_FACTORIES
        ):
            continue
        for target in targets:
            for node in ast.walk(target):
                if (
                    not isinstance(node, ast.Name)
                    or not isinstance(node.ctx, ast.Store)
                    or node.id in LAYER_MODULE_NAMES
                ):
                    continue
                yield LayerFinding(
                    path=parsed.path,
                    line=statement.lineno,
                    code="LAY005",
                    subject=node.id,
                    message=(
                        f"`{node.id}` is bound at module level in {layer}/; a "
                        f"layer module holds its class, `logger` and `__all__` "
                        f"— move a constant to core/constants/ and a type "
                        f"alias to core/types/."
                    ),
                )


def _is_type_checking_guard(statement: ast.stmt) -> bool:
    """Tell whether an ``if`` statement is an ``if TYPE_CHECKING:`` guard.

    Args:
        statement (ast.stmt): A module-level statement.

    Returns:
        bool: ``True`` for ``if TYPE_CHECKING:`` and
        ``if typing.TYPE_CHECKING:``.
    """
    if not isinstance(statement, ast.If):
        return False
    test = statement.test
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    return (
        isinstance(test, ast.Attribute)
        and test.attr == "TYPE_CHECKING"
        and isinstance(test.value, ast.Name)
        and test.value.id == "typing"
    )


def _unexpected_statements(parsed: _ParsedModule, layer: str) -> Iterator[LayerFinding]:
    """Yield ``LAY001`` for top-level statements a layer module should not run.

    Permitted statements are the module docstring, imports, ``if
    TYPE_CHECKING:``, class definitions, and the functions/assignments
    already inspected by ``LAY001``/``SVC002``/``LAY005``.

    Args:
        parsed (_ParsedModule): A module of a layer directory.
        layer (str): The layer directory name, for the message.

    Yields:
        LayerFinding: One finding per unexpected top-level statement.
    """
    allowed = (
        ast.Import,
        ast.ImportFrom,
        ast.ClassDef,
        ast.FunctionDef,
        ast.AsyncFunctionDef,
        ast.Assign,
        ast.AnnAssign,
        ast.AugAssign,
        ast.TypeAlias,
    )
    for index, statement in enumerate(parsed.tree.body):
        if index == 0 and _is_docstring(statement):
            continue
        if isinstance(statement, allowed) or _is_type_checking_guard(statement):
            continue
        snippet = parsed.lines[statement.lineno - 1].strip()
        yield LayerFinding(
            path=parsed.path,
            line=statement.lineno,
            code="LAY001",
            subject=type(statement).__name__,
            message=(
                f"unexpected top-level statement `{snippet}` in {layer}/; a "
                f"layer module holds only its docstring, imports, layer "
                f"class, `logger` and `__all__`."
            ),
        )


def _non_layer_classes(parsed: _ParsedModule, layer: str) -> Iterator[LayerFinding]:
    """Yield ``LAY001`` for classes whose name lacks the layer suffix.

    Args:
        parsed (_ParsedModule): A module of a layer directory.
        layer (str): The layer directory name.

    Yields:
        LayerFinding: One finding per class without the layer suffix.
    """
    suffix = LAYER_CLASS_SUFFIXES[layer]
    for node in parsed.tree.body:
        if not isinstance(node, ast.ClassDef) or node.name.endswith(suffix):
            continue
        yield LayerFinding(
            path=parsed.path,
            line=node.lineno,
            code="LAY001",
            subject=node.name,
            message=(
                f"`{node.name}` does not end with `{suffix}`; a module in "
                f"{layer}/ holds its {suffix} class only — move helper types "
                f"to core/types/ or schemas/."
            ),
        )


def _extra_members(parsed: _ParsedModule, layer: str) -> Iterator[LayerFinding]:
    """Yield ``LAY001`` for extra classes, non-layer classes and functions.

    Args:
        parsed (_ParsedModule): A module of a layer directory.
        layer (str): The layer directory name, for the message.

    Yields:
        LayerFinding: One finding per violation.
    """
    suffix = LAYER_CLASS_SUFFIXES[layer]
    classes = [node for node in parsed.tree.body if isinstance(node, ast.ClassDef)]
    if classes and not classes[0].name.endswith(suffix):
        first = classes[0]
        yield LayerFinding(
            path=parsed.path,
            line=first.lineno,
            code="LAY001",
            subject=first.name,
            message=(
                f"`{first.name}` does not end with `{suffix}`; a module in "
                f"{layer}/ holds its {suffix} class only — move helper types "
                f"to core/types/ or schemas/."
            ),
        )
    for extra in classes[1:]:
        yield LayerFinding(
            path=parsed.path,
            line=extra.lineno,
            code="LAY001",
            subject=extra.name,
            message=(
                f"`{extra.name}` shares this module with `{classes[0].name}`; "
                f"one class per module in {layer}/ — move it to its own file "
                f"in the same context package."
            ),
        )
    for statement in parsed.tree.body:
        if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if statement.name.startswith("__") and statement.name.endswith("__"):
            continue
        yield LayerFinding(
            path=parsed.path,
            line=statement.lineno,
            code="LAY001",
            subject=statement.name,
            message=(
                f"module-level function `{statement.name}` in {layer}/; make it "
                f"a method of the class that uses it, or move it to utils/."
            ),
        )


def _base_names(module: ast.Module) -> set[str]:
    """Collect every name used as a class base anywhere in a module.

    Args:
        module (ast.Module): The parsed module.

    Returns:
        set[str]: The bare base names.
    """
    return {
        name
        for node in ast.walk(module)
        if isinstance(node, ast.ClassDef)
        for expression in node.bases
        if (name := _base_name(expression)) is not None
    }


def _check_repository_imports(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``REPO002`` to the ``repositories/`` modules.

    Base classes used directly in a ``class Foo(Base):`` header remain
    exempt so a project-wide base repository stays valid; plain imports
    (``import app.db.repositories.orders``) and module imports from the
    ``repositories`` package (``from app.db.repositories import orders``)
    are reported alongside ``from ... import *Repository``.

    Args:
        modules (list[_ParsedModule]): Every module in ``repositories/``.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        if parsed.path.name == "__init__.py":
            continue
        bases = _base_names(parsed.tree)
        for node in ast.walk(parsed.tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if not _module_has_segment(alias.name, REPOSITORIES_DIR):
                        continue
                    findings.append(
                        LayerFinding(
                            path=parsed.path,
                            line=node.lineno,
                            code="REPO002",
                            subject=alias.name,
                            message=(
                                f"imports `{alias.name}` from another repository; a "
                                f"repository reads its own tables (join in the "
                                f"query) and a service combines two repositories."
                            ),
                        )
                    )
                continue
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.level == 0 and not _module_has_segment(
                node.module, REPOSITORIES_DIR
            ):
                continue
            from_package = (
                node.module is not None
                and node.module.split(".")[-1] == REPOSITORIES_DIR
            ) or (node.level > 0 and node.module is None)
            for alias in node.names:
                local = alias.asname or alias.name
                is_repo_class = alias.name.endswith(REPOSITORY_SUFFIX)
                is_repo_module = (
                    from_package and alias.name != "*" and alias.name.islower()
                )
                if not (is_repo_class or is_repo_module) or local in bases:
                    continue
                findings.append(
                    LayerFinding(
                        path=parsed.path,
                        line=node.lineno,
                        code="REPO002",
                        subject=alias.name,
                        message=(
                            f"imports `{alias.name}` from another repository; a "
                            f"repository reads its own tables (join in the "
                            f"query) and a service combines two repositories."
                        ),
                    )
                )
    return findings


def _init_parameters(node: ast.ClassDef) -> list[ast.arg]:
    """Return the annotated parameters of a class ``__init__``, ``self`` aside.

    Args:
        node (ast.ClassDef): The class.

    Returns:
        list[ast.arg]: Every parameter with an annotation; empty when the
        class declares no ``__init__``.
    """
    for statement in node.body:
        if isinstance(statement, ast.FunctionDef) and statement.name == "__init__":
            arguments = statement.args
            positional = [*arguments.posonlyargs, *arguments.args][1:]
            return [
                argument
                for argument in [*positional, *arguments.kwonlyargs]
                if argument.annotation is not None
            ]
    return []


def _check_injection(
    service_modules: list[_ParsedModule], controller_modules: list[_ParsedModule]
) -> list[LayerFinding]:
    """Apply ``DI001`` and ``DI002`` to services and controllers.

    Args:
        service_modules (list[_ParsedModule]): Every module in
            ``services/``.
        controller_modules (list[_ParsedModule]): Every module in
            ``controllers/``.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    findings: list[LayerFinding] = []
    for modules, suffix in (
        (service_modules, "Service"),
        (controller_modules, "Controller"),
    ):
        for parsed in modules:
            for node in parsed.tree.body:
                if not isinstance(node, ast.ClassDef):
                    continue
                for argument in _init_parameters(node):
                    names = set(_annotation_names(argument.annotation))
                    subject = f"{node.name}.{argument.arg}"
                    if SESSION_TYPE in names:
                        findings.append(
                            LayerFinding(
                                path=parsed.path,
                                line=argument.lineno,
                                code="DI001",
                                subject=subject,
                                message=(
                                    f"`{node.name}.__init__` takes the session "
                                    f"(`{argument.arg}`); take the repository "
                                    f"instead and let the provider in "
                                    f"api/dependencies/ build it from the session."
                                ),
                            )
                        )
                    peers = sorted(
                        name
                        for name in names
                        if name.endswith(suffix) and name[:1].isupper()
                    )
                    for peer in peers:
                        findings.append(
                            LayerFinding(
                                path=parsed.path,
                                line=argument.lineno,
                                code="DI002",
                                subject=subject,
                                message=(
                                    f"`{node.name}.__init__` takes `{peer}` "
                                    f"(`{argument.arg}`), a {suffix.lower()} of "
                                    f"the same layer; combine the two one layer "
                                    f"up, or declare the exception with its "
                                    f"reason."
                                ),
                            )
                        )
    return findings


def _check_self_assembly(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``DI003`` to every module of the source root.

    Args:
        modules (list[_ParsedModule]): Every module under the scan roots.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        owners: dict[ast.AST, str] = {
            child: node.name
            for node in ast.walk(parsed.tree)
            if isinstance(node, ast.ClassDef)
            for child in node.body
        }
        for node in ast.walk(parsed.tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if node.name != SELF_ASSEMBLY_METHOD:
                continue
            owner = owners.get(node)
            findings.append(
                LayerFinding(
                    path=parsed.path,
                    line=node.lineno,
                    code="DI003",
                    subject=f"{owner}.{node.name}" if owner else node.name,
                    message=(
                        f"`{SELF_ASSEMBLY_METHOD}` assembles the graph inside "
                        f"the class; build it in a provider of api/dependencies/ "
                        f"for a request, or in a `build_*` function of the "
                        f"composition root outside one."
                    ),
                )
            )
    return findings


def _nested_functions(
    node: ast.AST, owner: str | None, inside_function: bool
) -> Iterator[tuple[ast.FunctionDef | ast.AsyncFunctionDef, str]]:
    """Yield each function defined inside another function, with its path.

    Args:
        node (ast.AST): The node to descend from.
        owner (str | None): The dotted name of the enclosing definitions.
        inside_function (bool): Whether ``node`` sits in a function body.

    Yields:
        tuple[ast.FunctionDef | ast.AsyncFunctionDef, str]: The nested
        function and its dotted name (``outer.inner``).
    """
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            name = f"{owner}.{child.name}" if owner else child.name
            is_function = not isinstance(child, ast.ClassDef)
            if not isinstance(child, ast.ClassDef) and inside_function:
                yield child, name
            yield from _nested_functions(child, name, inside_function or is_function)
        else:
            yield from _nested_functions(child, owner, inside_function)


def _calls_with_function(
    node: ast.AST, function: str | None = None
) -> Iterator[tuple[ast.Call, str | None]]:
    """Yield every call under ``node`` with the function it sits in.

    Args:
        node (ast.AST): The node to descend from.
        function (str | None): The innermost enclosing function name.

    Yields:
        tuple[ast.Call, str | None]: The call and its enclosing function
        name, ``None`` at module or class level.
    """
    for child in ast.iter_child_nodes(node):
        inner = (
            child.name
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef)
            else function
        )
        if isinstance(child, ast.Call):
            yield child, function
        yield from _calls_with_function(child, inner)


def _assigned_names(module: ast.Module) -> dict[ast.AST, str]:
    """Map each value assigned to a plain name to that name.

    Args:
        module (ast.Module): The parsed module.

    Returns:
        dict[ast.AST, str]: Value node to target name, for ``x = ...`` and
        ``x: T = ...``.
    """
    names: dict[ast.AST, str] = {}
    for node in ast.walk(module):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                names[node.value] = target.id
        elif (
            isinstance(node, ast.AnnAssign)
            and node.value is not None
            and isinstance(node.target, ast.Name)
        ):
            names[node.value] = node.target.id
    return names


def _check_router_count(
    modules: list[_ParsedModule], classes: frozenset[str]
) -> list[LayerFinding]:
    """Apply ``RTR003`` to the ``routers/`` modules.

    Args:
        modules (list[_ParsedModule]): Every module in ``routers/``.
        classes (frozenset[str]): The router class names, from
            :func:`~tempest_fastapi_sdk.cli.openapi_depends.router_classes`.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        names = _assigned_names(parsed.tree)
        routers = sorted(
            (
                node
                for node, _function in _calls_with_function(parsed.tree)
                if _call_name(node) in classes
            ),
            key=lambda node: (node.lineno, node.col_offset),
        )
        for extra in routers[1:]:
            name = names.get(extra)
            findings.append(
                LayerFinding(
                    path=parsed.path,
                    line=extra.lineno,
                    code="RTR003",
                    subject=name,
                    message=(
                        "a second router in this module"
                        f"{f' (`{name}`)' if name else ''}; one router per file "
                        f"in routers/ — move it to its own module."
                    ),
                )
            )
    return findings


def _api_prefix(call: ast.Call) -> str | None:
    """Return the ``prefix=`` of a call when it is :data:`API_PREFIX` or below.

    Args:
        call (ast.Call): The call.

    Returns:
        str | None: The literal prefix, or ``None`` for any other value.
    """
    for keyword in call.keywords:
        if keyword.arg != "prefix":
            continue
        value = keyword.value
        if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
            return None
        prefix = value.value.rstrip("/")
        if prefix == API_PREFIX or prefix.startswith(f"{API_PREFIX}/"):
            return value.value
    return None


def _check_api_prefix(
    modules: list[_ParsedModule], classes: frozenset[str]
) -> list[LayerFinding]:
    """Apply ``RTR004`` to every module of the source root.

    Args:
        modules (list[_ParsedModule]): Every module under the scan roots.
        classes (frozenset[str]): The router class names, from
            :func:`~tempest_fastapi_sdk.cli.openapi_depends.router_classes`.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    findings: list[LayerFinding] = []
    callees: set[str] = {*classes, "include_router"}
    for parsed in modules:
        for call, function in _calls_with_function(parsed.tree):
            if _call_name(call) not in callees:
                continue
            if function == API_ROUTER_BUILDER:
                continue
            prefix = _api_prefix(call)
            if prefix is None:
                continue
            findings.append(
                LayerFinding(
                    path=parsed.path,
                    line=call.lineno,
                    code="RTR004",
                    subject=function,
                    message=(
                        f"prefix `{prefix}` set outside {API_ROUTER_BUILDER}(); "
                        f"mount the domain routers under `{API_PREFIX}` once, in "
                        f"routers/api.py, and give each router only its own "
                        f"prefix."
                    ),
                )
            )
    return findings


_ROUTE_REGISTRATION_METHODS: frozenset[str] = ROUTE_DECORATORS | frozenset(
    {"websocket", "add_api_route", "add_route", "add_api_websocket_route"}
)
"""Method calls on a router that register an endpoint of its own."""


def _scope_node(tree: ast.Module, function: str | None) -> ast.AST:
    """Return the AST node for the enclosing function or the module.

    Args:
        tree (ast.Module): The parsed router module.
        function (str | None): Enclosing function name, or ``None`` at
            module level.

    Returns:
        ast.AST: The function node when found, otherwise ``tree``.
    """
    if function is None:
        return tree
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == function
        ):
            return node
    return tree


def _is_pure_aggregator(
    tree: ast.Module, function: str | None, name: str | None
) -> bool:
    """Return whether ``name`` only calls ``include_router`` in its scope.

    Pure aggregators stay plain ``fastapi.APIRouter`` so FastAPI 0.168.5+
    keeps ``_IncludedRouter``'s match reuse (``type(...) is APIRouter``).
    Walks the whole scope node rather than ``_calls_with_function``, which
    attributes a nested route's ``@router.get(...)`` decorator to the inner
    handler instead of the enclosing builder function.

    Args:
        tree (ast.Module): The parsed router module.
        function (str | None): Enclosing function name, or ``None`` at
            module level.
        name (str | None): The variable the router is assigned to.

    Returns:
        bool: ``True`` when ``name`` receives at least one
        ``include_router(...)`` call and no route registration call.
    """
    if name is None:
        return False
    scope = _scope_node(tree, function)
    included = False
    for node in ast.walk(scope):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if (
            not isinstance(func, ast.Attribute)
            or not isinstance(func.value, ast.Name)
            or func.value.id != name
        ):
            continue
        if func.attr == "include_router":
            included = True
        elif func.attr in _ROUTE_REGISTRATION_METHODS:
            return False
    return included


def _check_plain_routers(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``RTR005`` to the ``routers/`` modules.

    Args:
        modules (list[_ParsedModule]): Every module in ``routers/``.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        names = _assigned_names(parsed.tree)
        for call, function in _calls_with_function(parsed.tree):
            if _call_name(call) != ROUTER_CLASS or function == API_ROUTER_BUILDER:
                continue
            name = names.get(call)
            if _is_pure_aggregator(parsed.tree, function, name):
                continue
            findings.append(
                LayerFinding(
                    path=parsed.path,
                    line=call.lineno,
                    code="RTR005",
                    subject=name,
                    message=(
                        f"{ROUTER_CLASS}(...) builds this router"
                        f"{f' (`{name}`)' if name else ''}; build it with "
                        f"`TempestAPIRouter` from tempest_fastapi_sdk, which "
                        f"turns each handler's `@raises(...)` into its "
                        f"`responses=` (a plain {ROUTER_CLASS} ignores the tag)."
                    ),
                )
            )
    return sorted(findings, key=lambda finding: (str(finding.path), finding.line))


def _check_route_docs(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``RTR006`` to the ``routers/`` modules.

    Args:
        modules (list[_ParsedModule]): Every module in ``routers/``.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        for function in ast.walk(parsed.tree):
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            decorator = _route_decorator(function)
            if decorator is None:
                continue
            for keyword in decorator.keywords:
                if keyword.arg not in ROUTE_DOC_KEYWORDS:
                    continue
                findings.append(
                    LayerFinding(
                        path=parsed.path,
                        line=keyword.value.lineno,
                        code="RTR006",
                        subject=function.name,
                        message=(
                            f"route `{function.name}` passes `{keyword.arg}=` "
                            f"in its decorator; keep the OpenAPI text in an "
                            f"`EndpointDoc` constant of api/docs/<router>.py "
                            f"(`from tempest_fastapi_sdk.api import "
                            f"EndpointDoc`) "
                            f"and spread it into the decorator "
                            f"(`**docs.{function.name.upper()}`)."
                        ),
                    )
                )
    return sorted(findings, key=lambda finding: (str(finding.path), finding.line))

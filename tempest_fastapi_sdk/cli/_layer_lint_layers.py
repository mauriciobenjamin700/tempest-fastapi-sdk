"""The ``SVC*``, ``REPO*``, ``ENUM*`` and per-module ``RTR*`` layer checks."""

from __future__ import annotations

import ast
from collections.abc import Iterator

from tempest_fastapi_sdk.cli._layer_lint_rules import (
    BASE_REPOSITORY_METHODS,
    CONSTRUCTED_SUFFIXES,
    ENUM_NAME_SUFFIX,
    MODELS_DIR,
    NO_BASE_SERVICE_MARKER,
    ROUTE_DECORATORS,
    ROUTER_BUILDS_MARKER,
    SCHEMAS_SEGMENT,
    STR_ENUM_BASE,
    LayerFinding,
    _ParsedModule,
)
from tempest_fastapi_sdk.cli._layer_lint_scan import (
    _accepted_services,
    _base_name,
    _has_marker,
    _is_docstring,
    _public_classes,
    _redundant_init,
    _sdk_imports,
)


def _check_services(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``SVC001`` to ``SVC003`` to the ``services/`` modules.

    Args:
        modules (list[_ParsedModule]): Every module in ``services/``.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    accepted = _accepted_services(modules)
    findings: list[LayerFinding] = []
    for parsed in modules:
        classes = _public_classes(parsed.tree)
        for node in classes:
            opted_out = _has_marker(parsed, node)
            if node.name not in accepted and not opted_out:
                findings.append(
                    LayerFinding(
                        path=parsed.path,
                        line=node.lineno,
                        code="SVC001",
                        subject=node.name,
                        message=(
                            f"`{node.name}` does not inherit BaseService; subclass "
                            f"`BaseService[Repository, ResponseSchema]` and drop "
                            f"what it reimplements. A service with no repository "
                            f"opts out with `{NO_BASE_SERVICE_MARKER}` on the "
                            f"class line; a type that is not a service belongs "
                            f"in schemas/ or core/."
                        ),
                    )
                )
            init = None if opted_out else _redundant_init(node)
            if init is not None:
                findings.append(
                    LayerFinding(
                        path=parsed.path,
                        line=init.lineno,
                        code="SVC003",
                        subject=f"{node.name}.__init__",
                        message=(
                            f"`{node.name}.__init__` only stores the repository, "
                            f"which BaseService already does; delete it."
                        ),
                    )
                )
        for extra in classes[1:]:
            findings.append(
                LayerFinding(
                    path=parsed.path,
                    line=extra.lineno,
                    code="SVC002",
                    subject=extra.name,
                    message=(
                        f"`{extra.name}` shares this module with "
                        f"`{classes[0].name}`; one public class per module in "
                        f"services/ — move it to its own file."
                    ),
                )
            )
        for statement in parsed.tree.body:
            if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if statement.name.startswith("__") and statement.name.endswith("__"):
                continue
            findings.append(
                LayerFinding(
                    path=parsed.path,
                    line=statement.lineno,
                    code="SVC002",
                    subject=statement.name,
                    message=(
                        f"module-level function `{statement.name}` in services/; "
                        f"move it to utils/, or make it a method of the service "
                        f"that uses it."
                    ),
                )
            )
    return findings


def _forwarded_base_method(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> str | None:
    """Return the ``BaseRepository`` method a repository method only wraps.

    Args:
        function (ast.FunctionDef | ast.AsyncFunctionDef): The method.

    Returns:
        str | None: The base method name when the body, docstring aside,
        is a single ``return [await] self.<base method>(...)``; ``None``
        otherwise.
    """
    body = [line for line in function.body if not _is_docstring(line)]
    if len(body) != 1 or not isinstance(body[0], ast.Return):
        return None
    value = body[0].value
    if isinstance(value, ast.Await):
        value = value.value
    if not isinstance(value, ast.Call) or not isinstance(value.func, ast.Attribute):
        return None
    receiver = value.func.value
    if not isinstance(receiver, ast.Name) or receiver.id != "self":
        return None
    if value.func.attr not in BASE_REPOSITORY_METHODS:
        return None
    return value.func.attr


def _check_repositories(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``REPO001`` to the ``repositories/`` modules.

    Args:
        modules (list[_ParsedModule]): Every module in ``repositories/``.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        for node in parsed.tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            own = {
                statement.name
                for statement in node.body
                if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef)
            }
            for statement in node.body:
                if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                if statement.name in BASE_REPOSITORY_METHODS:
                    continue
                target = _forwarded_base_method(statement)
                if target is None or target in own:
                    continue
                findings.append(
                    LayerFinding(
                        path=parsed.path,
                        line=statement.lineno,
                        code="REPO001",
                        subject=f"{node.name}.{statement.name}",
                        message=(
                            f"`{node.name}.{statement.name}` only forwards to "
                            f"BaseRepository.{target}; delete it and call "
                            f"`repository.{target}(...)` with those arguments at "
                            f"the call site."
                        ),
                    )
                )
    return findings


def _check_enums(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``ENUM001`` to every module of the source root.

    A class is a string enum when a base resolves to ``BaseStrEnum`` —
    under any alias it was imported with — or to a project class that
    already is one; the set is grown to a fixed point so file order does
    not matter. Only public classes are reported: a private intermediate
    base names no database type.

    Args:
        modules (list[_ParsedModule]): Every module under the scan roots.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    classes: list[tuple[_ParsedModule, ast.ClassDef, list[str]]] = []
    str_enums: set[str] = set()
    for parsed in modules:
        sdk_names = _sdk_imports(parsed.tree)
        for node in parsed.tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            bases = [
                name
                for expression in node.bases
                if (name := _base_name(expression)) is not None
            ]
            if any(sdk_names.get(base, base) == STR_ENUM_BASE for base in bases):
                str_enums.add(node.name)
            classes.append((parsed, node, bases))
    changed = True
    while changed:
        changed = False
        for _parsed, node, bases in classes:
            if node.name not in str_enums and any(base in str_enums for base in bases):
                str_enums.add(node.name)
                changed = True
    findings: list[LayerFinding] = []
    for parsed, node, _bases in classes:
        if node.name.startswith("_") or node.name not in str_enums:
            continue
        if node.name.endswith(ENUM_NAME_SUFFIX):
            continue
        expected = f"{node.name}{ENUM_NAME_SUFFIX}"
        findings.append(
            LayerFinding(
                path=parsed.path,
                line=node.lineno,
                code="ENUM001",
                subject=node.name,
                message=(
                    f"`{node.name}` inherits BaseStrEnum; rename it to "
                    f"`{expected}`. The database type name does not change "
                    f"(enum_type_name drops one trailing `Enum`), so no "
                    f"migration is needed."
                ),
            )
        )
    return findings


def _call_name(call: ast.Call) -> str | None:
    """Return the bare name a call's callee refers to.

    Args:
        call (ast.Call): The call.

    Returns:
        str | None: ``Name`` for ``Name(...)`` and ``attr`` for
        ``module.attr(...)``; ``None`` for anything else.
    """
    function = call.func
    if isinstance(function, ast.Name):
        return function.id
    if isinstance(function, ast.Attribute):
        return function.attr
    return None


def _is_constructed_class(name: str) -> bool:
    """Tell whether a callee name is a controller or service class.

    Args:
        name (str): The bare callee name.

    Returns:
        bool: True for a name that starts upper case and ends in a suffix
        of :data:`CONSTRUCTED_SUFFIXES`. ``get_product_service`` is a
        provider, not a class, and is left alone.
    """
    return name[:1].isupper() and name.endswith(CONSTRUCTED_SUFFIXES)


def _spans_marker(parsed: _ParsedModule, node: ast.expr, marker: str) -> bool:
    """Tell whether any source line an expression spans holds ``marker``.

    Args:
        parsed (_ParsedModule): The module the expression is in.
        node (ast.expr): The expression.
        marker (str): The opt-out comment.

    Returns:
        bool: True when a line from the expression's first line to its
        last holds the marker.
    """
    last = node.end_lineno or node.lineno
    return any(marker in line for line in parsed.lines[node.lineno - 1 : last])


def _check_router_constructions(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``RTR001`` to the ``routers/`` modules.

    Args:
        modules (list[_ParsedModule]): Every module in ``routers/``.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        for node in ast.walk(parsed.tree):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node)
            if name is None or not _is_constructed_class(name):
                continue
            if _spans_marker(parsed, node, ROUTER_BUILDS_MARKER):
                continue
            provider = "controllers" if name.endswith("Controller") else "services"
            findings.append(
                LayerFinding(
                    path=parsed.path,
                    line=node.lineno,
                    code="RTR001",
                    subject=name,
                    message=(
                        f"`{name}(...)` is built inside a router; move the "
                        f"construction to a provider in "
                        f"api/dependencies/{provider}.py and receive it in the "
                        f"route as `Depends(get_...)`. A call that has to stay "
                        f"opts out with `{ROUTER_BUILDS_MARKER}` on its line."
                    ),
                )
            )
    return findings


def _module_has_segment(module: str | None, segment: str) -> bool:
    """Tell whether a dotted module path has ``segment`` as one of its parts.

    Args:
        module (str | None): ``ImportFrom.module`` (``None`` for
            ``from . import x``).
        segment (str): The part to look for.

    Returns:
        bool: True when a dot-separated part equals ``segment``.
    """
    return module is not None and segment in module.split(".")


def _model_names(parsed: _ParsedModule, project_models: set[str]) -> set[str]:
    """Resolve which names of a router module refer to ORM models.

    Args:
        parsed (_ParsedModule): The router module.
        project_models (set[str]): Public classes defined in the
            project's ``models/`` directories.

    Returns:
        set[str]: Local names imported from a module with a ``models``
        segment, plus every project model name this module does not
        import from a ``schemas`` module.
    """
    from_models: set[str] = set()
    from_schemas: set[str] = set()
    for node in ast.walk(parsed.tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        for alias in node.names:
            local = alias.asname or alias.name
            if _module_has_segment(node.module, MODELS_DIR):
                from_models.add(local)
            elif _module_has_segment(node.module, SCHEMAS_SEGMENT):
                from_schemas.add(local)
    return from_models | (project_models - from_schemas)


def _annotation_names(expression: ast.expr | None) -> Iterator[str]:
    """Yield every class name an annotation mentions, at any depth.

    Descends into subscripts (``list[X]``, ``Annotated[X, ...]``), unions
    written with ``|``, the tuple of a multi-argument subscript and
    string annotations, which are parsed.

    Args:
        expression (ast.expr | None): The annotation.

    Yields:
        str: The bare name of each ``Name`` and ``Attribute`` node.
    """
    if expression is None:
        return
    if isinstance(expression, ast.Constant) and isinstance(expression.value, str):
        try:
            parsed = ast.parse(expression.value, mode="eval")
        except SyntaxError:
            return
        yield from _annotation_names(parsed.body)
    elif isinstance(expression, ast.Name):
        yield expression.id
    elif isinstance(expression, ast.Attribute):
        yield expression.attr
    elif isinstance(expression, ast.Subscript):
        yield from _annotation_names(expression.value)
        yield from _annotation_names(expression.slice)
    elif isinstance(expression, ast.BinOp):
        yield from _annotation_names(expression.left)
        yield from _annotation_names(expression.right)
    elif isinstance(expression, ast.Tuple | ast.List):
        for element in expression.elts:
            yield from _annotation_names(element)


def _route_decorator(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> ast.Call | None:
    """Return the ``@<router>.<method>(...)`` decorator of a route function.

    Args:
        function (ast.FunctionDef | ast.AsyncFunctionDef): The function.

    Returns:
        ast.Call | None: The first decorator call whose attribute is in
        :data:`ROUTE_DECORATORS`; ``None`` when the function is no route.
    """
    for decorator in function.decorator_list:
        if (
            isinstance(decorator, ast.Call)
            and isinstance(decorator.func, ast.Attribute)
            and decorator.func.attr in ROUTE_DECORATORS
        ):
            return decorator
    return None


def _check_router_returns(
    modules: list[_ParsedModule], project_models: set[str]
) -> list[LayerFinding]:
    """Apply ``RTR002`` to the ``routers/`` modules.

    Args:
        modules (list[_ParsedModule]): Every module in ``routers/``.
        project_models (set[str]): Public classes defined in the
            project's ``models/`` directories.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        models = _model_names(parsed, project_models)
        if not models:
            continue
        for function in ast.walk(parsed.tree):
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            decorator = _route_decorator(function)
            if decorator is None:
                continue
            sources: list[tuple[str, ast.expr | None]] = [
                ("return annotation", function.returns),
                *(
                    ("response_model=", keyword.value)
                    for keyword in decorator.keywords
                    if keyword.arg == "response_model"
                ),
            ]
            reported: set[str] = set()
            for where, expression in sources:
                for name in _annotation_names(expression):
                    if name not in models or name in reported:
                        continue
                    reported.add(name)
                    findings.append(
                        LayerFinding(
                            path=parsed.path,
                            line=function.lineno,
                            code="RTR002",
                            subject=function.name,
                            message=(
                                f"route `{function.name}` returns the ORM model "
                                f"`{name}` ({where}); return the response schema "
                                f"the repository maps it to (`map_to_response`) "
                                f"and annotate the route with that schema."
                            ),
                        )
                    )
    return findings

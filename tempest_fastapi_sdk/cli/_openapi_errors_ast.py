"""Class, receiver and route resolution helpers of ``openapi-errors``."""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator

from tempest_fastapi_sdk.cli._openapi_errors_model import (
    _CONFIGURED_KWARGS,
    _EXCEPTION_MODULE_RE,
    DELEGATION_ATTRS,
    HTTP_METHODS,
    SDK_EXCEPTIONS,
    ClassInfo,
    RouteInfo,
    _annotation_name,
)


def _configured_in_init(node: ast.ClassDef) -> dict[str, set[str]]:
    """Collect the exception classes a class hands to its base constructor.

    Args:
        node (ast.ClassDef): The class to inspect.

    Returns:
        dict[str, set[str]]: Kwarg name to the exception class names passed
        to it, over every call inside ``__init__``. Reads
        ``super().__init__(...)`` and an explicit
        ``BaseRepository.__init__(self, ...)`` alike, since only the
        keyword matters.
    """
    configured: dict[str, set[str]] = {}
    for stmt in node.body:
        if not isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if stmt.name != "__init__":
            continue
        for child in ast.walk(stmt):
            if not isinstance(child, ast.Call):
                continue
            for keyword in child.keywords:
                if keyword.arg is None or keyword.arg not in _CONFIGURED_KWARGS:
                    continue
                name = _annotation_name(keyword.value)
                if name is not None:
                    configured.setdefault(keyword.arg, set()).add(name)
    return configured


def _class_attr_types(node: ast.ClassDef) -> dict[str, str]:
    """Collect the annotated attribute types of a class.

    Four shapes are read, because the layered services in scope use all
    four: a class-body annotation (``service: UserService``), an
    annotated assignment in ``__init__`` (``self.service: UserService =
    service``), a plain assignment from an annotated parameter
    (``self.service = service`` with ``service: UserService``), and — for
    the names in :data:`DELEGATION_ATTRS` only — an ``__init__``
    parameter that is never assigned at all, because the SDK base stores
    it under the same name::

        class CoinPackController(BaseController[...]):
            def __init__(self, service: CoinPackService) -> None:
                super().__init__(service)

    Without that last shape the controller looks attribute-less, and the
    chain from a route down to the repository's configured exceptions
    breaks at its first link.

    Args:
        node (ast.ClassDef): The class to inspect.

    Returns:
        dict[str, str]: Attribute name to annotated class name.
    """
    types: dict[str, str] = {}
    for stmt in node.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            annotated = _annotation_name(stmt.annotation)
            if annotated is not None:
                types[stmt.target.id] = annotated
        if not isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if stmt.name != "__init__":
            continue
        params: dict[str, str] = {}
        args = stmt.args
        for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]:
            annotated = _annotation_name(arg.annotation)
            if annotated is not None:
                params[arg.arg] = annotated
        for child in ast.walk(stmt):
            if isinstance(child, ast.AnnAssign):
                target = child.target
                if isinstance(target, ast.Attribute) and _is_self(target.value):
                    annotated = _annotation_name(child.annotation)
                    if annotated is not None:
                        types[target.attr] = annotated
            elif isinstance(child, ast.Assign) and isinstance(child.value, ast.Name):
                source = params.get(child.value.id)
                if source is None:
                    continue
                for assigned in child.targets:
                    if isinstance(assigned, ast.Attribute) and _is_self(assigned.value):
                        types[assigned.attr] = source
        for attr in DELEGATION_ATTRS:
            annotated = params.get(attr)
            if annotated is not None:
                types.setdefault(attr, annotated)
    return types


def _is_self(node: ast.expr) -> bool:
    """Return whether an expression is the bare name ``self``.

    Args:
        node (ast.expr): The expression to test.

    Returns:
        bool: True for ``self``, False otherwise.
    """
    return isinstance(node, ast.Name) and node.id == "self"


def _base_names(node: ast.ClassDef) -> list[str]:
    """Return the resolvable base class names of a class.

    Args:
        node (ast.ClassDef): The class to inspect.

    Returns:
        list[str]: Base names in declaration order, skipping bases too
        dynamic to resolve. A subscripted generic contributes the
        generic's own name.
    """
    names: list[str] = []
    for base in node.bases:
        name = _annotation_name(base)
        if name is not None:
            names.append(name)
    return names


GENERIC_DELEGATES: dict[str, dict[int, str]] = {
    "BaseService": {0: "repository"},
    "BaseController": {0: "service"},
}
"""Where an SDK base's generic parameters name the object it delegates to.

``BaseService[RepositoryT, ResponseT]`` stores its first parameter as
``self.repository``; ``BaseController[ServiceT, ResponseT]`` stores its first as
``self.service``. A concrete class that overrides nothing has **no** ``__init__``
to read::

    class CategoryService(BaseService[CategoryRepository, CategoryResponseSchema]):
        \"\"\"Business logic for categories.\"\"\"

Its subscript is then the only statement of what it delegates to, and without
reading it the chain from a route to the repository breaks at exactly the classes
that are pure pass-throughs — the common case the layering encourages.
"""


def _generic_delegates(node: ast.ClassDef) -> dict[str, str]:
    """Map delegation attributes declared through a base's generic parameters.

    Args:
        node (ast.ClassDef): The class to inspect.

    Returns:
        dict[str, str]: Attribute name to class name, for every base listed in
        :data:`GENERIC_DELEGATES`. Empty when the class subscripts no known
        base.
    """
    delegates: dict[str, str] = {}
    for base in node.bases:
        if not isinstance(base, ast.Subscript):
            continue
        base_name = _annotation_name(base.value)
        positions = GENERIC_DELEGATES.get(base_name or "")
        if positions is None:
            continue
        arguments = (
            base.slice.elts if isinstance(base.slice, ast.Tuple) else [base.slice]
        )
        for index, attr in positions.items():
            if index >= len(arguments):
                continue
            argument = _annotation_name(arguments[index])
            if argument is not None:
                delegates[attr] = argument
    return delegates


def _iter_classes(tree: ast.Module) -> Iterator[ClassInfo]:
    """Yield a :class:`ClassInfo` for every class in a module.

    Args:
        tree (ast.Module): The parsed module.

    Yields:
        ClassInfo: One entry per class definition.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            attr_types = _generic_delegates(node)
            attr_types.update(_class_attr_types(node))
            yield ClassInfo(
                name=node.name,
                bases=_base_names(node),
                attr_types=attr_types,
                configured_exceptions=_configured_in_init(node),
            )


def _method_owners(tree: ast.Module) -> dict[int, str]:
    """Map each method's ``def`` node to the class that defines it.

    Args:
        tree (ast.Module): The parsed module.

    Returns:
        dict[int, str]: ``id(node)`` of every function defined directly in
        a class body, to that class's name. Nested functions inside a
        method are deliberately absent — they have no ``self``.
    """
    owners: dict[int, str] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        for stmt in node.body:
            if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
                owners[id(stmt)] = node.name
    return owners


def _receiver_type(
    node: ast.Call,
    owner: str | None,
    attr_types: dict[str, str],
    local_types: dict[str, str],
) -> str | None:
    """Return the class a call's receiver resolves to.

    Args:
        node (ast.Call): The call whose receiver is inspected.
        owner (str | None): Class the calling function belongs to.
        attr_types (dict[str, str]): ``owner``'s annotated attributes.
        local_types (dict[str, str]): Annotated parameters of the calling
            function — how a route handler's ``controller:
            UserController`` becomes resolvable.

    Returns:
        str | None: The receiver's class name, or ``None`` when the call
        has no receiver (``f()``) or the receiver cannot be typed.
    """
    func = node.func
    if not isinstance(func, ast.Attribute):
        return None
    receiver = func.value
    if _is_self(receiver) or _is_super_call(receiver):
        return owner
    if isinstance(receiver, ast.Name):
        return local_types.get(receiver.id)
    if isinstance(receiver, ast.Attribute) and _is_self(receiver.value):
        return attr_types.get(receiver.attr)
    return None


def _is_super_call(node: ast.expr) -> bool:
    """Return whether an expression is a ``super()`` call.

    ``super().delete(id)`` is the shape that made every delete route
    inherit another domain's exceptions: the receiver is not ``self``, so
    the call fell through to bare-name resolution.

    Args:
        node (ast.expr): The expression to test.

    Returns:
        bool: True for ``super()`` and ``super(C, self)``.
    """
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "super"
    )


def _called_name(node: ast.Call) -> str | None:
    """Return the callee name of a call expression.

    Args:
        node (ast.Call): The call to inspect.

    Returns:
        str | None: ``f`` for ``f()``, and the trailing attribute for
        ``self.service.f()``. ``None`` when the callee is an expression
        (a subscript, a lambda, …).
    """
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _exception_args(node: ast.Call) -> set[str]:
    """Return the class names passed positionally to a call.

    Args:
        node (ast.Call): An ``error_responses(...)`` or ``raises(...)``
            call.

    Returns:
        set[str]: The positional argument names. Starred arguments
        (``error_responses(*ALL)``) cannot be resolved statically and are
        skipped — such a route reports no declaration rather than a wrong
        one.
    """
    names: set[str] = set()
    for arg in node.args:
        if isinstance(arg, ast.Name):
            names.add(arg.id)
        elif isinstance(arg, ast.Attribute):
            names.add(arg.attr)
    return names


def _declared_in(node: ast.AST) -> tuple[set[str], bool]:
    """Collect declared exceptions from any nested declaration call.

    Walks ``node`` looking for ``error_responses(...)`` / ``raises(...)``
    calls, so ``responses={**error_responses(A, B), 418: {...}}`` is
    handled as naturally as the plain form.

    Args:
        node (ast.AST): A decorator expression.

    Returns:
        tuple[set[str], bool]: The declared names, and whether a
        declaration call was present at all.
    """
    names: set[str] = set()
    found = False
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        callee = _called_name(child)
        if callee in {"error_responses", "raises"}:
            found = True
            names |= _exception_args(child)
    return names, found


def declaration_calls(node: ast.AST) -> list[ast.Call]:
    """Return every ``error_responses(...)`` / ``raises(...)`` call in ``node``.

    Args:
        node (ast.AST): A decorator expression, or a whole function.

    Returns:
        list[ast.Call]: The declaration calls, in ``ast.walk`` order.
    """
    return [
        child
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
        and _called_name(child) in {"error_responses", "raises"}
    ]


def _declared_lines(node: ast.AST) -> dict[str, int]:
    """Map each bare name a declaration call receives to its line.

    Args:
        node (ast.AST): A decorator expression.

    Returns:
        dict[str, int]: ``Name`` argument to the line it is written on.
        Dotted arguments (``exceptions.X``) are left out: their binding is
        the module, which the ``undefined`` check does not judge.
    """
    lines: dict[str, int] = {}
    for call in declaration_calls(node):
        for arg in call.args:
            if isinstance(arg, ast.Name):
                lines.setdefault(arg.id, arg.lineno)
    return lines


def _declaration_anchors(
    node: ast.AST,
) -> tuple[tuple[int, int] | None, tuple[int, int] | None, bool]:
    """Locate the existing declaration calls inside a decorator.

    Args:
        node (ast.AST): A decorator expression.

    Returns:
        tuple[tuple[int, int] | None, tuple[int, int] | None, bool]: The
        end position of an ``error_responses(...)`` call, the end position
        of a ``raises(...)`` call, and whether the one that was found has
        no positional arguments yet. Positions are ``(line, col)`` of the
        closing parenthesis, which is where a writer appends.
    """
    er: tuple[int, int] | None = None
    ra: tuple[int, int] | None = None
    empty = False
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        callee = _called_name(child)
        if callee not in {"error_responses", "raises"}:
            continue
        end = (child.end_lineno or 0, child.end_col_offset or 0)
        if callee == "error_responses":
            er = end
        else:
            ra = end
        empty = not child.args
    return er, ra, empty


def _route_of(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> RouteInfo | None:
    """Build the :class:`RouteInfo` for a handler, if it is one.

    A function counts as a route handler when one of its decorators is a
    call on an attribute named after an HTTP method
    (``@router.post(...)``, ``@app.get(...)``). That covers every FastAPI
    routing style without importing the module.

    Args:
        node (ast.FunctionDef | ast.AsyncFunctionDef): The function.

    Returns:
        RouteInfo | None: The route decoration, or ``None`` when the
        function is not a handler.
    """
    route: RouteInfo | None = None
    declared: set[str] = set()
    declared_at: dict[str, int] = {}
    has_declaration = False
    error_responses_end: tuple[int, int] | None = None
    raises_end: tuple[int, int] | None = None
    declares_empty = False
    for decorator in node.decorator_list:
        if (
            isinstance(decorator, ast.Call)
            and isinstance(decorator.func, ast.Attribute)
            and decorator.func.attr in HTTP_METHODS
        ):
            path = "?"
            if decorator.args and isinstance(decorator.args[0], ast.Constant):
                value = decorator.args[0].value
                if isinstance(value, str):
                    path = value
            route = RouteInfo(
                method=decorator.func.attr.upper(),
                path=path,
                decorator_end=(
                    decorator.end_lineno or 0,
                    decorator.end_col_offset or 0,
                ),
                router=decorator.func.value,
            )
        names, found = _declared_in(decorator)
        declared |= names
        for name, line in _declared_lines(decorator).items():
            declared_at.setdefault(name, line)
        has_declaration = has_declaration or found
        er, ra, empty = _declaration_anchors(decorator)
        if er is not None:
            error_responses_end = er
            declares_empty = empty
        if ra is not None:
            raises_end = ra
            declares_empty = empty
    if route is None:
        return None
    route.declared = declared
    route.declared_at = declared_at
    route.has_declaration = has_declaration
    route.error_responses_end = error_responses_end
    route.raises_end = raises_end
    route.declares_empty_call = declares_empty
    return route


def _exception_class_names(trees: Iterable[ast.Module]) -> set[str]:
    """Collect the names of every exception class the project defines.

    Three sources, unioned:

    1. :data:`SDK_EXCEPTIONS` — the SDK classes a project subclasses or
       raises directly.
    2. Every ``ClassDef`` reachable transitively from a known exception,
       so a deep hierarchy (``AppException`` -> ``DomainException`` ->
       ``UserNotFoundException``) is captured regardless of file order.
    3. Names imported from a module whose dotted path ends in
       ``exception(s)`` / ``error(s)`` (:data:`_EXCEPTION_MODULE_RE`),
       matching the ``core/exceptions.py`` convention. This keeps the
       analyzer useful when ``--path`` points at a single file whose
       exception classes are defined elsewhere.

    Knowing this set is what lets the analyzer ignore ``raise
    ValueError`` and ``raise StopIteration`` without maintaining a
    denylist of builtins.

    Args:
        trees (Iterable[ast.Module]): The parsed project modules.

    Returns:
        set[str]: Every known exception class name.
    """
    modules = list(trees)
    bases: dict[str, set[str]] = {}
    imported: set[str] = set()
    for tree in modules:
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.module and _EXCEPTION_MODULE_RE.search(node.module):
                    imported.update(alias.asname or alias.name for alias in node.names)
                continue
            if not isinstance(node, ast.ClassDef):
                continue
            names = {
                base.id if isinstance(base, ast.Name) else base.attr
                for base in node.bases
                if isinstance(base, ast.Name | ast.Attribute)
            }
            bases.setdefault(node.name, set()).update(names)
    known = set(SDK_EXCEPTIONS) | imported
    changed = True
    while changed:
        changed = False
        for name, parents in bases.items():
            if name in known:
                continue
            if parents & known or any(p.endswith("Exception") for p in parents):
                known.add(name)
                changed = True
    return known

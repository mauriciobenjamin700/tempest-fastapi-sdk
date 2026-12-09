"""The call graph ``openapi-errors`` walks to reach raised exceptions."""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from tempest_fastapi_sdk.cli._openapi_errors_ast import (
    _called_name,
    _declared_in,
    _iter_classes,
    _method_owners,
    _receiver_type,
    _route_of,
)
from tempest_fastapi_sdk.cli._openapi_errors_model import (
    CONFIGURED_RAISERS,
    CONFLICT_FALLBACK_KWARG,
    DELEGATION_ATTRS,
    ClassInfo,
    FunctionInfo,
    _annotation_name,
    _docstring_raises,
    _raised_name,
)
from tempest_fastapi_sdk.cli.openapi_depends import (
    SDK_DEPENDENCY_FACTORIES,
    RouterIndex,
    build_router_index,
    dependency_aliases,
    dependency_targets,
    sdk_dependency_instances,
    unwrap_annotated,
)


def _add_dependency_edges(
    info: FunctionInfo,
    node: ast.AST | None,
    annotated_type: str | None = None,
) -> None:
    """Turn the ``Depends`` / ``Security`` inside ``node`` into call edges.

    FastAPI calls each dependency before the handler, so whatever it
    raises reaches the client exactly as a raise in the body does.

    * ``Depends(get_x)`` — a bare edge to ``get_x`` (providers are
      module-level functions) and a typed edge to ``get_x.__init__``, which
      is the constructor when the dependency is a class.
    * ``Depends(deps.get_x)`` — an attribute edge, resolved by name.
    * ``Depends(make_x(...))`` — the factory's body, nested dependency
      included, is the edge; an SDK factory listed in
      :data:`~tempest_fastapi_sdk.cli.openapi_depends.SDK_DEPENDENCY_FACTORIES`
      contributes its exceptions directly, its body being outside the tree.
      A class called here contributes its ``__call__``.
    * ``Depends()`` — the annotated type's constructor.

    Args:
        info (FunctionInfo): The function the dependencies run for.
        node (ast.AST | None): A default value, ``Annotated`` metadata or a
            ``dependencies=`` list.
        annotated_type (str | None): The parameter's type, the callable of
            a bare ``Depends()``.
    """
    for target in dependency_targets(node):
        if target is None:
            if annotated_type is not None:
                info.typed_calls.add((annotated_type, "__init__"))
            continue
        if isinstance(target, ast.Call):
            factory = _called_name(target)
            if factory in SDK_DEPENDENCY_FACTORIES:
                info.raised |= SDK_DEPENDENCY_FACTORIES[factory]
                continue
            if isinstance(target.func, ast.Name):
                info.typed_calls.add((target.func.id, "__call__"))
            target = target.func
        if isinstance(target, ast.Name):
            info.calls.add(target.id)
            info.typed_calls.add((target.id, "__init__"))
        elif isinstance(target, ast.Attribute):
            info.attr_calls.add(target.attr)


def _parameter_defaults(
    args: ast.arguments,
) -> Iterator[tuple[ast.arg, ast.expr | None]]:
    """Pair every parameter with its default value.

    Args:
        args (ast.arguments): A function's parameters.

    Yields:
        tuple[ast.arg, ast.expr | None]: Each parameter and its default,
        ``None`` when it has none.
    """
    positional = [*args.posonlyargs, *args.args]
    padding: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults))
    yield from zip(positional, [*padding, *args.defaults], strict=True)
    yield from zip(args.kwonlyargs, args.kw_defaults, strict=True)


def _iter_functions(
    tree: ast.Module,
    path: Path,
    aliases: dict[str, ast.expr] | None = None,
) -> Iterator[FunctionInfo]:
    """Yield a :class:`FunctionInfo` for every function in a module.

    Args:
        tree (ast.Module): The parsed module.
        path (Path): The file the module came from, for reporting.
        aliases (dict[str, ast.expr] | None): Module-level
            ``XDep = Annotated[T, Depends(f)]`` aliases of the whole
            project, so a parameter annotated ``XDep`` resolves to ``T``
            and depends on ``f``.

    Yields:
        FunctionInfo: One entry per (possibly nested) function
        definition, with its raises / docstring / call data filled in.

    Notes:
        The guards named by a ``@requires(...)`` decorator become
        call-graph edges too. A guard denies by raising an
        ``AppException``, so its exceptions are as reachable from the
        route as those of any function the body calls — and the ``ast``
        walk would otherwise see only the ``requires`` call itself, not
        the names passed to it. Imported inside the loop because
        :mod:`tempest_fastapi_sdk.cli.permissions` imports this module.

        Only the function **body** is walked for calls. Walking the whole
        node swept in the route decorator, so ``@router.delete(...)``
        registered a call to ``delete`` — which then matched every
        unrelated ``delete`` in the project by name. That is why a
        coin-pack route was reported as raising
        ``CategoryInUseException``: the only ``delete`` in the tree was
        the category repository's. ``get`` and ``post`` collide the same
        way wherever a project happens to define methods with those
        names.
    """
    from tempest_fastapi_sdk.cli.permissions import guard_names

    known_aliases = aliases or {}
    owners = _method_owners(tree)
    attrs_by_class = {info.name: info.attr_types for info in _iter_classes(tree)}

    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        owner = owners.get(id(node))
        attr_types = attrs_by_class.get(owner or "", {})
        local_types: dict[str, str] = {}
        dependencies: list[tuple[ast.expr | None, list[ast.expr], str | None]] = []
        for arg, default in _parameter_defaults(node.args):
            annotation = arg.annotation
            if isinstance(annotation, ast.Name) and annotation.id in known_aliases:
                annotation = known_aliases[annotation.id]
            annotated = _annotation_name(annotation)
            if annotated is not None:
                local_types[arg.arg] = annotated
            _, metadata = unwrap_annotated(annotation)
            dependencies.append((default, metadata, annotated))
        info = FunctionInfo(
            name=node.name,
            file=path,
            lineno=node.lineno,
            documented=_docstring_raises(node),
            route=_route_of(node),
            calls=set(guard_names(node)),
            owner=owner,
        )
        for default, metadata, annotated in dependencies:
            _add_dependency_edges(info, default, annotated)
            for item in metadata:
                _add_dependency_edges(info, item, annotated)
        for decorator in node.decorator_list:
            if isinstance(decorator, ast.Call):
                for keyword in decorator.keywords:
                    if keyword.arg == "dependencies":
                        _add_dependency_edges(info, keyword.value)
        for statement in node.body:
            for child in ast.walk(statement):
                if isinstance(child, ast.Raise):
                    name = _raised_name(child)
                    if name is not None:
                        info.raised.add(name)
                elif isinstance(child, ast.Call):
                    callee = _called_name(child)
                    if callee is None:
                        continue
                    receiver = _receiver_type(child, owner, attr_types, local_types)
                    if receiver is not None:
                        info.typed_calls.add((receiver, callee))
                    elif isinstance(child.func, ast.Attribute):
                        info.attr_calls.add(callee)
                    else:
                        info.calls.add(callee)
        yield info


@dataclass(slots=True)
class CallGraph:
    """The indexes needed to walk calls, built once per analysis run.

    Attributes:
        functions (list[FunctionInfo]): Every analyzed function.
        by_name (dict[str, list[FunctionInfo]]): Functions grouped by
            unqualified name, for edges whose receiver could not be typed.
        by_qualname (dict[tuple[str, str], list[FunctionInfo]]): Methods
            indexed by ``(class, method)``, for typed edges.
        bases (dict[str, list[str]]): Class name to base class names, used
            to walk a hierarchy when the receiver's own class does not
            define the method.
        classes (dict[str, ClassInfo]): Every analyzed class by name, for
            the annotated attributes and configured exceptions needed to
            attribute a raise that happens inside an inherited method.
    """

    functions: list[FunctionInfo] = field(default_factory=list)
    by_name: dict[str, list[FunctionInfo]] = field(default_factory=dict)
    by_qualname: dict[tuple[str, str], list[FunctionInfo]] = field(default_factory=dict)
    bases: dict[str, list[str]] = field(default_factory=dict)
    classes: dict[str, ClassInfo] = field(default_factory=dict)


def build_call_graph(parsed: Iterable[tuple[Path, ast.Module]]) -> CallGraph:
    """Index every function and class in the parsed modules.

    Shared by the route analyzer and the permission checker so both
    resolve a call the same way — a guard's reachable exceptions are
    computed with the same edges as a route's.

    Besides the functions it defines, a module contributes one synthetic
    module-level function per name bound to an SDK dependency factory
    (``require_token = make_token_dependency(...)``), raising what that
    factory's dependency raises, so ``Depends(require_token)`` has a target.
    Every route then receives the dependencies and router-level
    ``responses=`` of the router it hangs on (:func:`_attach_router_sites`).

    Args:
        parsed (Iterable[tuple[Path, ast.Module]]): The parsed modules,
            paired with the file each came from.

    Returns:
        CallGraph: The populated indexes.
    """
    modules = list(parsed)
    aliases = dependency_aliases(tree for _, tree in modules)
    graph = CallGraph()
    for file, tree in modules:
        graph.functions.extend(_iter_functions(tree, file, aliases))
        for name, lineno, factory in sdk_dependency_instances(tree):
            graph.functions.append(
                FunctionInfo(
                    name=name,
                    file=file,
                    lineno=lineno,
                    raised=set(SDK_DEPENDENCY_FACTORIES[factory]),
                )
            )
        for class_info in _iter_classes(tree):
            graph.bases.setdefault(class_info.name, class_info.bases)
            graph.classes.setdefault(class_info.name, class_info)
    for info in graph.functions:
        graph.by_name.setdefault(info.name, []).append(info)
        if info.owner is not None:
            graph.by_qualname.setdefault((info.owner, info.name), []).append(info)
    _attach_router_sites(graph.functions, build_router_index(modules))
    return graph


def _attach_router_sites(functions: Iterable[FunctionInfo], index: RouterIndex) -> None:
    """Give each route the dependencies and responses of its router.

    Args:
        functions (Iterable[FunctionInfo]): The analyzed functions; only
            route handlers whose decorator receiver resolves to a router
            variable are touched.
        index (RouterIndex): The router constructions and include edges.
    """
    for info in functions:
        route = info.route
        if route is None or route.router is None:
            continue
        key = index.resolve(info.file, route.router)
        if key is None:
            continue
        for site in index.sites_for(key):
            _add_dependency_edges(info, site.dependencies)
            if site.responses is not None:
                route.router_declared |= _declared_in(site.responses)[0]


def _typed_targets(
    receiver: str,
    method: str,
    by_qualname: dict[tuple[str, str], list[FunctionInfo]],
    bases: dict[str, list[str]],
) -> list[FunctionInfo]:
    """Resolve ``receiver.method`` inside ``receiver``'s own hierarchy.

    Args:
        receiver (str): The receiver's class name.
        method (str): The called method name.
        by_qualname (dict[tuple[str, str], list[FunctionInfo]]): Methods
            indexed by ``(class, method)``.
        bases (dict[str, list[str]]): Class name to base class names.

    Returns:
        list[FunctionInfo]: The methods found, walking bases breadth-first
        and stopping at the first class that defines the name — the
        textual stand-in for an MRO. Empty when no analyzed class in the
        hierarchy defines it, which is the normal answer for a method
        inherited from the SDK: the implementation lives outside the
        scanned tree and cannot raise a project exception.
    """
    queue: list[str] = [receiver]
    seen: set[str] = {receiver}
    while queue:
        current = queue.pop(0)
        found = by_qualname.get((current, method))
        if found:
            return found
        for base in bases.get(current, ()):
            if base not in seen:
                seen.add(base)
                queue.append(base)
    return []


def _configured_for(class_info: ClassInfo, method: str) -> set[str]:
    """Return the configured exceptions ``method`` raises on one class.

    Args:
        class_info (ClassInfo): The class whose constructor configuration is
            read.
        method (str): The inherited method being called.

    Returns:
        set[str]: Exception names, empty when the method raises none of the
        configured kinds — ``add`` cannot produce a 404, ``get_by_id``
        cannot produce a create conflict.
    """
    found: set[str] = set()
    for kwarg, methods in CONFIGURED_RAISERS.items():
        if method not in methods:
            continue
        found |= class_info.configured_exceptions.get(kwarg, set())
        if kwarg != "not_found_exception":
            found |= class_info.configured_exceptions.get(
                CONFLICT_FALLBACK_KWARG, set()
            )
    return found


def _inherited_exceptions(
    receiver: str,
    method: str,
    graph: CallGraph,
) -> tuple[list[FunctionInfo], set[str]]:
    """Attribute a raise that happens inside an inherited method.

    A repository writes ``not_found_exception=CoinPackNotFoundException``
    once, in its constructor, and never names the class again — the
    ``raise`` lives in ``BaseRepository``, outside the scanned tree. The
    route that deletes a coin pack therefore produces a 404 that no
    ``raise`` statement in the project can show.

    Resolution walks the delegation chain the SDK's own pass-throughs
    create: the receiver, its bases, and the classes of the attributes in
    :data:`DELEGATION_ATTRS` — a controller's ``service``, a service's
    ``repository``. Those layers forward a call by the same method name,
    so ``CoinPackController.delete`` reaching ``CoinPackRepository``'s
    configured 404 is the edge the runtime actually takes.

    Args:
        receiver (str): The receiver's class name.
        method (str): The called method name.
        graph (CallGraph): The analyzed classes.

    Returns:
        tuple[list[FunctionInfo], set[str]]: The methods found further down
        the chain, and the exception names configured for this method
        anywhere in it. A layer that overrides the method — a repository
        whose own ``delete`` translates an ``IntegrityError`` — is returned
        as a target so its ``raise`` statements are walked like any other;
        collecting only configured classes would miss it.
    """
    targets: list[FunctionInfo] = []
    found: set[str] = set()
    queue: list[str] = [receiver]
    seen: set[str] = {receiver}
    while queue:
        name = queue.pop(0)
        current = graph.classes.get(name)
        if current is None:
            continue
        found |= _configured_for(current, method)
        if name != receiver:
            targets.extend(graph.by_qualname.get((name, method), ()))
        delegates = [
            class_name
            for attr, class_name in current.attr_types.items()
            if attr in DELEGATION_ATTRS
        ]
        for candidate in (*current.bases, *delegates):
            if candidate not in seen:
                seen.add(candidate)
                queue.append(candidate)
    return targets, found


def _reachable_exceptions(
    start: FunctionInfo,
    graph: CallGraph,
    known: set[str],
) -> set[str]:
    """Union the exceptions reachable from a handler's call graph.

    Three kinds of edge are followed, and the difference is what keeps the
    report honest:

    * A **typed** edge (``self.svc.f()``, ``super().f()``, an annotated
      parameter) resolves inside the receiver's class hierarchy only.
      Finding nothing there means the method is inherited from outside the
      scanned tree, so no edge is followed at all.
    * A **bare** edge — ``f()``, with no receiver — resolves only against
      module-level functions. A bare call cannot reach an instance method, and
      treating it as if it could is how ``update(UserModel)`` (SQLAlchemy's
      ``update``) reached an unrelated ``CoinPackService.update`` and put a coin
      pack's 404 on a category route. Imported helpers still resolve, since they
      are module-level too.
    * An **attribute** edge — ``obj.f()`` where ``obj``'s class is unknown —
      still follows every function with that name, methods included,
      over-approximating rather than missing.

    Resolving everything by bare name — as this did before — made every
    ``super().delete(id)`` reach every other ``delete`` in the project,
    so a coin-pack route was reported as raising ``CategoryInUseException``.
    Delete routes suffered most because ``delete`` is the most-colliding
    name in a layered service.

    Args:
        start (FunctionInfo): The route handler to walk from.
        graph (CallGraph): The indexes to resolve edges against.
        known (set[str]): Names that count as exception classes.

    Returns:
        set[str]: Exception names raised or documented anywhere in the
        transitive call graph, including the handler itself.
    """
    found: set[str] = set()
    seen: set[int] = {id(start)}
    queue: list[FunctionInfo] = [start]
    while queue:
        current = queue.pop()
        found |= (current.raised | current.documented) & known
        targets: list[FunctionInfo] = []
        for callee in current.calls:
            targets.extend(
                target
                for target in graph.by_name.get(callee, ())
                if target.owner is None
            )
        for callee in current.attr_calls:
            targets.extend(graph.by_name.get(callee, ()))
        for receiver, method in current.typed_calls:
            resolved = _typed_targets(receiver, method, graph.by_qualname, graph.bases)
            targets.extend(resolved)
            if not resolved:
                delegated, configured = _inherited_exceptions(receiver, method, graph)
                targets.extend(delegated)
                found |= configured & known
        for target in targets:
            if id(target) in seen:
                continue
            seen.add(id(target))
            queue.append(target)
    return found

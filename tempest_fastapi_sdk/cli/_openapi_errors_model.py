"""Constants, result types and docstring parsing of ``openapi-errors``."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

from tempest_fastapi_sdk.cli.openapi_depends import unwrap_annotated

HTTP_METHODS: frozenset[str] = frozenset(
    {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
)
"""Decorator attribute names that mark a function as a route handler."""


SDK_EXCEPTIONS: frozenset[str] = frozenset(
    {
        "AppException",
        "ConflictException",
        "ExpiredTokenException",
        "FileTooLargeException",
        "ForbiddenException",
        "InvalidFileTypeException",
        "InvalidTokenException",
        "NotFoundException",
        "OAuthError",
        "TooManyRequestsException",
        "UnauthorizedException",
        "ValidationException",
    }
)
"""SDK exception classes a project subclasses or raises directly."""


_EXCEPTION_MODULE_RE = re.compile(r"(^|\.)(exceptions?|errors?)$")


_RAISES_SECTION_RE = re.compile(r"^\s*Raises:\s*$")


_RAISES_ENTRY_RE = re.compile(r"^\s*([A-Za-z_][\w.]*(?:\s*,\s*[A-Za-z_][\w.]*)*)\s*:")


_SECTION_RE = re.compile(
    r"^\s*(Args|Arguments|Returns|Yields|Raises|Attributes|Note|Notes|Example|"
    r"Examples|Warns|Warning|Warnings|See Also|References|Todo)\s*:\s*$"
)


@dataclass(slots=True)
class FunctionInfo:
    """Everything the analyzer needs to know about one function.

    Attributes:
        name (str): The function or method name, unqualified. Paired with
            ``owner`` it identifies the method for typed resolution.
        file (Path): Source file the function was found in.
        lineno (int): 1-indexed line of the ``def``.
        raised (set[str]): Exception names raised directly in the body.
        documented (set[str]): Exception names listed in the docstring's
            ``Raises:`` section.
        calls (set[str]): Names called **without a receiver** — ``f()`` — plus
            the guards a ``@requires`` decorator names. Resolved only against
            module-level functions, since a bare call can never reach an
            instance method.
        attr_calls (set[str]): Attribute names called on a receiver whose class
            could **not** be typed — ``obj.f()`` where ``obj`` is unannotated.
            Resolved against every function with that name, methods included,
            because the real target is genuinely unknown.
        typed_calls (set[tuple[str, str]]): ``(class, method)`` pairs for
            calls whose receiver resolved to a class — ``self.svc.f()``
            with ``svc`` annotated, an annotated parameter, ``self.f()``
            or ``super().f()``. Resolved inside that class's hierarchy
            only, never by bare name.
        owner (str | None): Class the function is defined in, when it is
            a method. Needed to resolve ``self`` and ``super()``.
        route (RouteInfo | None): Set when the function is a route
            handler.
        dynamic (set[str]): Call and raise sites in the body the analyzer
            cannot follow, rendered as source (``HANDLERS[key]()``,
            ``callback()`` on a parameter, ``raise error`` of a local). A
            route reaching any of them has an **incomplete** analysis: its
            ``unreachable`` names may be raised there, so ``--fix`` keeps
            them (#1097).
    """

    name: str
    file: Path
    lineno: int
    raised: set[str] = field(default_factory=set)
    documented: set[str] = field(default_factory=set)
    calls: set[str] = field(default_factory=set)
    attr_calls: set[str] = field(default_factory=set)
    typed_calls: set[tuple[str, str]] = field(default_factory=set)
    owner: str | None = None
    route: RouteInfo | None = None
    dynamic: set[str] = field(default_factory=set)


@dataclass(slots=True)
class ClassInfo:
    """The class-shape facts needed to resolve a typed call.

    Attributes:
        name (str): The class name.
        bases (list[str]): Base class names, in declaration order.
            ``BaseController[Svc, Resp]`` contributes ``BaseController``.
        attr_types (dict[str, str]): Attribute name to annotated class
            name, collected from the class body and from ``__init__``
            (both ``self.x: T = ...`` and ``self.x = x`` where the
            parameter ``x`` is annotated ``T``).
        configured_exceptions (dict[str, set[str]]): Exception classes
            handed to the base constructor, keyed by the kwarg that
            received them — ``super().__init__(...,
            not_found_exception=CoinPackNotFoundException)`` yields
            ``{"not_found_exception": {"CoinPackNotFoundException"}}``.
            These are raised by inherited SDK methods, whose bodies are
            not in the scanned tree.
    """

    name: str
    bases: list[str] = field(default_factory=list)
    attr_types: dict[str, str] = field(default_factory=dict)
    configured_exceptions: dict[str, set[str]] = field(default_factory=dict)


@dataclass(slots=True)
class RouteInfo:
    """The route decoration found on a handler.

    Attributes:
        method (str): Upper-cased HTTP method (``"POST"``).
        path (str): The path literal from the decorator, or ``"?"`` when
            it was not a plain string.
        declared (set[str]): Exception names the route documents, from
            ``responses=error_responses(...)`` and/or ``@raises(...)``.
        has_declaration (bool): Whether any declaration was found at all.
            Distinguishes "declared nothing" from "declared an empty
            list".
        decorator_end (tuple[int, int] | None): ``(line, col)`` of the
            closing parenthesis of the route decorator call, where a new
            ``responses=`` argument is inserted.
        error_responses_end (tuple[int, int] | None): Same, for an
            existing ``error_responses(...)`` call, where missing
            exceptions are appended.
        raises_end (tuple[int, int] | None): Same, for an existing
            ``@raises(...)`` decorator.
        declares_empty_call (bool): Whether the existing declaration call
            has no positional arguments yet. Descriptive only — the writer
            derives the separator it needs from the source itself
            (``openapi_fix._separator_before``), since this flag cannot see
            the trailing comma a multi-line call carries.
        router (ast.expr | None): The decorator's receiver — ``router`` in
            ``@router.get(...)`` — used to find the router-level
            dependencies and responses.
        router_declared (set[str]): Exception names declared by
            ``responses=error_responses(...)`` on the route's
            ``APIRouter(...)`` or on an ``include_router(...)`` above it.
            They cover the route, but are never reported as unreachable
            from it: a router-wide declaration is not the route's to trim.
        declared_at (dict[str, int]): Each bare name passed to the route's
            own ``error_responses(...)`` / ``@raises(...)``, to the line it
            sits on — what the ``undefined`` check needs to point at the
            argument rather than at the handler (#1097).
    """

    method: str
    path: str
    declared: set[str] = field(default_factory=set)
    has_declaration: bool = False
    decorator_end: tuple[int, int] | None = None
    error_responses_end: tuple[int, int] | None = None
    raises_end: tuple[int, int] | None = None
    declares_empty_call: bool = False
    router: ast.expr | None = None
    router_declared: set[str] = field(default_factory=set)
    declared_at: dict[str, int] = field(default_factory=dict)


@dataclass(slots=True)
class RouteFinding:
    """Drift found on one route.

    Attributes:
        function (FunctionInfo): The handler.
        route (RouteInfo): Its route decoration.
        undocumented (list[str]): Reachable but not declared.
        unreachable (list[str]): Declared but not reachable.
        undefined (dict[str, int]): Names in the route's declaration that the
            file neither defines nor imports, to their line. The module
            raises ``NameError`` on import while one is left (#1097).
        incomplete (list[str]): The dynamic sites the route's flow reaches
            (:attr:`FunctionInfo.dynamic`). Non-empty means ``unreachable``
            is a guess, so ``--fix`` keeps those names.
    """

    function: FunctionInfo
    route: RouteInfo
    undocumented: list[str]
    unreachable: list[str]
    undefined: dict[str, int] = field(default_factory=dict)
    incomplete: list[str] = field(default_factory=list)

    @property
    def location(self) -> str:
        """Return a ``path:line`` reference to the handler."""
        return f"{self.function.file}:{self.function.lineno}"


def _docstring_raises(node: ast.AST) -> set[str]:
    """Extract the exception names from a Google-style ``Raises:`` section.

    Args:
        node (ast.AST): A module, class or function node.

    Returns:
        set[str]: The names found, with any dotted prefix stripped
        (``exceptions.UserNotFound`` yields ``UserNotFound``). Empty when
        the node has no docstring or no ``Raises:`` section.
    """
    if not isinstance(
        node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
    ):
        return set()
    doc = ast.get_docstring(node, clean=False)
    if not doc:
        return set()
    names: set[str] = set()
    inside = False
    for line in doc.splitlines():
        if _RAISES_SECTION_RE.match(line):
            inside = True
            continue
        if not inside:
            continue
        if not line.strip():
            continue
        if _SECTION_RE.match(line):
            break
        match = _RAISES_ENTRY_RE.match(line)
        if match is None:
            continue
        for raw in match.group(1).split(","):
            names.add(raw.strip().rsplit(".", 1)[-1])
    return names


def _raised_name(node: ast.Raise) -> str | None:
    """Return the exception class name a ``raise`` statement produces.

    Args:
        node (ast.Raise): The statement to inspect.

    Returns:
        str | None: The class name for ``raise X``, ``raise X(...)`` and
        ``raise pkg.X(...)``. ``None`` for a bare ``raise`` (re-raise) or
        an expression too dynamic to resolve statically.
    """
    exc = node.exc
    if exc is None:
        return None
    if isinstance(exc, ast.Call):
        exc = exc.func
    if isinstance(exc, ast.Name):
        return exc.id
    if isinstance(exc, ast.Attribute):
        return exc.attr
    return None


def _annotation_name(node: ast.expr | None) -> str | None:
    """Return the class name an annotation refers to.

    Args:
        node (ast.expr | None): The annotation expression.

    Returns:
        str | None: ``T`` for ``T``, ``pkg.T``, ``T[X]`` (a generic's own
        name is what carries the methods) and ``Annotated[T, ...]``.
        ``None`` for anything else — a union, a string forward reference,
        a literal.
    """
    node, _ = unwrap_annotated(node)
    if isinstance(node, ast.Subscript):
        node = node.value
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


CONFIGURED_RAISERS: dict[str, frozenset[str]] = {
    "not_found_exception": frozenset(
        {"get", "get_by_id", "resolve", "delete", "soft_delete", "restore"}
    ),
    "create_conflict_exception": frozenset(
        {"add", "save_with_outbox", "add_audited", "get_or_create", "add_or_return"}
    ),
    "update_conflict_exception": frozenset(
        {"update", "update_audited", "soft_delete", "restore"}
    ),
    "bulk_create_conflict_exception": frozenset(
        {"add_all", "bulk_create_values", "bulk_upsert"}
    ),
    "bulk_update_conflict_exception": frozenset(
        {"update_many", "bulk_update", "update_returning"}
    ),
    "delete_conflict_exception": frozenset(
        {"delete", "delete_many", "delete_batch", "delete_audited"}
    ),
}
"""Which inherited method raises the class handed to each constructor kwarg.

A repository configures ``not_found_exception=CoinPackNotFoundException`` and
then never mentions it again: the ``raise`` lives in
:class:`~tempest_fastapi_sdk.BaseRepository`, outside the scanned tree, so the
analyzer used to report the 404 of every such route as undeclared. This table is
how a configured class is attributed to the methods that actually raise it —
``add`` cannot produce a 404 and ``get_by_id`` cannot produce a create conflict,
so a blanket "any configured exception" would just trade a false negative for a
false positive.

Entries are **transitive**: ``soft_delete`` and ``restore`` never mention a
conflict class, but both call ``self.update(...)``, so both can surface the
update conflict as well as the 404. That pair was missing from the first version
of this table and the test below is what caught it.

``conflict_exception`` is deliberately absent: it is the blanket fallback for
the insert and update conflict kwargs, so it is expanded to their union at
lookup time. The kwargs in :data:`KWARGS_WITHOUT_FALLBACK` are the ones it does
not cover.
``tests/cli/test_openapi_errors_configured.py`` asserts this table against
``BaseRepository`` itself — following ``self.*`` calls the same way — so it
cannot drift as that API changes.
"""


CONFLICT_FALLBACK_KWARG: str = "conflict_exception"
"""Kwarg whose class covers every insert and update conflict not overridden."""


KWARGS_WITHOUT_FALLBACK: frozenset[str] = frozenset(
    {"not_found_exception", "delete_conflict_exception"}
)
"""Kwargs :data:`CONFLICT_FALLBACK_KWARG` never stands in for.

A delete refused by a foreign key raises the ``IntegrityError`` itself until
``delete_conflict_exception`` names a class (#1248), whatever
``conflict_exception`` says.
"""


DELEGATION_ATTRS: frozenset[str] = frozenset({"service", "repository"})
"""Attributes the SDK's own pass-throughs delegate to.

``BaseController`` forwards to ``self.service`` and ``BaseService`` forwards to
``self.repository`` — those two names, and no others. Following *every*
annotated attribute instead looked reasonable and was badly wrong in practice: a
service holding ``self.user_repository`` and ``self.category_repository``
alongside its own donated their configured 404s to every route that reached it,
turning one missing exception into four wrong ones.
"""


_CONFIGURED_KWARGS: frozenset[str] = frozenset(
    {*CONFIGURED_RAISERS, CONFLICT_FALLBACK_KWARG}
)
"""Constructor kwargs whose value is an exception class worth tracking."""

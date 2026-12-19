"""Static drift check between raised and documented ``AppException``s.

:func:`tempest_fastapi_sdk.api.error_responses` and
:func:`tempest_fastapi_sdk.api.raises` are explicit by design — the list of
exceptions a route can produce is versioned, type-checked and free of
import-time magic. The cost of explicitness is that a list can go stale:
a service starts raising a new exception three layers down and nobody
updates the route decorator.

This module finds that drift **without running the application**. It
parses the project's source with :mod:`ast`, walks
``router -> controller -> service -> repository`` by call name, collects
the exceptions each function raises (from ``raise`` statements *and* from
the Google-style ``Raises:`` docstring sections the project convention
already requires), and compares the union against what each route
declared. It reports both directions:

* **undocumented** — reachable in the flow, absent from the route. The
  hole a frontend developer falls into.
* **unreachable** — declared on the route, never found in the flow. An
  inflated list that documents errors that cannot happen.
* **undefined** — a bare name in the route's ``error_responses(...)`` /
  ``@raises(...)`` that the file neither defines nor imports. The module
  raises ``NameError`` on import, so the application does not start (#1097).

Each route also carries whether its analysis is **complete**: every call and
raise on the flow was resolved. A route that reaches a dynamic site
(``HANDLERS[key]()``, a callable received as a parameter, ``self.x()`` on an
attribute holding a callable, ``raise error`` of a local) has its
``unreachable`` names marked as a guess, and ``--fix`` keeps them.

Deliberately static and deliberately outside the runtime. Call-graph
analysis is too fragile to drive a response schema in production, but it
is perfectly acceptable as a CI step that exits non-zero.

Its known imprecisions, chosen to over-approximate rather than miss a
hole:

* **A call whose receiver cannot be typed resolves by name.** With an
  annotation — ``self.svc: UserService``, or a handler's ``controller:
  UserController`` — the call resolves inside that class's hierarchy.
  Without one, two methods named ``get_by_id`` on different classes are
  treated as one node and their exceptions merge, inflating the reachable
  set (a possible false *unreachable* clear) instead of hiding a hole.
* **A method inherited from outside the scanned tree is not followed.**
  ``super().delete(id)`` on a class whose base is the SDK's resolves to
  nothing: the implementation is not in the scanned paths, so it cannot
  raise a project exception. Falling back to bare-name resolution here is
  what once made every DELETE route claim the one unrelated ``delete``
  in the tree.
* **Dynamic raises are invisible.** ``raise EXCEPTION_MAP[key]`` cannot
  be resolved. Documenting the exception in the ``Raises:`` section
  covers it, which the project convention already requires.

FastAPI dependencies are followed like calls: the ``Depends`` /
``Security`` of a handler's parameters (plain, ``Annotated`` or through a
module-level alias), the route's ``dependencies=``, and the
``dependencies=`` of the ``APIRouter(...)`` and of every
``include_router(...)`` above it. A ``responses=error_responses(...)`` on
those router sites counts as declared for every route under them. What
:mod:`tempest_fastapi_sdk.cli.openapi_depends` finds and what it cannot
see is described there.
"""

from __future__ import annotations

import ast
import builtins
from collections.abc import Iterable
from pathlib import Path

from tempest_fastapi_sdk.cli._openapi_errors_ast import (
    GENERIC_DELEGATES as GENERIC_DELEGATES,
)
from tempest_fastapi_sdk.cli._openapi_errors_ast import (
    _exception_class_names as _exception_class_names,
)
from tempest_fastapi_sdk.cli._openapi_errors_ast import (
    _generic_delegates as _generic_delegates,
)
from tempest_fastapi_sdk.cli._openapi_errors_graph import CallGraph as CallGraph
from tempest_fastapi_sdk.cli._openapi_errors_graph import (
    _reachable_exceptions as _reachable_exceptions,
)
from tempest_fastapi_sdk.cli._openapi_errors_graph import (
    build_call_graph as build_call_graph,
)
from tempest_fastapi_sdk.cli._openapi_errors_model import (
    CONFIGURED_RAISERS as CONFIGURED_RAISERS,
)
from tempest_fastapi_sdk.cli._openapi_errors_model import (
    CONFLICT_FALLBACK_KWARG as CONFLICT_FALLBACK_KWARG,
)
from tempest_fastapi_sdk.cli._openapi_errors_model import (
    DELEGATION_ATTRS as DELEGATION_ATTRS,
)
from tempest_fastapi_sdk.cli._openapi_errors_model import HTTP_METHODS as HTTP_METHODS
from tempest_fastapi_sdk.cli._openapi_errors_model import (
    SDK_EXCEPTIONS as SDK_EXCEPTIONS,
)
from tempest_fastapi_sdk.cli._openapi_errors_model import ClassInfo as ClassInfo
from tempest_fastapi_sdk.cli._openapi_errors_model import FunctionInfo as FunctionInfo
from tempest_fastapi_sdk.cli._openapi_errors_model import RouteFinding as RouteFinding
from tempest_fastapi_sdk.cli._openapi_errors_model import RouteInfo as RouteInfo
from tempest_fastapi_sdk.cli._openapi_errors_model import (
    _docstring_raises as _docstring_raises,
)
from tempest_fastapi_sdk.cli._openapi_errors_model import _raised_name as _raised_name
from tempest_fastapi_sdk.cli.openapi_depends import SDK_DEPENDENCY_FACTORIES


def _python_files(paths: Iterable[Path]) -> list[Path]:
    """Expand the given paths into a sorted list of Python files.

    Args:
        paths (Iterable[Path]): Directories (walked recursively) or files.

    Returns:
        list[Path]: The ``*.py`` files to analyze.

    Raises:
        FileNotFoundError: If a given path does not exist.
    """
    files: list[Path] = []
    for path in paths:
        if not path.exists():
            raise FileNotFoundError(f"No such path: {path}")
        if path.is_dir():
            files.extend(sorted(path.rglob("*.py")))
        else:
            files.append(path)
    return files


def module_bindings(tree: ast.Module) -> set[str] | None:
    """Return every name a module can reference without a ``NameError``.

    Over-approximates on purpose — any name stored anywhere in the module
    counts, as does every builtin — because the ``undefined`` check must
    never flag a name that resolves.

    Args:
        tree (ast.Module): The parsed module.

    Returns:
        set[str] | None: The bound names; ``None`` when the module does a
        ``from x import *``, whose names cannot be known by reading.
    """
    names: set[str] = set(dir(builtins))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    return None
                names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            names.update(
                (alias.asname or alias.name).split(".")[0] for alias in node.names
            )
        elif isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
    return names


def undefined_declarations(
    route: RouteInfo, bindings: set[str] | None
) -> dict[str, int]:
    """Return the names a route declares that its module cannot resolve.

    Args:
        route (RouteInfo): The route decoration.
        bindings (set[str] | None): The module's names
            (:func:`module_bindings`); ``None`` skips the check.

    Returns:
        dict[str, int]: Undefined name to the line it is written on.
    """
    if bindings is None:
        return {}
    return {
        name: line
        for name, line in sorted(route.declared_at.items())
        if name not in bindings
    }


def analyze_paths(paths: Iterable[Path]) -> list[RouteFinding]:
    """Analyze source trees and return the drift found on each route.

    Args:
        paths (Iterable[Path]): Directories (or single files) to scan.
            Directories are walked recursively for ``*.py``.

    Returns:
        list[RouteFinding]: One entry per route that raises an undeclared
        exception, declares an unreachable one or declares a name its file
        cannot resolve (``undefined``), ordered by
        file then line. Routes with no declaration at all are reported
        with every reachable exception listed as undocumented — that is
        the state the SDK is closing, so staying silent about it would
        defeat the purpose.

    Raises:
        FileNotFoundError: If a given path does not exist.

    Notes:
        A file that fails to parse is skipped rather than aborting the run:
        this is advisory tooling, and one generated or vendored file must
        not blind the whole report.
    """
    files = _python_files(paths)

    parsed: list[tuple[Path, ast.Module]] = []
    for file in files:
        try:
            parsed.append((file, ast.parse(file.read_text(encoding="utf-8"))))
        except (SyntaxError, UnicodeDecodeError):
            continue

    known = _exception_class_names(tree for _, tree in parsed)
    known |= set().union(*SDK_DEPENDENCY_FACTORIES.values())
    graph = build_call_graph(parsed)
    bindings = {file: module_bindings(tree) for file, tree in parsed}

    findings: list[RouteFinding] = []
    for info in graph.functions:
        if info.route is None:
            continue
        walk = _reachable_exceptions(info, graph, known)
        declared = info.route.declared & known
        covered = declared | (info.route.router_declared & known)
        undocumented = sorted(walk.exceptions - covered)
        unreachable = sorted(declared - walk.exceptions)
        undefined = undefined_declarations(info.route, bindings.get(info.file))
        if undocumented or unreachable or undefined:
            findings.append(
                RouteFinding(
                    function=info,
                    route=info.route,
                    undocumented=undocumented,
                    unreachable=unreachable,
                    undefined=undefined,
                    incomplete=sorted(walk.incomplete),
                )
            )
    findings.sort(key=lambda f: (str(f.function.file), f.function.lineno))
    return findings


def class_definitions(paths: Iterable[Path]) -> dict[str, list[Path]]:
    """Map every class name defined under ``paths`` to the files defining it.

    Unlike :func:`exception_locations`, ambiguous names are kept, with every
    defining file. ``--fix`` needs them to know which names the project owns
    even when it cannot tell from which file: such a name must not fall back
    to the SDK class of the same name (#1094).

    Args:
        paths (Iterable[Path]): Directories (or files) to scan.

    Returns:
        dict[str, list[Path]]: Class name to its defining files, in scan
        order. Files that do not parse are skipped.
    """
    seen: dict[str, list[Path]] = {}
    for file in _python_files(paths):
        try:
            tree = ast.parse(file.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                seen.setdefault(node.name, []).append(file)
    return seen


def exception_locations(paths: Iterable[Path]) -> dict[str, Path]:
    """Map each project exception class name to the file that defines it.

    A writer that injects ``error_responses(SomeException)`` has to import
    the class too, and the import can only be synthesized from where the
    ``class`` statement actually is. Names defined in more than one file
    are dropped rather than guessed: emitting the wrong import would
    produce code that imports a same-named class from the wrong module,
    which type-checks and fails at runtime.

    Args:
        paths (Iterable[Path]): Directories (or files) to scan.

    Returns:
        dict[str, Path]: Class name to defining file, for unambiguous
        names only.
    """
    return {
        name: files[0]
        for name, files in class_definitions(paths).items()
        if len(files) == 1
    }


def default_source_paths(root: Path) -> list[Path]:
    """Return the conventional source directories under ``root``.

    Args:
        root (Path): The project root (usually the current directory).

    Returns:
        list[Path]: ``[root / "src"]`` or ``[root / "app"]`` — whichever
        exists, matching the two layouts the project convention allows.
        Empty when neither is present, so the caller can report a clear
        error instead of silently scanning nothing.
    """
    return [candidate for name in ("src", "app") if (candidate := root / name).is_dir()]


__all__: list[str] = [
    "HTTP_METHODS",
    "SDK_EXCEPTIONS",
    "FunctionInfo",
    "RouteFinding",
    "RouteInfo",
    "analyze_paths",
    "class_definitions",
    "default_source_paths",
    "exception_locations",
    "module_bindings",
    "undefined_declarations",
]

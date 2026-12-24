"""Asserts that the routes and what is written about them agree.

Two suite guards: :func:`assert_documented_routes` reads Markdown files and
fails on a ``METHOD /path`` the app does not serve, and
:func:`assert_endpoint_docs` pairs every route handler with its
``EndpointDoc`` constant.
"""

from __future__ import annotations

import importlib
import pkgutil
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

from fastapi import APIRouter
from fastapi.routing import APIRoute

if TYPE_CHECKING:
    from fastapi import FastAPI

_METHODS: str = "GET|POST|PUT|PATCH|DELETE"

_MENTION: re.Pattern[str] = re.compile(
    rf"\b({_METHODS})[ \t`*|]+"
    rf"(/(?!\s*(?:{_METHODS})\b)(?:\{{[^}}\n]*\}}|<\w+>|[^\s`?()\[\]\"'|,*#<>])*)"
)

_PARAMETER: re.Pattern[str] = re.compile(
    r"\{[^}]*\}|<\w+>|(?<=/):\w+"
    r"|(?<=/)[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}(?=/|$)"
    r"|(?<=/)\d+(?=/|$)"
)


def _normalized(path: str) -> str:
    """Return a path with its parameters anonymous and no trailing slash.

    Args:
        path (str): ``/orders/{order_id}``, ``/orders/<id>``, ``/orders/:id``
            or an example such as ``/orders/42``.

    Returns:
        str: ``/orders/{}`` for all of them.
    """
    return _PARAMETER.sub("{}", path).rstrip("/") or "/"


def _hint(method: str, path: str, served: Mapping[str, set[str]]) -> str:
    """Say what the app serves that looks like a missing route.

    Args:
        method (str): The documented method.
        path (str): The documented path, normalized.
        served (Mapping[str, set[str]]): The methods of each served path.

    Returns:
        str: The other methods of the path, or the served path that ends in
        it (``/api/users/login`` for ``/users/login``); empty when neither
        exists.
    """
    if path in served:
        return f" (the path answers {', '.join(sorted(served[path]))})"
    longer = sorted(
        other
        for other, methods in served.items()
        if method in methods and path != "/" and other.endswith(path)
    )
    return f" (did you mean {method} {longer[0]}?)" if longer else ""


def assert_documented_routes(
    app: FastAPI,
    files: Iterable[str | Path],
    *,
    allow: Iterable[str] = (),
) -> None:
    """Fail when a Markdown file names a route the app does not serve.

    Every ``METHOD /path`` in the text is looked up in ``app.openapi()``:
    loose, in backticks (``GET /orders`` or each part on its own), in bold or
    in the cells of a table. A query string and trailing punctuation are left
    out, ``{id}`` matches a parameter of any name, and so do ``<id>``,
    ``:id``, a number and a UUID in its place.

    Args:
        app (FastAPI): The application.
        files (Iterable[str | Path]): The Markdown files to read, such as
            ``[*ROOT.glob("docs/**/*.md"), ROOT / "README.md"]``.
        allow (Iterable[str]): ``"METHOD /path"`` of the routes that exist
            outside the OpenAPI document, with ``*`` as a wildcard:
            ``"GET /admin/*"``, ``"* /static/*"``.

    Raises:
        AssertionError: Naming ``file:line: METHOD /path`` for each route that
            is missing; also when no file is given, or none of them names a
            route, because the check would pass without having read anything.

    Example:
        >>> assert_documented_routes(app, [Path("README.md")])  # doctest: +SKIP
    """
    served: dict[str, set[str]] = {}
    for path, operations in app.openapi().get("paths", {}).items():
        served.setdefault(_normalized(path), set()).update(
            method.upper() for method in operations
        )
    documents = [Path(file) for file in files]
    if not documents:
        raise AssertionError("no documentation file to read: `files` is empty")
    allowed = [*allow]
    here = Path.cwd()
    mentions = 0
    missing: list[str] = []
    for document in documents:
        text = document.read_text(encoding="utf-8")
        shown = (
            document.relative_to(here) if document.is_relative_to(here) else document
        )
        for match in _MENTION.finditer(text):
            mentions += 1
            method, written = match[1], match[2].rstrip(".;:!…")
            path = _normalized(written)
            if method in served.get(path, ()) or any(
                fnmatchcase(f"{method} {written}", pattern) for pattern in allowed
            ):
                continue
            line = text.count("\n", 0, match.start()) + 1
            missing.append(
                f"{shown}:{line}: {method} {written}{_hint(method, path, served)}"
            )
    if not mentions:
        raise AssertionError(
            f"no `METHOD /path` found in {len(documents)} documentation file(s)"
        )
    if missing:
        raise AssertionError(
            f"{len(missing)} documented route(s) the app does not serve:\n"
            + "\n".join(missing)
        )


@dataclass(frozen=True)
class _Handler:
    """A route handler, as the docs package sees it.

    Attributes:
        name (str): The function name.
        summary (str | None): The summary the route shows.
        needs_doc (bool): Whether the project has to document it.
    """

    name: str
    summary: str | None
    needs_doc: bool


def _modules(package: ModuleType) -> list[ModuleType]:
    """Import a package whole.

    Args:
        package (ModuleType): The package.

    Returns:
        list[ModuleType]: The package and every module below it.
    """
    return [
        package,
        *(
            importlib.import_module(info.name)
            for info in pkgutil.walk_packages(package.__path__, f"{package.__name__}.")
        ),
    ]


def _handlers(module: ModuleType, package: str) -> list[_Handler]:
    """Return the handlers of the routers a module holds.

    Args:
        module (ModuleType): A module of the routers package.
        package (str): The name of the routers package.

    Returns:
        list[_Handler]: The handlers the module defines, plus the ones a
        library built into its router (``make_live_position_router``), which
        may be documented but do not have to. The routes of a router imported
        from another module of the package belong to that module.
    """
    found: list[_Handler] = []
    for router in vars(module).values():
        if not isinstance(router, APIRouter):
            continue
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            origin = getattr(route.endpoint, "__module__", None) or ""
            own = origin == module.__name__
            if own or not f"{origin}.".startswith(f"{package}."):
                found.append(
                    _Handler(
                        name=route.endpoint.__name__,
                        summary=route.summary,
                        needs_doc=own and route.include_in_schema,
                    )
                )
    return found


def _endpoint_docs(module: ModuleType) -> dict[str, str]:
    """Return the ``EndpointDoc`` constants of a module.

    Args:
        module (ModuleType): A module of the docs package.

    Returns:
        dict[str, str]: The summary of each ``UPPER_SNAKE`` dictionary with a
        ``summary`` and a ``description``.
    """
    return {
        name: value["summary"]
        for name, value in vars(module).items()
        if name.isupper()
        and isinstance(value, dict)
        and {"summary", "description"} <= value.keys()
    }


def assert_endpoint_docs(routers_pkg: ModuleType, docs_pkg: ModuleType) -> None:
    """Fail when a route handler has no ``EndpointDoc``, or a doc no handler.

    The handler ``create_order`` is documented by a constant ``CREATE_ORDER``
    in some module of the docs package, and its decorator spreads it. The
    ``RTR006`` rule of ``tempest lint-layers`` reads the decorator only; this
    one imports both packages and compares.

    A route with ``include_in_schema=False`` needs no doc, and neither does
    one a library built (``make_live_position_router``), though both may have
    one.

    Args:
        routers_pkg (ModuleType): The routers package (``src.api.routers``).
        docs_pkg (ModuleType): The docs package (``src.api.docs``).

    Raises:
        AssertionError: Naming each handler without a doc, each handler whose
            route shows another summary, and each doc without a handler; also
            when the routers package holds no handler at all.

    Example:
        >>> from src.api import docs, routers  # doctest: +SKIP
        >>> assert_endpoint_docs(routers, docs)  # doctest: +SKIP
    """
    documented: dict[str, dict[str, str]] = {}
    for module in _modules(docs_pkg):
        for constant, summary in _endpoint_docs(module).items():
            documented.setdefault(constant, {})[module.__name__] = summary
    handlers = [
        (module.__name__, handler)
        for module in _modules(routers_pkg)
        for handler in _handlers(module, routers_pkg.__name__)
    ]
    if not handlers:
        raise AssertionError(f"no route handler found in {routers_pkg.__name__}")
    problems: list[str] = []
    used: set[tuple[str, str]] = set()
    for module_name, handler in handlers:
        constant = handler.name.upper()
        homes = documented.get(constant, {})
        spread = [home for home, text in homes.items() if text == handler.summary]
        used.update((home, constant) for home in spread or homes)
        if homes and not spread:
            problems.append(
                f"{module_name}.{handler.name}: the route does not spread "
                f"{min(homes)}.{constant}"
            )
        elif not homes and handler.needs_doc:
            problems.append(
                f"{module_name}.{handler.name}: no {constant} in {docs_pkg.__name__}"
            )
    problems.extend(
        f"{home}.{constant}: no handler {constant.lower()} in {routers_pkg.__name__}"
        for constant, homes in documented.items()
        for home in homes
        if (home, constant) not in used
        and not any(other.startswith(f"{home}.") for other in homes)
    )
    if problems:
        raise AssertionError(
            f"{len(problems)} mismatch(es) between {routers_pkg.__name__} and "
            f"{docs_pkg.__name__}:\n" + "\n".join(problems)
        )


__all__: list[str] = ["assert_documented_routes", "assert_endpoint_docs"]

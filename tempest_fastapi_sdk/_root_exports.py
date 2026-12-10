"""Where each top-level name of :mod:`tempest_fastapi_sdk` is defined.

The root package resolves its names on first access (PEP 562, #611), so it
needs a map from each name to the submodule that defines it. The map is
only read at runtime, by the root ``__getattr__``, which imports this module
the first time a name is looked up: ``import tempest_fastapi_sdk`` alone
still loads one SDK module. Type checkers never read it; they read the
``TYPE_CHECKING`` imports and the literal ``__all__`` in the root
``__init__.py``.

``tests/test_lazy_init_guard.py`` fails when this map and the root's
``TYPE_CHECKING`` imports name a different submodule for any name.

Since 1.0.0 the map holds only the core (#1085). The ~890 other names the
root resolved through 0.x, with a ``TempestDeprecationWarning`` since
0.392.0, were removed; each is imported from the subpackage of its domain,
listed in the 0.x → 1.0 migration guide.
"""

from __future__ import annotations

LAZY_ATTRIBUTES: dict[str, str] = {
    "TempestAPIRouter": "tempest_fastapi_sdk.api",
    "register_exception_handlers": "tempest_fastapi_sdk.api",
    "run_server": "tempest_fastapi_sdk.api",
    "BaseController": "tempest_fastapi_sdk.controllers",
    "Controller": "tempest_fastapi_sdk.controllers",
    "AsyncDatabaseManager": "tempest_fastapi_sdk.db",
    "BaseModel": "tempest_fastapi_sdk.db",
    "BaseRepository": "tempest_fastapi_sdk.db",
    "AppException": "tempest_fastapi_sdk.exceptions",
    "ConflictException": "tempest_fastapi_sdk.exceptions",
    "ForbiddenException": "tempest_fastapi_sdk.exceptions",
    "NotFoundException": "tempest_fastapi_sdk.exceptions",
    "UnauthorizedException": "tempest_fastapi_sdk.exceptions",
    "BaseResponseSchema": "tempest_fastapi_sdk.schemas",
    "BaseSchema": "tempest_fastapi_sdk.schemas",
    "BaseService": "tempest_fastapi_sdk.services",
}
"""Core name → submodule that defines it, for the root ``__getattr__``."""

CORE_NAMES: frozenset[str] = frozenset(LAZY_ATTRIBUTES)
"""The names the root exports: ``from tempest_fastapi_sdk import X``.

The minimum a service writes against, the way ``from fastapi import
FastAPI, APIRouter, Depends`` is FastAPI's: the router, the exception
handlers and the server entry point, the four layer bases, the two schema
bases, the database manager and the base exception with its four most
common HTTP subclasses.
"""

DOMAIN_SUBPACKAGES: tuple[str, ...] = (
    "tempest_fastapi_sdk.admin",
    "tempest_fastapi_sdk.api",
    "tempest_fastapi_sdk.artifacts",
    "tempest_fastapi_sdk.auth",
    "tempest_fastapi_sdk.authz",
    "tempest_fastapi_sdk.checks",
    "tempest_fastapi_sdk.controllers",
    "tempest_fastapi_sdk.core",
    "tempest_fastapi_sdk.db",
    "tempest_fastapi_sdk.exceptions",
    "tempest_fastapi_sdk.flags",
    "tempest_fastapi_sdk.geo",
    "tempest_fastapi_sdk.push",
    "tempest_fastapi_sdk.schemas",
    "tempest_fastapi_sdk.services",
    "tempest_fastapi_sdk.sessions",
    "tempest_fastapi_sdk.settings",
    "tempest_fastapi_sdk.sse",
    "tempest_fastapi_sdk.storage",
    "tempest_fastapi_sdk.utils",
    "tempest_fastapi_sdk.webpush",
    "tempest_fastapi_sdk.websockets",
)
"""The subpackages the 0.x root re-exported names from (the 0.392.0 map).

Never imported at runtime. The reference's top-level page lists their
``__all__`` (``mkdocs_hooks/reference_top.py``), and the guards rebuild the
set of names 1.0.0 removed from the root from it.
"""

MIGRATION_GUIDE_URL: str = (
    "https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/migration/1-0/"
)
"""The 0.x → 1.0 migration guide, which maps every removed root name."""

REMOVED_ROOT_NAME_HINT: str = (
    "Since 1.0.0 the root exports only its core; import every other name "
    "from the subpackage of its domain (from tempest_fastapi_sdk.<domain> "
    f"import X). Where each former root name lives: {MIGRATION_GUIDE_URL}"
)
"""Appended to the root's ``AttributeError`` for a public name it lacks.

The removed names are not kept in a table at runtime just to name each
one's subpackage: that would be the 890-entry map 1.0.0 deleted, loaded on
every failed lookup (``hasattr`` included). The guide has the table.
"""

"""tempest-fastapi-sdk — shared FastAPI/SQLAlchemy/Pydantic primitives.

The root exports only the core, the way ``from fastapi import FastAPI`` is
FastAPI's (#1085): the router, the exception handlers and the server entry
point, the layer bases, the schema bases, the database manager and the base
exceptions (:data:`__all__`). Every other public name is imported from the
subpackage of its domain (``from tempest_fastapi_sdk.auth import
UserAuthService``). Until 1.0.0 the root also resolved those ~890 names,
warning with :class:`~tempest_fastapi_sdk.core.TempestDeprecationWarning`
since 0.392.0; 1.0.0 removed them, and looking one up raises
:class:`AttributeError` (``ImportError`` for ``from tempest_fastapi_sdk
import X``) — the 0.x → 1.0 migration guide maps each one to its
subpackage.

The core loads on first access (PEP 562). ``import tempest_fastapi_sdk`` —
and with it every ``tempest_fastapi_sdk.<x>`` import, since a submodule
always runs its parent package first — does not import the whole SDK:
before 0.326.0 it took ~0.85 s and loaded 269 of the SDK's modules plus
SQLAlchemy, FastAPI, Alembic, Jinja2 and bcrypt, which every ``tempest``
command paid before doing anything (#611). The name → submodule map lives
in :mod:`tempest_fastapi_sdk._root_exports`; type checkers read the same
names from the ``TYPE_CHECKING`` block, in the ``from x import Y as Y``
form strict checkers require for a re-export.
"""

from __future__ import annotations

import importlib
import importlib.util
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from tempest_fastapi_sdk.api import (
        TempestAPIRouter as TempestAPIRouter,
        register_exception_handlers as register_exception_handlers,
        run_server as run_server,
    )
    from tempest_fastapi_sdk.controllers import (
        BaseController as BaseController,
        Controller as Controller,
    )
    from tempest_fastapi_sdk.db import (
        AsyncDatabaseManager as AsyncDatabaseManager,
        BaseModel as BaseModel,
        BaseRepository as BaseRepository,
    )
    from tempest_fastapi_sdk.exceptions import (
        AppException as AppException,
        ConflictException as ConflictException,
        ForbiddenException as ForbiddenException,
        NotFoundException as NotFoundException,
        UnauthorizedException as UnauthorizedException,
    )
    from tempest_fastapi_sdk.schemas import (
        BaseResponseSchema as BaseResponseSchema,
        BaseSchema as BaseSchema,
    )
    from tempest_fastapi_sdk.services import BaseService as BaseService

__version__: str = "0.392.1"


if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Import a core name on first access and cache it.

        Defined only when not type checking: a module-level ``__getattr__``
        makes a checker type **every** unknown attribute as ``Any``, so a
        misspelled ``tempest_fastapi_sdk.X`` would stop being an error in
        the consumer's code. Checkers read the names from the
        ``TYPE_CHECKING`` block instead.

        The name map lives in :mod:`tempest_fastapi_sdk._root_exports` and is
        imported here, on the first lookup, so a bare ``import
        tempest_fastapi_sdk`` loads no other SDK module.

        A name outside the map that is a submodule is imported and returned,
        as the eager imports used to leave every submodule reachable as an
        attribute (``tempest_fastapi_sdk.db.BaseModel`` after a bare
        ``import tempest_fastapi_sdk``). Any other public name raises with a
        message that points at the subpackages and the migration guide: it
        is most likely one of the root names 1.0.0 removed. A ``from
        tempest_fastapi_sdk import X`` replaces that message with Python's
        own ``ImportError``; ``tempest_fastapi_sdk.X`` keeps it.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The object the defining submodule exports under ``name``.

        Raises:
            AttributeError: When ``name`` is neither a core name nor a
                submodule.
        """
        from tempest_fastapi_sdk._root_exports import (
            LAZY_ATTRIBUTES,
            REMOVED_ROOT_NAME_HINT,
        )

        module_name = LAZY_ATTRIBUTES.get(name)
        if module_name is None:
            submodule = f"{__name__}.{name}"
            if importlib.util.find_spec(submodule) is None:
                message = f"module {__name__!r} has no attribute {name!r}"
                if not name.startswith("_"):
                    message += f". {REMOVED_ROOT_NAME_HINT}"
                raise AttributeError(message)
            return importlib.import_module(submodule)
        value = getattr(importlib.import_module(module_name), name)
        globals()[name] = value
        return value


def __dir__() -> list[str]:
    """List the public surface, so ``dir()`` and autocomplete see it unloaded.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "AppException",
    "AsyncDatabaseManager",
    "BaseController",
    "BaseModel",
    "BaseRepository",
    "BaseResponseSchema",
    "BaseSchema",
    "BaseService",
    "ConflictException",
    "Controller",
    "ForbiddenException",
    "NotFoundException",
    "TempestAPIRouter",
    "UnauthorizedException",
    "__version__",
    "register_exception_handlers",
    "run_server",
]

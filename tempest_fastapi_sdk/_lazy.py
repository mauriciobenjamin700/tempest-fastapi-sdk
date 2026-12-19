"""PEP 562 loader shared by the lazy subpackage ``__init__`` files.

The AI subpackages (``genai``, ``genai.audio``, ``agents``, ``chat``) and
``schemas`` re-export names from submodules that need FastAPI or
SQLAlchemy. Importing those eagerly made ``import tempest_fastapi_sdk.genai``
load the admin panel and the ORM even for a caller that only wanted a
provider. Each of those ``__init__`` files keeps a name map and delegates its
module-level ``__getattr__`` here, so a name loads its submodule on first
access and nothing else.

This module imports only the standard library on purpose: it runs before
any optional dependency is known to be installed.
"""

from __future__ import annotations

import importlib
import importlib.util
from collections.abc import Mapping, MutableMapping


def load_lazy_attribute(
    package: str,
    name: str,
    attributes: Mapping[str, str],
    namespace: MutableMapping[str, object],
) -> object:
    """Resolve ``name`` on ``package`` the way its eager imports used to.

    A name in ``attributes`` is imported from the submodule it maps to and
    cached in ``namespace``, so the hook runs once per name and later
    lookups are plain globals. A name outside the map that is a submodule
    is imported and returned, because the eager imports used to leave every
    submodule reachable as an attribute (``tempest_fastapi_sdk.genai.text``
    after a bare ``import tempest_fastapi_sdk.genai``).

    Args:
        package (str): The lazy package's ``__name__``.
        name (str): The attribute being looked up.
        attributes (Mapping[str, str]): Exported name → module that defines
            it.
        namespace (MutableMapping[str, object]): The package's
            ``globals()``, where a resolved name is cached.

    Returns:
        object: The object the defining submodule exports under ``name``,
        or the submodule itself.

    Raises:
        AttributeError: When ``name`` is neither exported nor a submodule.
    """
    module_name = attributes.get(name)
    if module_name is None:
        submodule = f"{package}.{name}"
        if importlib.util.find_spec(submodule) is None:
            raise AttributeError(f"module {package!r} has no attribute {name!r}")
        return importlib.import_module(submodule)
    value: object = getattr(importlib.import_module(module_name), name)
    namespace[name] = value
    return value

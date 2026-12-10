"""The names 1.0.0 removed from the root, for the guards that look for them.

Through 0.x the root resolved ~890 names besides the core (#1085). 1.0.0
deleted the map that listed them, so the guards rebuild the set from where
the names live now: the ``__all__`` of the subpackages the 0.392.0 map
pointed at (``DOMAIN_SUBPACKAGES``), plus the names 1.0.0 removed from
the SDK altogether.
"""

from __future__ import annotations

import importlib
import pkgutil

import tempest_fastapi_sdk
from tempest_fastapi_sdk._root_exports import CORE_NAMES, DOMAIN_SUBPACKAGES

REMOVED_FROM_THE_SDK: frozenset[str] = frozenset(
    {"CEP", "CNPJ", "CPF", "CPFOrCNPJ", "MinIOSettings", "PhoneBR"}
)
"""Root names of 0.x that 1.0.0 removed everywhere, not only from the root."""


def former_root_names() -> frozenset[str]:
    """Return every public name the root resolved in 0.x besides the core.

    Returns:
        frozenset[str]: The ``__all__`` of :data:`DOMAIN_SUBPACKAGES`
        and :data:`REMOVED_FROM_THE_SDK`, minus the core and minus the
        names of the root's own submodules, which still resolve.
    """
    names: set[str] = set(REMOVED_FROM_THE_SDK)
    for module in DOMAIN_SUBPACKAGES:
        names.update(importlib.import_module(module).__all__)
    submodules = {
        info.name for info in pkgutil.iter_modules(tempest_fastapi_sdk.__path__)
    }
    return frozenset(names - CORE_NAMES - submodules)

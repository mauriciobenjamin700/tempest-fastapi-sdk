"""The names 1.0.0 removed from the root, for the guards that look for them.

Through 0.x the root resolved ~890 names besides the core (#1085). 1.0.0
deleted the map that listed them from the package; the 0.392.0 map lives
on, frozen, in ``mkdocs_hooks/former_root_exports.json`` (the migration
index the reference's top-level page renders), plus the names 1.0.0 removed
from the SDK altogether.
"""

from __future__ import annotations

import json
from pathlib import Path

FORMER_ROOT_EXPORTS: Path = (
    Path(__file__).resolve().parent.parent / "mkdocs_hooks" / "former_root_exports.json"
)
"""The 0.392.0 root map, name to subpackage, without the core."""

REMOVED_FROM_THE_SDK: frozenset[str] = frozenset(
    {"CEP", "CNPJ", "CPF", "CPFOrCNPJ", "MinIOSettings", "PhoneBR"}
)
"""Root names of 0.x that 1.0.0 removed everywhere, not only from the root."""


def former_root_exports() -> dict[str, str]:
    """Return the frozen 0.392.0 root map.

    Returns:
        dict[str, str]: Every name the 0.392.0 root exported besides the
        core and :data:`REMOVED_FROM_THE_SDK`, to the subpackage it is
        imported from.
    """
    loaded: dict[str, str] = json.loads(FORMER_ROOT_EXPORTS.read_text(encoding="utf-8"))
    return loaded


def former_root_names() -> frozenset[str]:
    """Return every public name the root resolved in 0.x besides the core.

    Returns:
        frozenset[str]: The keys of :func:`former_root_exports` and
        :data:`REMOVED_FROM_THE_SDK`.
    """
    return frozenset(former_root_exports()) | REMOVED_FROM_THE_SDK

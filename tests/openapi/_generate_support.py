"""Import helper shared by the end-to-end OpenAPI generation tests."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType


def _load_package(directory: Path, package: str) -> ModuleType:
    """Import a generated package from disk under a unique name.

    Args:
        directory (Path): Directory holding the generated package.
        package (str): Package (directory) name.

    Returns:
        ModuleType: The imported ``client`` module, with its sibling
        ``schemas`` module importable as a submodule.
    """
    root = str(directory.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    for stale in [name for name in sys.modules if name.startswith(package)]:
        del sys.modules[stale]
    spec = importlib.util.find_spec(package)
    assert spec is not None
    return importlib.import_module(f"{package}.client")

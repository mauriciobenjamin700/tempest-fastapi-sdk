"""Resolve every name the installed SDK imports from a ``tempest-*`` package.

``make smoke`` runs it in a venv with the newest version of each package, which
the lock does not have. A name a package moved shows up here as an
``ImportError`` instead of in the consumer's next install: in 1.21.0,
``tempest_fastapi_sdk.integrations.payment`` stopped importing that way.
"""

import ast
import sys
from collections.abc import Iterator
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path

SDK: str = "tempest_fastapi_sdk"

OUTSIDE_ALL: frozenset[str] = frozenset({"tempest_agents.mcp", "tempest_common.mypy"})
"""Modules the ``[all]`` extra cannot import: ``fastmcp`` is an extra of its
own, and the mypy plugin is loaded by the consumer's mypy. Not checked."""


def sibling_imports(root: Path) -> Iterator[tuple[Path, str, str]]:
    """List the names imported from another ``tempest_*`` package.

    Args:
        root (Path): Directory of the SDK package.

    Yields:
        tuple[Path, str, str]: The file, the module and the name.
    """
    for path in sorted(root.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ImportFrom) or node.level or not node.module:
                continue
            package = node.module.partition(".")[0]
            if package.startswith("tempest_") and package != SDK:
                for alias in node.names:
                    yield path, node.module, alias.name


def problem(module: str, name: str) -> str | None:
    """Import one name.

    Args:
        module (str): Dotted module it comes from.
        name (str): The attribute or submodule, or ``*`` for the module alone.

    Returns:
        str | None: Why it does not resolve, or ``None``.
    """
    try:
        found = import_module(module)
        if name == "*" or hasattr(found, name):
            return None
        import_module(f"{module}.{name}")
    except ImportError as error:
        return f"from {module} import {name}: {error}"
    return None


def main() -> int:
    """Print every name that does not resolve.

    Returns:
        int: ``1`` when there is one, ``0`` otherwise.
    """
    spec = find_spec(SDK)
    if spec is None or spec.origin is None:
        print(f"{SDK} is not installed")
        return 1
    root = Path(spec.origin).parent
    checked = 0
    broken: list[str] = []
    for path, module, name in sibling_imports(root):
        if module in OUTSIDE_ALL:
            continue
        checked += 1
        reason = problem(module, name)
        if reason is not None:
            broken.append(f"{path.relative_to(root)}: {reason}")
    print("\n".join(broken) or f"Sibling imports OK · {checked} names")
    return int(bool(broken) or checked == 0)


if __name__ == "__main__":
    sys.exit(main())

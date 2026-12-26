"""Print the test files a change can reach, for ``make test-changed``.

The full suite takes minutes; most edits reach a few files of it. This follows
the imports, from every test file down to the modules it loads, and keeps the
test files that reach something that changed since the merge base with
``origin/main`` (committed, staged, unstaged or untracked).

* ``from package import Name`` is followed to the module that defines ``Name``,
  so a test that uses one name of a package is not tied to all of it.
* A dotted module name inside a string counts as an import: subprocess scripts,
  ``monkeypatch.setattr("a.b.c", ...)`` and lazy ``__init__`` tables name
  modules that way.
* Only test files within :data:`DEPTH` imports of the change run, plus the
  folder of tests named after its area. Everything ends up importing the core,
  so an unlimited walk picked 793 of the 1049 files for a one-line change in a
  middleware. ``--depth 0`` removes the limit.
* The guards at the root of ``tests/`` always run: they read the repository
  rather than import it.
* A file that changes how everything runs (:data:`EVERYTHING`) prints ``tests``,
  the whole suite.

Blind spot: a test further than :data:`DEPTH` imports away, a module reached
only through a name computed at run time, and a data file read by path are not
seen, except for the directories in :data:`DATA_OWNERS`. That is why this is
the loop while editing, and ``make check`` is still what a merge and a release need.
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path

ROOT: Path = Path(__file__).resolve().parent.parent
PACKAGE: str = "tempest_fastapi_sdk"
TESTS: str = "tests"

DEPTH: int = 2
"""How many imports away from the change a test file may be."""

EVERYTHING: tuple[str, ...] = (
    "pyproject.toml",
    "uv.lock",
    "tests/conftest.py",
)
"""Files whose change can alter any test."""

DATA_OWNERS: tuple[tuple[str, str], ...] = (
    (f"{PACKAGE}/cli/_templates/", "tests/cli"),
    (f"{PACKAGE}/admin/", "tests/admin"),
    ("vendor/", "tests/openapi"),
)
"""Data that is read by path, and the tests that read it."""

DOTTED: re.Pattern[str] = re.compile(rf"\b(?:{PACKAGE}|{TESTS})(?:\.\w+)+")


def module_name(path: Path) -> str:
    """Return the dotted name of a file.

    Args:
        path (Path): File, relative to the repository.

    Returns:
        str: The module name; a package for an ``__init__.py``.
    """
    parts = path.with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


class Imports:
    """What each module of the package and of the tests loads."""

    def __init__(self, root: Path) -> None:
        """Parse every Python file once.

        Args:
            root (Path): Repository root.
        """
        self.files: dict[str, Path] = {
            module_name(path.relative_to(root)): path.relative_to(root)
            for top in (PACKAGE, TESTS)
            for path in (root / top).rglob("*.py")
        }
        self.trees: dict[str, tuple[ast.Module, str]] = {}
        for name, path in self.files.items():
            source = (root / path).read_text(encoding="utf-8")
            self.trees[name] = (ast.parse(source), source)
        self.exports: dict[str, dict[str, tuple[str, str]]] = {
            name: self._exports(name)
            for name, path in self.files.items()
            if path.name == "__init__.py"
        }
        self.edges: dict[str, set[str]] = {
            name: self._loads(name) for name in self.files
        }

    def _absolute(self, node: ast.ImportFrom, importer: str) -> str:
        """Resolve the module of a ``from`` import, relative ones included.

        Args:
            node (ast.ImportFrom): The statement.
            importer (str): Module it is in.

        Returns:
            str: Dotted name.
        """
        if not node.level:
            return node.module or ""
        parts = importer.split(".")
        if self.files[importer].name != "__init__.py":
            parts = parts[:-1]
        parts = parts[: len(parts) - node.level + 1]
        return ".".join([*parts, *([node.module] if node.module else [])])

    def _exports(self, package: str) -> dict[str, tuple[str, str]]:
        """Map each name a package re-exports to where it takes it from.

        Args:
            package (str): Dotted name of the package.

        Returns:
            dict[str, tuple[str, str]]: Name → (module, name there).
        """
        found: dict[str, tuple[str, str]] = {}
        for node in ast.walk(self.trees[package][0]):
            if isinstance(node, ast.ImportFrom):
                source = self._absolute(node, package)
                for alias in node.names:
                    found[alias.asname or alias.name] = (source, alias.name)
        return found

    def _defining(self, module: str, name: str) -> str | None:
        """Follow re-exports to the module that defines a name.

        Args:
            module (str): Where the name is imported from.
            name (str): The name.

        Returns:
            str | None: The module, or ``None`` outside the repository.
        """
        seen: set[tuple[str, str]] = set()
        while (module, name) not in seen:
            seen.add((module, name))
            if f"{module}.{name}" in self.files:
                return f"{module}.{name}"
            target = self.exports.get(module, {}).get(name)
            if target is None:
                break
            if target[0] not in self.files:
                return module
            module, name = target
        return module if module in self.files else None

    def _loads(self, module: str) -> set[str]:
        """Return the modules a file names, in code or in a string.

        Args:
            module (str): The file's dotted name.

        Returns:
            set[str]: Modules of the repository. A package's own re-exports are
            left out: whoever imports one is linked to its definition.
        """
        tree, source = self.trees[module]
        is_package = self.files[module].name == "__init__.py"
        found: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.update(a.name for a in node.names if a.name in self.files)
            elif isinstance(node, ast.ImportFrom) and not is_package:
                origin = self._absolute(node, module)
                for alias in node.names:
                    target = self._defining(origin, alias.name)
                    if target is not None:
                        found.add(target)
                    if origin in self.files:
                        found.add(origin)
        if not is_package:
            for text in DOTTED.findall(source):
                parts = text.split(".")
                while parts and ".".join(parts) not in self.files:
                    parts.pop()
                if len(parts) > 1:
                    found.add(".".join(parts))
        return found - {module}

    def reached_from(self, changed: set[str], depth: int) -> set[str]:
        """Return the modules that load one of these.

        Args:
            changed (set[str]): Dotted names.
            depth (int): How many imports away to look; ``0`` for any distance.

        Returns:
            set[str]: The modules, ``changed`` included.
        """
        users: dict[str, set[str]] = {}
        for name, targets in self.edges.items():
            for target in targets:
                users.setdefault(target, set()).add(name)
        reached = set(changed)
        border = set(changed)
        steps = 0
        while border and (depth == 0 or steps < depth):
            steps += 1
            border = {u for name in border for u in users.get(name, ())} - reached
            reached |= border
        return reached


def select(root: Path, changed: list[str], depth: int = DEPTH) -> list[str]:
    """Choose the test files to run.

    Args:
        root (Path): Repository root.
        changed (list[str]): Changed paths, relative to it.
        depth (int): Passed to :meth:`Imports.reached_from`.

    Returns:
        list[str]: Paths for pytest, sorted. ``["tests"]`` for the whole
        suite, and nothing when nothing changed.
    """
    if not changed:
        return []
    if any(path in EVERYTHING for path in changed):
        return [TESTS]
    imports = Imports(root)
    touched = {
        module_name(Path(path))
        for path in changed
        if path.endswith(".py") and path.startswith((f"{PACKAGE}/", f"{TESTS}/"))
    }
    chosen = {
        str(imports.files[name])
        for name in imports.reached_from(touched, depth)
        if name in imports.files and imports.files[name].name.startswith("test_")
    }
    chosen.update(str(p.relative_to(root)) for p in (root / TESTS).glob("test_*.py"))
    for name in touched:
        parts = name.split(".")
        area = root / TESTS / parts[1] if len(parts) > 1 else root
        if parts[0] == PACKAGE and area != root and area.is_dir():
            chosen.update(str(p.relative_to(root)) for p in area.rglob("test_*.py"))
    for prefix, owner in DATA_OWNERS:
        if any(p.startswith(prefix) and not p.endswith(".py") for p in changed):
            chosen.add(owner)
    return sorted(chosen)


def changed_paths(root: Path, base: str) -> list[str]:
    """List what differs from the merge base, uncommitted work included.

    Args:
        root (Path): Repository root.
        base (str): Branch to compare with.

    Returns:
        list[str]: Paths relative to ``root``.
    """

    def git(*args: str) -> str:
        """Run a git command.

        Args:
            *args (str): Its arguments.

        Returns:
            str: Standard output.
        """
        return subprocess.run(
            ["git", *args], cwd=root, check=True, capture_output=True, text=True
        ).stdout

    fork = git("merge-base", base, "HEAD").strip()
    listed = git("diff", "--name-only", "--no-renames", fork).splitlines()
    listed += git("ls-files", "--others", "--exclude-standard").splitlines()
    return sorted(set(listed))


def main() -> int:
    """Print the chosen files, one per line, and say how many on stderr.

    Returns:
        int: Process exit code.
    """
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--depth", type=int, default=DEPTH)
    options = parser.parse_args()
    changed = changed_paths(ROOT, options.base)
    chosen = select(ROOT, changed, options.depth)
    print("\n".join(chosen))
    print(f"{len(changed)} changed, {len(chosen)} test paths", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

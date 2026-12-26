"""Remember which commits passed ``make check``, so a release can skip a repeat.

``make check`` on the pull request and again inside ``make release`` ran the
same tests on the same files. ``make check`` records the git tree it tested;
``make release`` asks whether the tree it starts from is one of them, and only
then runs the short gate over the version bump.

A git tree names the content of every tracked file, ``uv.lock`` included, so a
merge commit whose files equal the tested branch matches, and any other edit
does not. A run on a dirty working tree records nothing.

``make test-matrix`` uses the same record, one entry per Python version, to skip
a version this tree already passed on, the one ``make check`` used included.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT: Path = Path(__file__).resolve().parent.parent
KEPT: int = 200
"""How many entries the record keeps."""


def git(root: Path, *args: str) -> str:
    """Run a git command.

    Args:
        root (Path): Repository.
        *args (str): Its arguments.

    Returns:
        str: Standard output, stripped.
    """
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()


def record_path(root: Path) -> Path:
    """Return the record's path, shared by every worktree and never committed.

    Args:
        root (Path): Repository.

    Returns:
        Path: A file inside the common git directory.
    """
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common) / "tested-trees"


def current(root: Path) -> str | None:
    """Return the tree of ``HEAD``.

    Args:
        root (Path): Repository.

    Returns:
        str | None: Its hash, or ``None`` when the working tree differs.
    """
    if git(root, "status", "--porcelain"):
        return None
    return git(root, "rev-parse", "HEAD^{tree}")


def entry(tree: str, python: str | None) -> str:
    """Name one line of the record.

    Args:
        tree (str): The tested tree.
        python (str | None): ``X.Y`` for the suite on that version alone;
            ``None`` for the whole ``make check``.

    Returns:
        str: The line.
    """
    return tree if python is None else f"{tree}@{python}"


def passed(root: Path, python: str | None = None) -> bool:
    """Tell whether the current tree passed ``make check``, or one version's suite.

    Args:
        root (Path): Repository.
        python (str | None): ``X.Y`` to ask about the suite on that version.

    Returns:
        bool: ``True`` when it is in the record.
    """
    tree = current(root)
    path = record_path(root)
    return (
        tree is not None
        and path.exists()
        and entry(tree, python) in path.read_text().split()
    )


def remember(root: Path, started: str, python: str | None = None) -> bool:
    """Record a tree, unless the files changed while the tests ran.

    Args:
        root (Path): Repository.
        started (str): What :func:`current` returned before the tests; empty
            for a dirty tree.
        python (str | None): ``X.Y`` when only that version's suite ran.

    Returns:
        bool: Whether it was recorded.
    """
    if not started or current(root) != started:
        return False
    path = record_path(root)
    known = path.read_text().split() if path.exists() else []
    new = entry(started, python)
    kept = [line for line in known if line != new][-(KEPT - 1) :]
    path.write_text("\n".join([*kept, new]) + "\n")
    return True


def main(arguments: list[str]) -> int:
    """Answer the Makefile.

    Args:
        arguments (list[str]): ``current``, ``passed [X.Y]`` or
            ``remember <tree> [X.Y]``. Without a version, ``remember`` records
            both the whole gate and the suite on the running interpreter.

    Returns:
        int: ``0`` for yes, ``1`` for no, ``2`` for a wrong call.
    """
    if arguments == ["current"]:
        print(current(ROOT) or "")
        return 0
    if arguments[:1] == ["passed"] and len(arguments) <= 2:
        return 0 if passed(ROOT, *arguments[1:]) else 1
    if arguments[:1] == ["remember"] and len(arguments) == 3:
        remember(ROOT, arguments[1], arguments[2])
        return 0
    if arguments[:1] == ["remember"] and len(arguments) <= 2:
        started = arguments[1] if len(arguments) == 2 else ""
        remember(ROOT, started)
        remember(ROOT, started, f"{sys.version_info.major}.{sys.version_info.minor}")
        return 0
    print(
        "usage: tested_tree.py current | passed [X.Y] | remember <tree> [X.Y]",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

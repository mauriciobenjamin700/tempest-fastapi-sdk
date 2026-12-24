"""``MIG*`` checks of ``tempest lint-layers``: the Alembic revision graph.

Two branches that each add a migration on top of the same revision do not
conflict in git, and the merged tree has two heads that nothing notices until
``upgrade head`` fails in the deploy. These checks read the revision files with
:mod:`ast`: no database, no ``DATABASE_URL``, no import of the project.

What they cannot see, because of that: a ``create_all`` reached through a
function the migration imports, and a revision whose ``down_revision`` is
computed, which is reported as unreadable instead of guessed.
"""

from __future__ import annotations

import ast
import configparser
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from tempest_fastapi_sdk.cli._layer_lint_exceptions import _apply_exceptions
from tempest_fastapi_sdk.cli._layer_lint_rules import LayerFinding
from tempest_fastapi_sdk.cli._layer_lint_scan import _parse, find_exceptions_file

if TYPE_CHECKING:
    from alembic.config import Config

MIGRATION_RULES: frozenset[str] = frozenset({"MIG001", "MIG002", "MIG003"})
"""The codes this module reports."""

ALEMBIC_INI: str = "alembic.ini"
"""Alembic's configuration file, at the project root."""

METADATA_DDL: frozenset[str] = frozenset({"create_all", "drop_all"})
"""``MetaData`` methods whose effect follows the models, not the revision."""


@dataclass(frozen=True)
class _Revision:
    """What one revision file declares.

    Attributes:
        path (Path): The file.
        line (int): Line of its ``down_revision`` (of ``revision``, when it
            declares none).
        revision (str): The revision id.
        parents (tuple[str, ...]): The ids in ``down_revision``; empty for a
            root, more than one for a merge.
    """

    path: Path
    line: int
    revision: str
    parents: tuple[str, ...]


def _alembic_config(root: Path) -> Config | None:
    """Load the project's Alembic configuration without running it.

    Args:
        root (Path): The project root.

    Returns:
        Config | None: The configuration of ``alembic.ini`` and/or
        ``[tool.alembic]``, or ``None`` when the project has neither.

    Raises:
        configparser.Error: When ``alembic.ini`` does not parse.
        tomllib.TOMLDecodeError: When ``pyproject.toml`` does not parse.
    """
    from alembic.config import Config

    ini = root / ALEMBIC_INI
    pyproject = root / "pyproject.toml"
    toml = str(pyproject) if pyproject.is_file() else None
    config = Config(str(ini) if ini.is_file() else None, toml_file=toml)
    return config if config.get_alembic_option("script_location") else None


def _resolved(root: Path, location: str) -> Path:
    """Turn a configured location into a directory.

    Args:
        root (Path): The project root relative paths start from.
        location (str): A path, or Alembic's ``package:directory`` form,
            which is read as a path so that the package is not imported.

    Returns:
        Path: The directory, which may not exist.
    """
    package, separator, directory = location.partition(":")
    if separator and not Path(location).is_absolute():
        return root.joinpath(*package.split("."), directory)
    return root / location


def version_directories(root: Path) -> list[Path]:
    """List the directories Alembic reads this project's revisions from.

    Args:
        root (Path): The project root.

    Returns:
        list[Path]: The existing directories. Empty when the project has no
        Alembic configuration, or none of its directories exists yet.

    Raises:
        configparser.Error: When ``alembic.ini`` does not parse.
        tomllib.TOMLDecodeError: When ``pyproject.toml`` does not parse.
    """
    config = _alembic_config(root)
    if config is None:
        return []
    scripts = config.get_alembic_option("script_location") or ""
    locations = config.get_version_locations_list() or [f"{scripts}/versions"]
    directories = [_resolved(root, location) for location in locations]
    if config.get_alembic_boolean_option("recursive_version_locations"):
        directories = [
            nested
            for directory in directories
            for nested in (
                directory,
                *(path for path in sorted(directory.rglob("*")) if path.is_dir()),
            )
            if nested.name != "__pycache__"
        ]
    return [directory for directory in directories if directory.is_dir()]


def _module_values(module: ast.Module) -> dict[str, ast.expr]:
    """Map the names assigned at module level to their values.

    Args:
        module (ast.Module): The parsed revision file.

    Returns:
        dict[str, ast.expr]: The last value of each name, annotated or not.
    """
    values: dict[str, ast.expr] = {}
    for statement in module.body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    values[target.id] = statement.value
        elif (
            isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and statement.value is not None
        ):
            values[statement.target.id] = statement.value
    return values


def _identifiers(value: ast.expr | None) -> tuple[str, ...] | None:
    """Read a ``revision`` / ``down_revision`` value.

    Args:
        value (ast.expr | None): The assigned expression.

    Returns:
        tuple[str, ...] | None: The ids, empty for ``None``, or ``None``
        when the value is not a literal of that shape.
    """
    if value is None:
        return ()
    try:
        literal = ast.literal_eval(value)
    except (ValueError, TypeError, SyntaxError):
        return None
    if literal is None:
        return ()
    if isinstance(literal, str):
        return (literal,)
    if isinstance(literal, (tuple, list, set, frozenset)):
        names = [name for name in literal if isinstance(name, str)]
        return tuple(names) if len(names) == len(literal) else None
    return None


def _metadata_ddl(path: Path, module: ast.Module) -> Iterator[LayerFinding]:
    """Report each ``create_all`` / ``drop_all`` of a revision (``MIG003``).

    The attribute is enough, called or not: ``run_sync(metadata.create_all)``
    hands it over without a call.

    Args:
        path (Path): The revision file.
        module (ast.Module): Its syntax tree.

    Yields:
        LayerFinding: One per reference.
    """
    for node in ast.walk(module):
        if isinstance(node, ast.Attribute) and node.attr in METADATA_DDL:
            verb = "creates" if node.attr == "create_all" else "drops"
            yield LayerFinding(
                path=path,
                line=node.lineno,
                code="MIG003",
                subject=node.attr,
                message=(
                    f"`{node.attr}` {verb} the tables of today's models, not the "
                    f"ones of this revision, so on an empty database the "
                    f"revisions after it find a schema they did not expect "
                    f"(duplicate table). Write the operations out "
                    f"(`op.create_table(...)`)."
                ),
            )


def _broken_links(revisions: dict[str, _Revision]) -> Iterator[LayerFinding]:
    """Report the revisions whose parent no file defines (``MIG002``).

    Args:
        revisions (dict[str, _Revision]): Every revision by id.

    Yields:
        LayerFinding: One per missing parent.
    """
    for item in revisions.values():
        for parent in item.parents:
            if parent not in revisions:
                yield LayerFinding(
                    path=item.path,
                    line=item.line,
                    code="MIG002",
                    subject=item.revision,
                    message=(
                        f"revision `{item.revision}` follows `{parent}`, which no "
                        f"revision file defines, so neither it nor what comes "
                        f"after it can be reached. Restore the file of `{parent}`, "
                        f"or point `down_revision` at an existing revision."
                    ),
                )


def _reachable(revisions: dict[str, _Revision]) -> set[str]:
    """Collect the revisions that ``upgrade`` can get to from an empty database.

    Args:
        revisions (dict[str, _Revision]): Every revision by id.

    Returns:
        set[str]: The ids whose whole ancestry exists and ends in a root.
    """
    reached: set[str] = set()
    grew = True
    while grew:
        found = {
            item.revision
            for item in revisions.values()
            if item.revision not in reached and reached.issuperset(item.parents)
        }
        reached |= found
        grew = bool(found)
    return reached


def _cycle(revisions: dict[str, _Revision], reached: set[str]) -> list[_Revision]:
    """Find the revisions that follow each other in a circle.

    Args:
        revisions (dict[str, _Revision]): Every revision by id.
        reached (set[str]): What :func:`_reachable` returned.

    Returns:
        list[_Revision]: The revisions of the cycle, empty without one. What
        merely comes before a missing parent or after the cycle is left out.
    """
    suspects = {name for name in revisions if name not in reached}
    shrank = True
    while shrank:
        parents = {parent for name in suspects for parent in revisions[name].parents}
        kept = {
            name
            for name in suspects
            if name in parents and suspects.intersection(revisions[name].parents)
        }
        shrank = kept != suspects
        suspects = kept
    return [revisions[name] for name in sorted(suspects)]


def _several_heads(
    revisions: dict[str, _Revision], reached: set[str]
) -> LayerFinding | None:
    """Report a graph that ends in more than one revision (``MIG001``).

    Args:
        revisions (dict[str, _Revision]): Every revision by id.
        reached (set[str]): What :func:`_reachable` returned. An unreachable
            chain is ``MIG002``'s, and merging it would be the wrong fix.

    Returns:
        LayerFinding | None: The finding, on the versions directory.
    """
    followed = {parent for item in revisions.values() for parent in item.parents}
    heads = [revisions[name] for name in sorted(reached) if name not in followed]
    if len(heads) < 2:
        return None
    named = ", ".join(f"`{head.revision}` ({head.path.name})" for head in heads)
    ids = " ".join(head.revision for head in heads)
    return LayerFinding(
        path=heads[0].path.parent,
        line=1,
        code="MIG001",
        message=(
            f"{len(heads)} heads: {named}. `upgrade head` refuses to choose "
            f"between them. Join them in a merge revision (`alembic merge -m "
            f'"merge heads" {ids}`), or, if one was not applied anywhere yet, '
            f"point its `down_revision` at the other."
        ),
    )


def _read_revisions(
    directories: Iterable[Path],
) -> tuple[dict[str, _Revision], list[LayerFinding], bool]:
    """Read every revision file of the versions directories.

    Args:
        directories (Iterable[Path]): What :func:`version_directories` found.

    Returns:
        tuple[dict[str, _Revision], list[LayerFinding], bool]: The revisions
        by id, the findings about single files, and whether every file could
        be read, without which the graph is not worth judging.
    """
    revisions: dict[str, _Revision] = {}
    findings: list[LayerFinding] = []
    complete = True
    for directory in directories:
        for path in sorted(directory.glob("*.py")):
            parsed = _parse(path)
            values = _module_values(parsed.tree) if parsed is not None else {}
            if parsed is None or "revision" not in values:
                continue
            findings.extend(_metadata_ddl(path, parsed.tree))
            down = values.get("down_revision")
            line = (down or values["revision"]).lineno
            own = _identifiers(values["revision"])
            parents = _identifiers(down)
            if own is None or len(own) != 1 or parents is None:
                complete = False
                findings.append(
                    LayerFinding(
                        path=path,
                        line=line,
                        code="MIG002",
                        message=(
                            "`revision` and `down_revision` must be literals for "
                            "the graph to be read without importing the project."
                        ),
                    )
                )
                continue
            if own[0] in revisions:
                findings.append(
                    LayerFinding(
                        path=path,
                        line=line,
                        code="MIG002",
                        subject=own[0],
                        message=(
                            f"revision `{own[0]}` is also defined in "
                            f"{revisions[own[0]].path.name}; Alembic keeps one of "
                            f"the two and never runs the other. Give this file "
                            f"its own id."
                        ),
                    )
                )
                continue
            revisions[own[0]] = _Revision(path, line, own[0], parents)
    return revisions, findings, complete


def _check_migrations(root: Path) -> Iterator[LayerFinding]:
    """Run the ``MIG*`` rules over a project's revision files.

    Args:
        root (Path): The project root.

    Yields:
        LayerFinding: Every violation. Nothing for a project without an
        Alembic configuration, or with one and no revision yet.
    """
    try:
        directories = version_directories(root)
    except (configparser.Error, tomllib.TOMLDecodeError) as exc:
        yield LayerFinding(
            path=root / ALEMBIC_INI,
            line=1,
            code="MIG002",
            message=f"the Alembic configuration cannot be read: {exc}",
        )
        return
    revisions, findings, complete = _read_revisions(directories)
    yield from findings
    if not complete:
        return
    yield from _broken_links(revisions)
    reached = _reachable(revisions)
    cycle = _cycle(revisions, reached)
    if cycle:
        names = ", ".join(f"`{item.revision}` ({item.path.name})" for item in cycle)
        yield LayerFinding(
            path=cycle[0].path,
            line=cycle[0].line,
            code="MIG002",
            subject=cycle[0].revision,
            message=(
                f"revisions follow each other in a circle: {names}. None of them "
                f"can be reached; one `down_revision` has to point outside."
            ),
        )
    heads = _several_heads(revisions, reached)
    if heads is not None:
        yield heads


def lint_migrations(root: Path) -> list[LayerFinding]:
    """Run only the ``MIG*`` rules, honoring the declared exceptions.

    Args:
        root (Path): The project root, where ``alembic.ini`` is.

    Returns:
        list[LayerFinding]: Every violation not excused in the project's
        ``tests/architecture_exceptions.py``, sorted by file and line, plus
        ``EXC001`` / ``EXC002`` for its unusable and stale entries.
    """
    findings = [*_check_migrations(root)]
    exceptions_file = find_exceptions_file(root)
    if exceptions_file is not None:
        findings = _apply_exceptions(findings, exceptions_file, MIGRATION_RULES)
    return sorted(findings, key=lambda item: (str(item.path), item.line, item.code))


__all__: list[str] = [
    "ALEMBIC_INI",
    "METADATA_DDL",
    "MIGRATION_RULES",
    "lint_migrations",
    "version_directories",
]

"""Read and apply the exceptions a project declares for ``lint-layers``."""

from __future__ import annotations

import ast
from collections.abc import Collection
from pathlib import Path

from tempest_fastapi_sdk.cli._layer_lint_rules import (
    EXCEPTIONS_NAME,
    RULES,
    SUBJECT_SEPARATOR,
    DeclaredException,
    LayerFinding,
)
from tempest_fastapi_sdk.cli._layer_lint_scan import _parse


def _exceptions_dict(module: ast.Module) -> ast.Dict | None:
    """Return the dict literal assigned to :data:`EXCEPTIONS_NAME`.

    Args:
        module (ast.Module): The parsed exceptions file.

    Returns:
        ast.Dict | None: The literal of the last module-level assignment,
        annotated or not; ``None`` when the name is never bound to one.
    """
    found: ast.Dict | None = None
    for statement in module.body:
        if isinstance(statement, ast.Assign):
            targets: list[ast.expr] = statement.targets
            value: ast.expr | None = statement.value
        elif isinstance(statement, ast.AnnAssign):
            targets, value = [statement.target], statement.value
        else:
            continue
        if any(
            isinstance(target, ast.Name) and target.id == EXCEPTIONS_NAME
            for target in targets
        ):
            found = value if isinstance(value, ast.Dict) else None
    return found


def _invalid_entry(path: Path, line: int, message: str) -> LayerFinding:
    """Build the ``EXC001`` finding for an entry the checker cannot use.

    Args:
        path (Path): The exceptions file.
        line (int): The offending line.
        message (str): What is wrong and what to change.

    Returns:
        LayerFinding: The finding.
    """
    return LayerFinding(path=path, line=line, code="EXC001", message=message)


def _parse_entry(
    path: Path, key: ast.expr | None, value: ast.expr
) -> DeclaredException | LayerFinding:
    """Turn one dict entry into a :class:`DeclaredException`.

    Args:
        path (Path): The exceptions file.
        key (ast.expr | None): The entry key (``None`` for ``**spread``).
        value (ast.expr): The entry value.

    Returns:
        DeclaredException | LayerFinding: The entry, or the ``EXC001``
        finding saying why it cannot be used.
    """
    if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
        line = value.lineno if key is None else key.lineno
        return _invalid_entry(
            path, line, f"every key of {EXCEPTIONS_NAME} is a string literal."
        )
    raw = key.value
    code, _, target = raw.partition(" ")
    target = target.strip()
    file, _, subject = target.partition(SUBJECT_SEPARATOR)
    if not file:
        return _invalid_entry(
            path,
            key.lineno,
            f"`{raw}` is not `<CODE> <path>` or `<CODE> <path>::<subject>`.",
        )
    if code not in RULES or code.startswith("EXC"):
        known = ", ".join(name for name in RULES if not name.startswith("EXC"))
        return _invalid_entry(
            path, key.lineno, f"`{raw}`: unknown rule code `{code}`; known: {known}."
        )
    if (
        not isinstance(value, ast.Constant)
        or not isinstance(value.value, str)
        or not value.value.strip()
    ):
        return _invalid_entry(
            path,
            key.lineno,
            f"`{raw}` needs a reason: a non-empty string literal saying why the "
            f"exception stands.",
        )
    return DeclaredException(
        key=raw,
        code=code,
        path=file.strip(),
        subject=subject.strip() or None,
        reason=value.value.strip(),
        line=key.lineno,
    )


def read_exceptions(
    path: Path,
) -> tuple[list[DeclaredException], list[LayerFinding]]:
    """Read the declared exceptions of a project without importing it.

    Args:
        path (Path): The exceptions file (:func:`find_exceptions_file`).

    Returns:
        tuple[list[DeclaredException], list[LayerFinding]]: The usable
        entries, and one ``EXC001`` finding per entry (or file) that is
        not usable. A key written twice keeps the first entry.
    """
    parsed = _parse(path)
    if parsed is None:
        return [], [_invalid_entry(path, 1, "the exceptions file does not parse.")]
    literal = _exceptions_dict(parsed.tree)
    if literal is None:
        return [], [
            _invalid_entry(
                path,
                1,
                f"no `{EXCEPTIONS_NAME}: dict[str, str] = {{...}}` dict literal "
                f"at module level.",
            )
        ]
    entries: list[DeclaredException] = []
    problems: list[LayerFinding] = []
    seen: set[str] = set()
    for key, value in zip(literal.keys, literal.values, strict=True):
        entry = _parse_entry(path, key, value)
        if isinstance(entry, LayerFinding):
            problems.append(entry)
        elif entry.key in seen:
            problems.append(
                _invalid_entry(path, entry.line, f"`{entry.key}` is declared twice.")
            )
        else:
            seen.add(entry.key)
            entries.append(entry)
    return entries, problems


def _relative(path: Path, root: Path) -> str | None:
    """Return a finding path relative to the project root, POSIX.

    Args:
        path (Path): The finding's path.
        root (Path): The project root.

    Returns:
        str | None: The relative path, or ``None`` outside ``root``.
    """
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def _apply_exceptions(
    findings: list[LayerFinding], exceptions_file: Path, selected: Collection[str]
) -> list[LayerFinding]:
    """Drop the findings a declared exception excuses.

    Args:
        findings (list[LayerFinding]): The findings of the selected rules.
        exceptions_file (Path): The project's exceptions file.
        selected (Collection[str]): The rule codes this run reports; an
            entry for any other code is neither applied nor reported stale.

    Returns:
        list[LayerFinding]: The findings no entry excuses, plus ``EXC001``
        for each unusable entry and ``EXC002`` for each selected entry
        that excused nothing.
    """
    root = exceptions_file.parent.parent
    entries, problems = read_exceptions(exceptions_file)
    entries = [entry for entry in entries if entry.code in selected]
    used: set[str] = set()
    kept: list[LayerFinding] = []
    for finding in findings:
        relative = _relative(finding.path, root)
        match = next(
            (
                entry
                for entry in entries
                if relative is not None and entry.matches(finding, relative)
            ),
            None,
        )
        if match is None:
            kept.append(finding)
        else:
            used.add(match.key)
    stale = [
        LayerFinding(
            path=exceptions_file,
            line=entry.line,
            code="EXC002",
            subject=entry.key,
            message=(
                f"`{entry.key}` matches no finding; the code it excused is "
                f"gone or moved — delete the entry, or fix its path."
            ),
        )
        for entry in entries
        if entry.key not in used
    ]
    return [*kept, *problems, *stale]

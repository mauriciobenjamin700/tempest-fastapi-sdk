"""Report, fix and summary of ``tempest openapi-errors`` (#1097).

The command used to end on two lines that could contradict each other —
``21 route(s) with drift`` followed by a green ``Nothing to fix`` — and its
exit code after ``--fix`` ignored what was left. Everything the command
prints after the per-route report now comes from here, and it ends on one
summary whose ``Result:`` line and exit code are computed from the same
numbers:

.. code-block:: text

    Fixed:     3 undocumented added, 18 unreachable removed, 1 undefined imported
    Remaining: 2 unreachable kept (incomplete analysis), 0 unresolved
    Result:    2 problem(s) left — see above.

Green only when nothing is left.
"""

from __future__ import annotations

import ast
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import typer

from tempest_fastapi_sdk.cli import openapi_fix
from tempest_fastapi_sdk.cli._openapi_errors_ast import _route_of
from tempest_fastapi_sdk.cli.openapi_errors import (
    RouteFinding,
    class_definitions,
    exception_locations,
    module_bindings,
    undefined_declarations,
)
from tempest_fastapi_sdk.cli.openapi_fix import (
    DirtyWorkingTreeError,
    FilePlan,
    ensure_clean_worktree,
    normalize,
    plan_file,
    render_file,
    sdk_exception_names,
    unified_diff,
)

NO_DRIFT: str = "No drift — every route documents exactly what it raises."
"""The one green line: printed only when nothing is left to report."""


@dataclass(slots=True)
class FixTally:
    """What one ``--fix`` run did and what it left.

    Attributes:
        added (int): Undocumented names written into a declaration.
        removed (int): Unreachable names taken out.
        undefined_imported (int): Undefined names given an import.
        undefined_removed (int): Undefined names taken out because they
            resolve nowhere.
        kept_incomplete (int): Unreachable names kept because the route's
            analysis was incomplete.
        kept_by_flag (int): Unreachable names kept under
            ``--keep-unreachable``.
        unresolved (int): Undocumented names that could not be imported.
        unwritten (list[Path]): Files whose rewrite failed the safety check
            and were left untouched.
    """

    added: int = 0
    removed: int = 0
    undefined_imported: int = 0
    undefined_removed: int = 0
    kept_incomplete: int = 0
    kept_by_flag: int = 0
    unresolved: int = 0
    unwritten: list[Path] = field(default_factory=list)

    def take(self, plan: FilePlan) -> None:
        """Add one file's plan to the tally.

        Args:
            plan (FilePlan): The plan of one file.
        """
        self.added += len(plan.added)
        self.removed += len(plan.removed)
        self.undefined_imported += len(plan.undefined_imported)
        self.undefined_removed += len(plan.undefined_removed)
        self.unresolved += len(plan.unresolved)
        for _, names, reason in plan.kept:
            if reason.startswith("incomplete"):
                self.kept_incomplete += len(names)
            else:
                self.kept_by_flag += len(names)

    def left(self, *, allow_unreachable: bool) -> int:
        """Count the problems that fail the run.

        Args:
            allow_unreachable (bool): Whether a kept ``unreachable`` name is
                a warning (``--allow-unreachable``) rather than a failure.

        Returns:
            int: The failing problems still in the tree.
        """
        kept = 0 if allow_unreachable else self.kept_incomplete + self.kept_by_flag
        return kept + self.unresolved + len(self.unwritten)


def print_findings(findings: Sequence[RouteFinding]) -> tuple[int, int, int]:
    """Print the per-route report.

    Args:
        findings (Sequence[RouteFinding]): The routes with drift.

    Returns:
        tuple[int, int, int]: Totals of undocumented, unreachable and
        undefined names.
    """
    totals = [0, 0, 0]
    for finding in findings:
        typer.secho(
            f"{finding.location}  {finding.route.method} {finding.route.path}",
            fg="cyan",
        )
        if finding.undocumented:
            totals[0] += len(finding.undocumented)
            typer.secho(f"  undocumented: {', '.join(finding.undocumented)}", fg="red")
        if finding.unreachable:
            totals[1] += len(finding.unreachable)
            typer.secho(
                f"  unreachable:  {', '.join(finding.unreachable)}", fg="yellow"
            )
            if finding.incomplete:
                typer.secho(
                    f"  analysis:     incomplete ({', '.join(finding.incomplete)})",
                    fg="yellow",
                )
        if finding.undefined:
            totals[2] += len(finding.undefined)
            where = ", ".join(
                f"{name} ({finding.function.file}:{line})"
                for name, line in finding.undefined.items()
            )
            typer.secho(f"  undefined:    {where}", fg="red")
    return totals[0], totals[1], totals[2]


def print_report_summary(
    routes: int,
    totals: tuple[int, int, int],
    *,
    allow_unreachable: bool,
) -> int:
    """Print the summary of a run without ``--fix``.

    Args:
        routes (int): Routes with drift.
        totals (tuple[int, int, int]): Undocumented, unreachable and
            undefined totals.
        allow_unreachable (bool): Whether unreachable names are warnings.

    Returns:
        int: The problems that fail a ``--check`` run.
    """
    undocumented, unreachable, undefined = totals
    typer.secho(
        f"Found:     {routes} route(s) with drift — {undocumented} undocumented, "
        f"{unreachable} unreachable, {undefined} undefined",
    )
    typer.secho(
        f"Result:    {undocumented + unreachable + undefined} problem(s) left — "
        "see above; `--fix` repairs what the analysis proves.",
        fg="red",
    )
    return undocumented + undefined + (0 if allow_unreachable else unreachable)


def _still_undefined(source: str) -> list[str]:
    """Return the declared names a rewritten module still cannot resolve.

    Args:
        source (str): The rewritten module.

    Returns:
        list[str]: ``"Name:line"`` per undefined declaration; a single
        ``"SyntaxError: ..."`` entry when the source does not parse.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"SyntaxError: {exc.msg} (line {exc.lineno})"]
    bindings = module_bindings(tree)
    left: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        route = _route_of(node)
        if route is None:
            continue
        left.extend(
            f"{name}:{line}"
            for name, line in undefined_declarations(route, bindings).items()
        )
    return left


def _report_plan(plan: FilePlan) -> None:
    """Print what a file's plan keeps or cannot do.

    Args:
        plan (FilePlan): The plan of one file.
    """
    path = plan.path
    for label, names, reason in plan.kept:
        typer.secho(
            f"  = {path}  {label}  kept ({reason}): {', '.join(names)}",
            fg="yellow",
        )
    if plan.unresolved:
        typer.secho(
            f"  ! {path}: could not import {', '.join(sorted(set(plan.unresolved)))}"
            " — left out of the declaration; import and declare it by hand.",
            fg="yellow",
        )
    if plan.undefined_removed:
        typer.secho(
            f"  - {path}: {', '.join(sorted(set(plan.undefined_removed)))} "
            "resolve(s) nowhere — removed from the declaration.",
            fg="yellow",
        )


def apply_error_fixes(
    findings: Sequence[RouteFinding],
    targets: list[Path],
    root: Path,
    *,
    dry_run: bool,
    keep_unreachable: bool,
    allow_unreachable: bool,
) -> int:
    """Write (or preview) the fix and print its summary.

    ``ruff_runner`` is read off :mod:`~tempest_fastapi_sdk.cli.openapi_fix`
    at call time, so a test (or a caller) replacing it there is honoured.

    Every file is planned first; the clean working tree is required only when
    something would be written. Each rewritten file is parsed again and its
    declarations re-checked before it is written: a result that does not
    parse or still declares a name it cannot resolve is not written, and
    counts as left.

    Args:
        findings (Sequence[RouteFinding]): The routes the analyzer flagged.
        targets (list[Path]): The scanned source paths, used to locate the
            exception classes an import has to point at.
        root (Path): Project root, used to derive dotted import paths and to
            check the git working tree.
        dry_run (bool): Print the unified diff instead of writing.
        keep_unreachable (bool): Never remove an ``unreachable`` name.
        allow_unreachable (bool): A kept ``unreachable`` name does not fail
            the run.

    Returns:
        int: ``0`` when nothing failing is left, ``1`` otherwise. A dry run
        answers the same, since it previews the same write.

    Raises:
        typer.Exit: ``1`` when the working tree is dirty and something would
            be written, since a rewrite without a clean tree has no
            reviewable diff and no easy undo.
    """
    locations = exception_locations(targets)
    sdk_names = sdk_exception_names() - class_definitions(targets).keys()
    by_file: dict[Path, list[RouteFinding]] = {}
    for finding in findings:
        by_file.setdefault(finding.function.file, []).append(finding)

    tally = FixTally()
    plans: list[FilePlan] = []
    for path, group in sorted(by_file.items()):
        plan = plan_file(
            path,
            group,
            locations,
            root,
            sdk_names=sdk_names,
            remove_unreachable=not keep_unreachable,
        )
        plans.append(plan)
        _report_plan(plan)

    editing = [
        plan for plan in plans if plan.insertions or plan.replacements or plan.imports
    ]
    if editing and openapi_fix.ruff_runner() is None:
        typer.secho(
            "note: no working ruff found, so the new import stays where it was "
            "spliced and a long decorator is not wrapped. Run `tempest fix` "
            "afterwards to sort and format.",
            fg="yellow",
        )
    if editing and not dry_run:
        try:
            ensure_clean_worktree(root)
        except DirtyWorkingTreeError as exc:
            typer.secho(f"error: {exc}", fg="red", err=True)
            raise typer.Exit(1) from exc

    written = 0
    for plan in plans:
        if plan not in editing:
            tally.take(plan)
            continue
        before = plan.path.read_text(encoding="utf-8")
        try:
            after = normalize(render_file(plan), near=plan.path.parent)
        except ValueError as exc:
            problems = [str(exc)]
        else:
            problems = _still_undefined(after)
        if problems:
            typer.secho(
                f"  ! {plan.path}: rewrite refused ({'; '.join(problems)}) — "
                "file left as it was.",
                fg="red",
            )
            tally.unwritten.append(plan.path)
            continue
        tally.take(plan)
        if dry_run:
            typer.echo(unified_diff(plan.path, before, after, root), nl=False)
        else:
            plan.path.write_text(after, encoding="utf-8")
            typer.secho(f"  ~ {plan.path} ({len(plan.routes)} route(s))", fg="green")
            written += 1

    if dry_run:
        typer.secho("Dry run — nothing written.", fg="cyan")
    elif written:
        typer.secho(
            f"Wrote {written} file(s). Review with `git diff`, undo with "
            f"`git checkout -- .`.",
            fg="cyan",
        )
    return print_fix_summary(
        tally, dry_run=dry_run, allow_unreachable=allow_unreachable
    )


def print_fix_summary(
    tally: FixTally, *, dry_run: bool, allow_unreachable: bool
) -> int:
    """Print the ``Fixed:`` / ``Remaining:`` / ``Result:`` summary.

    Args:
        tally (FixTally): What the run did and left.
        dry_run (bool): Label the first line ``Would fix:``.
        allow_unreachable (bool): Kept ``unreachable`` names are warnings.

    Returns:
        int: The exit code — ``0`` when nothing failing is left.
    """
    fixed = (
        f"{tally.added} undocumented added, {tally.removed} unreachable removed, "
        f"{tally.undefined_imported} undefined imported"
    )
    if tally.undefined_removed:
        fixed += f", {tally.undefined_removed} undefined removed"
    remaining = f"{tally.kept_incomplete} unreachable kept (incomplete analysis)"
    if tally.kept_by_flag:
        remaining += f", {tally.kept_by_flag} unreachable kept (--keep-unreachable)"
    remaining += f", {tally.unresolved} unresolved"
    if tally.unwritten:
        remaining += f", {len(tally.unwritten)} file(s) not written"
    typer.secho(f"{'Would fix:' if dry_run else 'Fixed:    '} {fixed}")
    typer.secho(f"Remaining: {remaining}")
    failing = tally.left(allow_unreachable=allow_unreachable)
    total = tally.left(allow_unreachable=False)
    if total == 0:
        typer.secho(f"Result:    {NO_DRIFT}", fg="green")
        return 0
    if failing == 0:
        typer.secho(
            f"Result:    {total} problem(s) left, all unreachable and allowed by "
            "--allow-unreachable — see above.",
            fg="yellow",
        )
        return 0
    typer.secho(f"Result:    {total} problem(s) left — see above.", fg="red")
    return 1


__all__: list[str] = [
    "NO_DRIFT",
    "FixTally",
    "apply_error_fixes",
    "print_findings",
    "print_fix_summary",
    "print_report_summary",
]

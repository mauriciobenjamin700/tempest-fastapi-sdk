"""The ``check-config``, ``openapi-errors`` and lint commands of the CLI."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated, Any

import typer

from tempest_fastapi_sdk.cli.layer_lint import run_lint_layers

_SETTINGS_CANDIDATES: tuple[str, ...] = (
    "src.core.settings:settings",
    "app.core.settings:settings",
    "src.settings:settings",
    "app.settings:settings",
    "core.settings:settings",
)


def _load_object(path: str) -> Any:
    """Import and return the object named by a ``module:attr`` path.

    Args:
        path (str): An import path such as ``"src.core.settings:settings"``.

    Returns:
        Any: The resolved attribute.

    Raises:
        typer.BadParameter: When the path is malformed.
        ImportError | AttributeError: When the module or attribute is
            missing (propagated for the caller to handle).
    """
    module_name, _, attr = path.partition(":")
    if not module_name or not attr:
        raise typer.BadParameter(
            f"Expected an import path like 'module:attr', got {path!r}."
        )
    import importlib

    module = importlib.import_module(module_name)
    return getattr(module, attr)


def _autodetect_settings() -> Any | None:
    """Return the first importable settings object from the candidates.

    Returns:
        Any | None: The resolved settings object, or ``None`` when none
        of the conventional locations import cleanly.
    """
    for candidate in _SETTINGS_CANDIDATES:
        try:
            return _load_object(candidate)
        except (ImportError, AttributeError):
            continue
    return None


def check_config_cmd(
    settings: Annotated[
        str | None,
        typer.Option(
            "--settings",
            "-s",
            help="Import path to the settings object ('module:attr'). "
            "Auto-detected from conventional locations when omitted.",
        ),
    ] = None,
    imports: Annotated[
        list[str] | None,
        typer.Option(
            "--import",
            "-i",
            help="Extra module(s) to import so their @check registrations load.",
        ),
    ] = None,
    tags: Annotated[
        list[str] | None,
        typer.Option("--tag", "-t", help="Only run checks carrying one of these tags."),
    ] = None,
    fail_level: Annotated[
        str,
        typer.Option(
            "--fail-level",
            help="Level that makes the command exit non-zero "
            "(debug/info/warning/error/critical).",
        ),
    ] = "error",
) -> None:
    """Run system checks against the project's settings.

    Exits non-zero when any message reaches ``--fail-level`` (default
    ``error``), so it doubles as a CI gate and a pre-deploy sanity check.

    The current working directory is put on ``sys.path`` so the project is
    importable when the command is invoked from its root.
    """
    from tempest_fastapi_sdk.checks import CheckLevelEnum, run_checks

    if "" not in sys.path and str(Path.cwd()) not in sys.path:
        sys.path.insert(0, str(Path.cwd()))

    try:
        threshold = CheckLevelEnum[fail_level.upper()]
    except KeyError as exc:
        raise typer.BadParameter(
            f"Unknown --fail-level {fail_level!r}; expected one of "
            "debug/info/warning/error/critical."
        ) from exc

    for module_name in imports or []:
        import importlib

        importlib.import_module(module_name)

    context: Any | None
    if settings is not None:
        context = _load_object(settings)
    else:
        context = _autodetect_settings()
        if context is None:
            typer.secho(
                "Could not auto-detect a settings object. Pass --settings module:attr.",
                fg="yellow",
                err=True,
            )

    messages = run_checks(context, tags=tags)

    colors = {
        CheckLevelEnum.DEBUG: "bright_black",
        CheckLevelEnum.INFO: "blue",
        CheckLevelEnum.WARNING: "yellow",
        CheckLevelEnum.ERROR: "red",
        CheckLevelEnum.CRITICAL: "bright_red",
    }
    for message in messages:
        typer.secho(str(message), fg=colors.get(message.level))

    serious = [m for m in messages if m.is_serious(threshold)]
    if not messages:
        typer.secho("System check identified no issues.", fg="green")
    else:
        summary = (
            f"{len(messages)} message(s), {len(serious)} at/above {threshold.name}."
        )
        typer.secho(summary, fg="red" if serious else "green")

    raise typer.Exit(1 if serious else 0)


def openapi_errors_cmd(
    paths: Annotated[
        list[Path] | None,
        typer.Option(
            "--path",
            "-p",
            help="Source directory (or file) to scan. Repeatable. "
            "Defaults to ./src or ./app, whichever exists.",
        ),
    ] = None,
    check: Annotated[
        bool,
        typer.Option(
            "--check/--no-check",
            help="Exit non-zero when drift is found, for use as a CI step.",
        ),
    ] = False,
    allow_unreachable: Annotated[
        bool,
        typer.Option(
            "--allow-unreachable",
            help="With --check, only fail on undocumented exceptions. "
            "An over-declared route stays a warning.",
        ),
    ] = False,
    fix: Annotated[
        bool,
        typer.Option(
            "--fix",
            help="Write the missing declarations into the routes, adding "
            "the imports they need. Requires a clean git working tree.",
        ),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="With --fix, print the unified diff instead of writing it.",
        ),
    ] = False,
) -> None:
    """Compare the exceptions each route raises against what it documents.

    Walks ``router -> controller -> service -> repository`` statically
    (via ``ast``, without importing the application) and reports two
    directions: exceptions reachable from a handler but missing from its
    ``error_responses(...)`` / ``@raises(...)`` declaration, and
    exceptions declared but never reachable.

    Reachability resolves calls by *name* and cannot see dynamic raises,
    so read the report as a guide rather than a proof. Both blind spots
    are covered by listing the exception in the function's Google-style
    ``Raises:`` section, which the analyzer reads too.

    ``--fix`` writes the missing declarations back into the routes and adds
    the imports they need. It only ever **adds**: names already declared
    keep their place, and the ``unreachable`` findings are never acted on,
    because name-based reachability could otherwise delete a correct
    declaration. A clean git working tree is required, so ``git diff`` is
    the review and ``git checkout`` the undo; ``--dry-run`` prints the diff
    instead of writing.

    A name ``--fix`` cannot import — not in the file, not a project class it
    can place, not exported by ``tempest_fastapi_sdk.exceptions`` — is left
    out of the decorator and reported, and the run exits ``1``, so a partial
    fix never passes for a complete one in CI or ``make``.
    """
    from tempest_fastapi_sdk.cli.openapi_errors import (
        analyze_paths,
        default_source_paths,
    )

    project_root = Path.cwd()
    targets = list(paths or []) or default_source_paths(project_root)
    if not targets:
        typer.secho(
            "No source directory found. Pass --path <dir> (expected ./src or ./app).",
            fg="red",
            err=True,
        )
        raise typer.Exit(2)

    try:
        findings = analyze_paths(targets)
    except FileNotFoundError as exc:
        raise typer.BadParameter(str(exc)) from exc

    if not findings:
        typer.secho(
            f"Every route's declared errors match its flow "
            f"({', '.join(str(target) for target in targets)}).",
            fg="green",
        )
        raise typer.Exit(0)

    undocumented_total = 0
    for finding in findings:
        typer.secho(
            f"{finding.location}  {finding.route.method} {finding.route.path}",
            fg="cyan",
        )
        if finding.undocumented:
            undocumented_total += len(finding.undocumented)
            typer.secho(
                f"  undocumented: {', '.join(finding.undocumented)}",
                fg="red",
            )
        if finding.unreachable:
            typer.secho(
                f"  unreachable:  {', '.join(finding.unreachable)}",
                fg="yellow",
            )

    typer.secho(
        f"{len(findings)} route(s) with drift, "
        f"{undocumented_total} undocumented exception(s).",
        fg="red" if undocumented_total else "yellow",
    )

    if fix:
        raise typer.Exit(
            _apply_error_fixes(findings, targets, project_root, dry_run=dry_run)
        )

    if not check:
        raise typer.Exit(0)
    raise typer.Exit(1 if undocumented_total or not allow_unreachable else 0)


def lint_schemas_cmd(
    module: Annotated[
        str | None,
        typer.Argument(
            help="Dotted schemas package to check. Defaults to src.schemas "
            "(app.schemas in an app/ project)."
        ),
    ] = None,
    root: Annotated[
        str,
        typer.Option("--root", help="Project root put on sys.path for the import."),
    ] = ".",
) -> None:
    """Report exported schema fields without title, description and examples.

    Imports the schemas package (unlike ``lint-layers``, which only reads
    source) and prints ``module.Class.field: missing ...`` per field. A
    field holding another schema needs only ``title`` and ``description``.
    Inside the suite, ``tempest_fastapi_sdk.testing.assert_schema_metadata``
    runs the same check.

    Args:
        module (str | None): The package to check.
        root (str): The project root.

    Raises:
        typer.Exit: 1 when a field is undocumented, 2 when the package does
            not import, 0 otherwise.
    """
    from tempest_fastapi_sdk.cli.schema_lint import run_lint_schemas

    raise typer.Exit(run_lint_schemas(module, root=root))


def lint_layers_cmd(
    target: Annotated[
        str,
        typer.Argument(
            help="Project root, or its src/ / app/ directory. "
            "Defaults to the current directory."
        ),
    ] = ".",
    rule: Annotated[
        list[str] | None,
        typer.Option(
            "--rule",
            help="Report only this rule code (repeatable), to migrate one "
            "rule at a time.",
        ),
    ] = None,
    strict: Annotated[
        bool | None,
        typer.Option(
            "--strict/--no-strict",
            help="Fail on warnings too. Defaults to [tool.tempest] "
            "layers_strict, false when absent.",
        ),
    ] = None,
) -> None:
    """Check services, repositories, routers and enum names against the SDK's rules.

    Reads the source with ``ast`` (the project is never imported) and
    prints one ``path:line: CODE message`` line per violation. SVC001: a
    public class in services/ does not inherit BaseService (a service
    with no repository opts out with ``# tempest: no-base-service`` on
    its class line). SVC002: a services/ module with a second public
    class or a module-level function. SVC003: a service ``__init__``
    that only stores the repository. REPO001: a repository method that
    only forwards to a BaseRepository method. ENUM001: a BaseStrEnum
    subclass whose name does not end in ``Enum``. RTR001: a
    ``*Controller`` / ``*Service`` class called inside routers/ (opt out
    with ``# tempest: router-builds`` on the line). RTR002: a route whose
    return annotation or ``response_model`` names an ORM model.

    Warnings (#616): LAY001, a second class or a module-level function in
    a controllers/, repositories/ or models/ module; LAY002, a module at
    the root of a layer instead of in a context package; LAY003, a layer
    module whose name repeats the layer (``checkout_service.py``); REPO002, a
    repository importing another repository. DI001, a service or
    controller ``__init__`` taking ``AsyncSession``; DI002, a service
    taking a ``*Service`` or a controller taking a ``*Controller``;
    DI003, a ``from_session`` anywhere. STR001, a function defined inside
    another; STR002, a module-level ``_name`` function — both in the
    source and in ``tests/``. IMP001, an absolute import of a neighbour in
    ``__init__.py``; IMP002, a submodule import of a name a package above
    re-exports; INIT001, an ``__init__.py`` statement that does more than
    re-export; SIZE001, a module over 1000 lines. RTR003, a second router
    in a routers/ module; RTR004, a
    ``/api`` prefix outside ``build_api_router``; RTR005, a plain
    ``fastapi.APIRouter`` in a routers/ module (``@raises`` needs
    ``TempestAPIRouter``); RTR006, ``summary=`` / ``description=`` in a
    route decorator instead of an ``EndpointDoc``. In the suite:
    TST001, a test docstring without ``Cenário:`` and ``Esperado:``;
    TST002, a test that checks nothing; TST003, ``pytest.raises(Exception)``;
    TST004, a ``parametrize`` id holding a value drawn at import.

    A warning prints ``(warning)`` after its code and fails only a strict
    run. An exception kept on purpose is an entry of the
    ``ARCHITECTURE_EXCEPTIONS`` dict in ``tests/architecture_exceptions.py``
    (``"<CODE> <path>[::<subject>]": "<reason>"``); EXC001 reports an entry
    that cannot be used and EXC002 one that matches no finding.

    ``tempest check`` runs the same rules as its ``lint-layers`` step.

    Args:
        target (str): The path to check.
        rule (list[str] | None): Rule codes to report; all when absent.
        strict (bool | None): Whether warnings fail the run; ``None``
            reads ``[tool.tempest] layers_strict``.

    Raises:
        typer.Exit: Exit code 1 when an error (or, strict, any finding)
            is reported, 2 for an unknown rule code or an invalid
            ``layers_strict``, 0 otherwise.
    """
    raise typer.Exit(run_lint_layers(target, rules=rule, strict=strict))


def _apply_error_fixes(
    findings: list[Any],
    targets: list[Path],
    root: Path,
    *,
    dry_run: bool,
) -> int:
    """Write (or preview) the missing error declarations.

    Args:
        findings (list[Any]): The routes the analyzer flagged.
        targets (list[Path]): The scanned source paths, used to locate the
            exception classes an import has to point at.
        root (Path): Project root, used to derive dotted import paths and
            to check the git working tree.
        dry_run (bool): Print the unified diff instead of writing.

    Returns:
        int: The exit code — ``0`` when every undocumented name was
        resolved, ``1`` when at least one could not be imported. Such a name
        is never written into a decorator (that produced a module failing
        with ``NameError`` on import, #1094); it stays undocumented, and the
        non-zero code keeps CI and ``make`` from reading the partial fix as
        success. A dry run answers the same, since it previews the same
        write.

    Raises:
        typer.Exit: ``1`` when the working tree is dirty, since a rewrite
            without a clean tree has no reviewable diff and no easy undo.
    """
    from tempest_fastapi_sdk.cli.openapi_errors import (
        class_definitions,
        exception_locations,
    )
    from tempest_fastapi_sdk.cli.openapi_fix import (
        DirtyWorkingTreeError,
        ensure_clean_worktree,
        normalize,
        plan_file,
        render_file,
        ruff_runner,
        sdk_exception_names,
        unified_diff,
    )

    actionable = [f for f in findings if f.undocumented]
    if not actionable:
        typer.secho("Nothing to fix — no undocumented exceptions.", fg="green")
        return 0

    if ruff_runner() is None:
        typer.secho(
            "note: no working ruff found, so the new import stays where it was "
            "spliced and a long decorator is not wrapped. Run `tempest fix` "
            "afterwards to sort and format.",
            fg="yellow",
        )

    if not dry_run:
        try:
            ensure_clean_worktree(root)
        except DirtyWorkingTreeError as exc:
            typer.secho(f"error: {exc}", fg="red", err=True)
            raise typer.Exit(1) from exc

    locations = exception_locations(targets)
    sdk_names = sdk_exception_names() - class_definitions(targets).keys()
    by_file: dict[Path, list[Any]] = {}
    for finding in actionable:
        by_file.setdefault(finding.function.file, []).append(finding)

    written = 0
    unresolved: set[str] = set()
    for path, group in sorted(by_file.items()):
        plan = plan_file(path, group, locations, root, sdk_names=sdk_names)
        if plan.unresolved:
            names = sorted(set(plan.unresolved))
            unresolved.update(names)
            typer.secho(
                f"  ! {path}: could not import {', '.join(names)} — left out "
                f"of the declaration; import and declare it by hand.",
                fg="yellow",
            )
        if not plan.insertions:
            continue
        before = path.read_text(encoding="utf-8")
        after = normalize(render_file(plan), near=path.parent)
        if dry_run:
            typer.echo(unified_diff(path, before, after, root), nl=False)
        else:
            path.write_text(after, encoding="utf-8")
            typer.secho(f"  ~ {path} ({len(plan.routes)} route(s))", fg="green")
            written += 1

    if dry_run:
        typer.secho("Dry run — nothing written.", fg="cyan")
    elif written:
        typer.secho(
            f"Wrote {written} file(s). Review with `git diff`, undo with "
            f"`git checkout -- .`.",
            fg="cyan",
        )
    if unresolved:
        typer.secho(
            f"Incomplete: {len(unresolved)} exception(s) could not be imported "
            f"and stay undocumented ({', '.join(sorted(unresolved))}).",
            fg="red",
        )
        return 1
    return 0

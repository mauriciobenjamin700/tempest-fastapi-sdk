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
            help="Write the missing declarations into the routes, remove "
            "the unreachable ones a complete analysis proves, import or "
            "remove undefined names. Requires a clean git working tree.",
        ),
    ] = False,
    keep_unreachable: Annotated[
        bool,
        typer.Option(
            "--keep-unreachable",
            help="With --fix, never remove an unreachable declaration "
            "(the add-only behaviour of 1.1).",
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

    A third category, ``undefined``, lists every bare name in a route's
    ``error_responses(...)`` / ``@raises(...)`` that the file neither defines
    nor imports, with its ``file:line``: the module raises ``NameError`` on
    import while one is left.

    ``--fix`` edits the routes so that one run leaves the declarations right
    or says what is left and why:

    * an **undocumented** name is added, with the import it needs;
    * an **unreachable** name is removed — with its import, when nothing
      else in the file uses it — but only when the route's analysis is
      complete: every call and raise on its flow was resolved. A route that
      reaches a dynamic site (``HANDLERS[key]()``, a callable parameter,
      ``raise error`` of a local) keeps the name, reported as
      ``kept (incomplete analysis: <site>)``. A name in a ``Raises:``
      section of the flow counts as reachable and is never removed.
      ``--keep-unreachable`` turns removal off;
    * an **undefined** name is imported when it resolves (a project class,
      or ``tempest_fastapi_sdk.exceptions``) and removed from the
      declaration when it does not, so the file never keeps a bare name.

    A name ``--fix`` cannot import is left out of the decorator and
    reported. A clean git working tree is required, so ``git diff`` is the
    review and ``git checkout`` the undo; ``--dry-run`` prints the diff
    instead of writing.

    The run ends on a ``Fixed:`` / ``Remaining:`` / ``Result:`` summary.
    After ``--fix`` (``--dry-run`` included) the exit code is ``0`` when
    nothing is left and ``1`` otherwise; ``--allow-unreachable`` makes a kept
    unreachable name a warning. Without ``--fix`` the report exits ``0``
    unless ``--check``, which fails on any undocumented or undefined name
    and, unless ``--allow-unreachable``, on any unreachable one.
    """
    from tempest_fastapi_sdk.cli._openapi_errors_report import (
        NO_DRIFT,
        apply_error_fixes,
        print_findings,
        print_report_summary,
    )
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
            f"{NO_DRIFT[:-1]} ({', '.join(str(target) for target in targets)}).",
            fg="green",
        )
        raise typer.Exit(0)

    totals = print_findings(findings)
    if fix:
        raise typer.Exit(
            apply_error_fixes(
                findings,
                targets,
                project_root,
                dry_run=dry_run,
                keep_unreachable=keep_unreachable,
                allow_unreachable=allow_unreachable,
            )
        )
    failing = print_report_summary(
        len(findings), totals, allow_unreachable=allow_unreachable
    )
    raise typer.Exit(1 if check and failing else 0)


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
    return annotation or ``response_model`` names an ORM model. MIG001: an
    Alembic tree with more than one head. MIG002: a revision ``upgrade``
    cannot reach. MIG003: ``create_all`` / ``drop_all`` in a migration.

    Warnings (#616): LAY001, a second class or a module-level function in
    a controllers/, repositories/ or models/ module; LAY002, a module at
    the root of a layer instead of in a context package; LAY003, a layer
    module whose name repeats the layer (``checkout_service.py``); LAY004, a
    router or controller importing ``repositories``, or a service importing
    ``controllers`` / ``api``; LAY005, a constant or type alias bound in a
    layer module; REPO002, a repository importing another
    repository; REPO003, the result of ``get`` / ``get_by_id`` tested against
    ``None``; REPO004, pagination written by hand;
    REPO005, a repository read inside a loop. DI001, a service or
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
    TST004, a ``parametrize`` id holding a value drawn at import; TST005, the
    settings patched with a bare mock. In an error response: SEC001, a raw
    ``HTTPException``; SEC002, the text of a database error; SEC003, the
    text of any other caught exception.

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

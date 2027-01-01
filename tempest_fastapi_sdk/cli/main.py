"""Typer entry point wiring every ``tempest`` sub-command."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Annotated, Any, cast

from tempest_fastapi_sdk.cli.entrypoint import (
    CLI_EXTRA_EXIT_CODE,
    CLI_GATE_HINT,
    CLI_GATE_MODULES,
    raise_for_missing_cli_extra,
)

try:
    import click
    import typer
    from typer.core import TyperGroup
except ModuleNotFoundError as exc:
    raise_for_missing_cli_extra(exc)
    raise

if TYPE_CHECKING:
    from tempest_cli import CheckStep

from tempest_fastapi_sdk.cli._main_checks import check_config_cmd as check_config_cmd
from tempest_fastapi_sdk.cli._main_checks import lint_layers_cmd as lint_layers_cmd
from tempest_fastapi_sdk.cli._main_checks import lint_schemas_cmd as lint_schemas_cmd
from tempest_fastapi_sdk.cli._main_checks import (
    openapi_errors_cmd as openapi_errors_cmd,
)
from tempest_fastapi_sdk.cli._main_codegen import (
    asyncapi_client_cmd as asyncapi_client_cmd,
)
from tempest_fastapi_sdk.cli._main_codegen import (
    openapi_client_cmd as openapi_client_cmd,
)
from tempest_fastapi_sdk.cli._main_codegen import permissions_cmd as permissions_cmd
from tempest_fastapi_sdk.cli._main_scaffold import generate_cmd as generate_cmd
from tempest_fastapi_sdk.cli._main_scaffold import new_cmd as new_cmd
from tempest_fastapi_sdk.cli.agents import agents_app
from tempest_fastapi_sdk.cli.bench import bench_command
from tempest_fastapi_sdk.cli.bundle import bundle_command
from tempest_fastapi_sdk.cli.cache import cache_app
from tempest_fastapi_sdk.cli.commands import mount_project_commands
from tempest_fastapi_sdk.cli.config import load_project_commands
from tempest_fastapi_sdk.cli.db import db_app
from tempest_fastapi_sdk.cli.doctor import doctor_command
from tempest_fastapi_sdk.cli.email import email_app
from tempest_fastapi_sdk.cli.flags import flags_app
from tempest_fastapi_sdk.cli.hostbridge import hostbridge_app
from tempest_fastapi_sdk.cli.integrations import integrations_app
from tempest_fastapi_sdk.cli.layer_lint import (
    run_lint_layers,
    run_lint_layers_with_options,
)
from tempest_fastapi_sdk.cli.mercado_pago import mercado_pago_app
from tempest_fastapi_sdk.cli.model import model_app
from tempest_fastapi_sdk.cli.openapi_export import openapi_export_command
from tempest_fastapi_sdk.cli.pdf import pdf_app
from tempest_fastapi_sdk.cli.queue import queue_app
from tempest_fastapi_sdk.cli.route_bundle import bundle_route_command
from tempest_fastapi_sdk.cli.routes import routes_command
from tempest_fastapi_sdk.cli.secrets import secrets_app
from tempest_fastapi_sdk.cli.serve import serve_command
from tempest_fastapi_sdk.cli.shell import shell_command
from tempest_fastapi_sdk.cli.storage import storage_app
from tempest_fastapi_sdk.cli.tasks import tasks_app
from tempest_fastapi_sdk.cli.user import user_app
from tempest_fastapi_sdk.cli.voice import voice_app

# Typer >= 0.13 vendors its own copy of Click under ``typer._click``, so a
# raised usage error is a ``typer._click.exceptions.UsageError`` — NOT the
# public ``click.UsageError``. Catch both so the full-help behaviour works
# whether the installed Typer vendors Click or uses the public package
# (``typer>=0.12``). ``NoArgsIsHelpError`` is the special case Typer raises
# for ``no_args_is_help`` groups: its message already *is* the help text.
#
# The abort classes come from the public ``typer`` and ``click`` namespaces,
# and are deliberately not part of the block below. Measured on typer 0.27.2
# with click 8.5.0: ``typer._click.exceptions`` still exports ``UsageError``
# and ``NoArgsIsHelpError`` but no longer exports ``Abort``, so importing all
# three together sent this whole block into the fallback — dropping the
# vendored usage error and ``NoArgsIsHelpError`` with it, silently, on a
# Typer that still had them. ``typer.Abort`` is public and is a *different*
# class from ``click.exceptions.Abort``, so both are caught.
_NoArgsIsHelpError: type[Exception] | None
_USAGE_ERRORS: tuple[type[Exception], ...]
_ABORT_ERRORS: tuple[type[Exception], ...] = (
    typer.Abort,
    click.exceptions.Abort,
)

try:  # pragma: no cover - import shape depends on the installed Typer
    from typer._click.exceptions import NoArgsIsHelpError as _TyperNoArgs
    from typer._click.exceptions import UsageError as _TyperUsageError

    _NoArgsIsHelpError = _TyperNoArgs
    _USAGE_ERRORS = (_TyperUsageError, click.UsageError)
except ImportError:  # pragma: no cover - older Typer on public Click
    _NoArgsIsHelpError = None
    _USAGE_ERRORS = (click.UsageError,)


class FullHelpTyperGroup(TyperGroup):
    """Typer group that prints full ``--help`` on any usage error.

    Click's default reaction to a bad command, an unknown option, or a
    missing required argument is a one-line ``Error:`` plus a terse
    ``Try '... --help'`` hint. That forces the user to re-run with
    ``--help`` to see what the command actually accepts. This group
    intercepts the :class:`click.UsageError`, renders the offending
    context's complete help text (every parameter, default and
    description), and only then prints the error — so the fix is on
    screen immediately.
    """

    def main(self, *args: Any, **kwargs: Any) -> object:
        """Run the CLI, expanding usage errors into full help output.

        Parsing is delegated to Click with ``standalone_mode`` forced
        off so usage errors propagate here instead of being printed and
        swallowed inside Click. Success/exit codes are then re-applied
        to preserve the normal process-exit contract (e.g. the quality
        gates that ``raise typer.Exit(<code>)``).

        Args:
            *args (Any): Positional arguments forwarded to
                :meth:`click.Group.main`.
            **kwargs (Any): Keyword arguments forwarded to
                :meth:`click.Group.main`.

        Returns:
            object: The command return value when ``standalone_mode`` is
            explicitly requested by the caller; otherwise the process
            exits.

        Raises:
            click.UsageError: Re-raised when ``standalone_mode`` is off.
            click.exceptions.Abort: Re-raised when ``standalone_mode``
                is off.
        """
        standalone_mode = kwargs.get("standalone_mode", True)
        kwargs["standalone_mode"] = False
        try:
            result: object = super().main(*args, **kwargs)
        except _USAGE_ERRORS as error:
            self._show_usage_error_with_help(cast("click.UsageError", error))
            if not standalone_mode:
                raise
            sys.exit(getattr(error, "exit_code", 2) or 2)
        except _ABORT_ERRORS:
            click.secho("Aborted!", err=True, fg="red")
            if not standalone_mode:
                raise
            sys.exit(1)
        if not standalone_mode:
            return result
        sys.exit(result if isinstance(result, int) else 0)

    @staticmethod
    def _show_usage_error_with_help(error: click.UsageError) -> None:
        """Print the offending context's full help, then the error.

        For a ``no_args_is_help`` group the raised error's message is
        already the help text, so it is printed verbatim with no extra
        ``Error:`` line. Every other usage error renders the offending
        context's complete help followed by the concrete error message.

        Args:
            error (click.UsageError): The raised usage error. Its
                ``ctx`` (when present) identifies which command's help
                to render.

        Returns:
            None: Output is written to stderr.
        """
        if _NoArgsIsHelpError is not None and isinstance(error, _NoArgsIsHelpError):
            error.show()
            return
        ctx = error.ctx
        if ctx is not None:
            click.echo(ctx.get_help(), err=True)
            click.echo(err=True)
        click.secho(f"Error: {error.format_message()}", err=True, fg="red")


app: typer.Typer = typer.Typer(
    name="tempest",
    cls=FullHelpTyperGroup,
    help=(
        "Tempest FastAPI SDK CLI — scaffold projects, operate a service and "
        "run the SDK's preferred quality gates (ruff, mypy, pytest)."
    ),
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode="rich",
)
app.add_typer(db_app, name="db")
app.add_typer(user_app, name="user")
app.add_typer(secrets_app, name="secrets")
app.add_typer(flags_app, name="flags")
app.add_typer(cache_app, name="cache")
app.add_typer(email_app, name="email")
app.add_typer(storage_app, name="storage")
app.add_typer(queue_app, name="queue")
app.add_typer(tasks_app, name="tasks")
app.add_typer(integrations_app, name="integrations")
app.add_typer(mercado_pago_app, name="mercado-pago")
app.add_typer(agents_app, name="agents")
app.add_typer(model_app, name="model")
app.add_typer(pdf_app, name="pdf")
app.add_typer(voice_app, name="voice")
app.add_typer(hostbridge_app, name="hostbridge")

# Commands that inspect a live application live in their own modules so
# importing this one stays cheap; registering them here keeps them on the
# root help next to the static counterparts they complement
# (`routes` next to `permissions`, `openapi-export` next to
# `openapi-client`).
app.command("routes")(routes_command)
app.command("bundle")(bundle_command)
app.command("bundle-route")(bundle_route_command)
app.command("bench")(bench_command)
app.command("openapi-export")(openapi_export_command)
app.command("serve")(serve_command)
app.command("shell")(shell_command)
app.command("doctor")(doctor_command)

QUALITY_GATE_COMMANDS: tuple[str, ...] = (
    "lint",
    "fix",
    "format",
    "fmt-check",
    "type",
    "test",
    "check",
    "pr-prompt",
)
"""Commands ``tempest-cli`` registers on the app, in registration order.

Ported from tempest-cli's ``register_commands``. Without the ``[cli]``
extra each name is still registered, answering with :data:`CLI_GATE_HINT`
instead of disappearing into Click's "No such command".
"""

_GATE_PLACEHOLDER_HELP: str = (
    r"Quality gate command; needs the \[cli] extra (tempest-cli and ruff)."
)
"""Help line of a quality-gate command when ``tempest-cli`` is missing.

The backslash escapes Rich markup: the app renders help with
``rich_markup_mode="rich"``, which would otherwise read ``[cli]`` as a
style tag and drop it.
"""


def _gate_placeholder(ctx: typer.Context) -> None:
    """Explain that a quality-gate command needs the ``[cli]`` extra.

    Registered under every :data:`QUALITY_GATE_COMMANDS` name when
    ``tempest_cli`` cannot be imported. Any argument or option is accepted
    and ignored, so ``tempest lint src --fix`` reaches the hint instead of
    a usage error about an option the placeholder does not declare.

    Args:
        ctx (typer.Context): The invocation context, whose extra arguments
            are discarded.

    Raises:
        typer.Exit: Always, with :data:`CLI_EXTRA_EXIT_CODE`.
    """
    typer.secho(
        f"error: tempest {ctx.info_name} is not available. {CLI_GATE_HINT}",
        err=True,
        fg="red",
    )
    raise typer.Exit(CLI_EXTRA_EXIT_CODE)


def register_quality_gate(target: typer.Typer) -> CheckStep | None:
    """Register the quality gate on ``target``, or placeholders without it.

    With ``tempest-cli`` installed (the ``[cli]`` extra), its
    ``register_commands`` adds every :data:`QUALITY_GATE_COMMANDS` entry and
    ``tempest check`` runs the SDK's steps (:func:`build_check_steps`:
    ``lint-layers``, ``openapi-errors``, ``lint-schemas``) between ``mypy``
    and ``pytest``. With only ``[cli-ops]``, each name is
    registered as :func:`_gate_placeholder`, and the operation commands
    are untouched.

    Args:
        target (typer.Typer): The application to register on.

    Returns:
        CheckStep | None: The ``lint-layers`` step handed to the gate, or
        ``None`` when ``tempest-cli`` is not installed.

    Raises:
        ModuleNotFoundError: When ``tempest_cli`` is installed but fails
            because some *other* module is missing — a broken install the
            hint would not fix.
    """
    try:
        from tempest_cli.main import register_commands
    except ModuleNotFoundError as exc:
        if (exc.name or "").partition(".")[0] not in CLI_GATE_MODULES:
            raise
        for name in QUALITY_GATE_COMMANDS:
            target.command(
                name,
                help=_GATE_PLACEHOLDER_HELP,
                context_settings={
                    "allow_extra_args": True,
                    "ignore_unknown_options": True,
                },
            )(_gate_placeholder)
        return None
    steps = build_check_steps()
    register_commands(target, extra_steps=steps)
    return steps[0]


def build_check_steps() -> tuple[CheckStep, ...]:
    """Build the steps the SDK adds to ``tempest check``, in run order.

    ``lint-layers`` first (static, cheapest), then ``openapi-errors``
    (static), then ``lint-schemas`` (imports the project in a child
    process). All three run after ``mypy`` and before ``pytest``. Only
    ``lint-layers`` reads ``--rule`` / ``--strict``.

    Returns:
        tuple[CheckStep, ...]: The steps, ``lint-layers`` first.

    Raises:
        ModuleNotFoundError: When ``tempest_cli`` is not installed.
    """
    from tempest_cli import CheckStep

    from tempest_fastapi_sdk.cli.check_steps import (
        run_lint_schemas_step,
        run_openapi_errors_step,
    )

    return (
        CheckStep(
            name="lint-layers",
            run=run_lint_layers,
            run_with_options=run_lint_layers_with_options,
        ),
        CheckStep(name="openapi-errors", run=run_openapi_errors_step),
        CheckStep(name="lint-schemas", run=run_lint_schemas_step),
    )


LINT_LAYERS_STEP: CheckStep | None = register_quality_gate(app)
"""The layer rules, run by ``tempest check`` between ``mypy`` and ``pytest``.

The quality gate lives in ``tempest-cli``, which knows nothing about
FastAPI; registering it here with this step is what keeps ``tempest
check`` and ``tempest-cli check`` one implementation, with the SDK's
own rules added on top. ``None`` when the ``[cli]`` extra is missing.
"""


def _print_version(value: bool) -> None:
    """Print the SDK version and exit.

    Args:
        value (bool): True when ``--version`` is passed.

    Raises:
        typer.Exit: Always when ``value`` is True.
    """
    if value:
        from tempest_fastapi_sdk import __version__

        typer.echo(f"tempest-fastapi-sdk {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    _version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            help="Show the SDK version and exit.",
            callback=_print_version,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """Root callback wiring global flags such as ``--version``."""


@app.command("version")
def version_cmd() -> None:
    """Show the SDK version (alias of ``--version``)."""
    from tempest_fastapi_sdk import __version__

    typer.echo(f"tempest-fastapi-sdk {__version__}")


app.command("new")(new_cmd)
app.command("generate")(generate_cmd)
app.command("check-config")(check_config_cmd)
app.command("openapi-errors")(openapi_errors_cmd)
app.command("lint-schemas")(lint_schemas_cmd)
app.command("lint-layers")(lint_layers_cmd)
app.command("permissions")(permissions_cmd)
app.command("openapi-client")(openapi_client_cmd)
app.command("asyncapi-client")(asyncapi_client_cmd)


def _failure_location(exc: BaseException) -> str | None:
    """Return ``file:line`` of the source line an exception was raised from.

    A project command module that fails to import surfaces as
    ``name 'X' is not defined`` with no hint of where; the traceback has the
    answer. Frames the import machinery owns (``<frozen importlib...>``)
    are skipped, so an ``ImportError`` points at the user's ``import`` line
    rather than at ``importlib``.

    Args:
        exc (BaseException): The exception discovery raised.

    Returns:
        str | None: ``"path/to/file.py:12"``, or ``None`` when the traceback
        holds no real file.
    """
    import traceback

    frames = [
        frame
        for frame in traceback.extract_tb(exc.__traceback__)
        if not frame.filename.startswith("<")
    ]
    if not frames:
        return None
    return f"{frames[-1].filename}:{frames[-1].lineno}"


def _in_declaration(location: str, name: str | None) -> bool:
    """Tell whether the undefined ``name`` sits inside an error declaration.

    Args:
        location (str): ``"path/to/file.py:12"``, from
            :func:`_failure_location`.
        name (str | None): The name the ``NameError`` reports
            (``exc.name``); ``None`` when Python did not record it.

    Returns:
        bool: ``True`` when the line falls inside an ``error_responses(...)``
        or ``raises(...)`` call of that file **and** ``name`` is one of the
        names that call passes — the shape a removed import leaves behind,
        which ``tempest openapi-errors`` reports as ``undefined`` (#1097).
        A different undefined name on the same line (the router object of
        ``@router.get(..., responses=error_responses(X))``) is not one
        ``--fix`` repairs, so it is ``False``; so is a file that cannot be
        read or parsed.
    """
    import ast
    from pathlib import Path

    from tempest_fastapi_sdk.cli._openapi_errors_ast import declaration_calls

    path, _, line_text = location.rpartition(":")
    try:
        line = int(line_text)
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
        return False
    if name is None:
        return False
    return any(
        call.lineno <= line <= (call.end_lineno or call.lineno)
        and any(
            isinstance(node, ast.Name) and node.id == name
            for argument in call.args
            for node in ast.walk(argument)
        )
        for call in declaration_calls(tree)
    )


def project_import_error(exc: BaseException) -> str:
    """Render the line printed when the project's commands fail to import.

    The old ``could not load project commands`` read as a warning about the
    CLI. The failure is the **project's** — its module does not import — so
    the line says that, names the exception and the ``file:line`` it was
    raised from, and, when a ``NameError`` sits inside an
    ``error_responses(...)`` / ``@raises(...)``, points at the ``undefined``
    category of ``tempest openapi-errors``, whose ``--fix`` repairs it.

    Args:
        exc (BaseException): The exception discovery raised.

    Returns:
        str: The message, without trailing newline.
    """
    location = _failure_location(exc)
    kind = type(exc).__name__
    where = f" at {location}" if location else ""
    message = f"tempest: project failed to import: {kind}{where} — {exc}."
    if isinstance(exc, NameError) and location and _in_declaration(location, exc.name):
        message += (
            ' The name is in an error declaration: see "undefined" in '
            "`tempest openapi-errors` (`--fix` imports or removes it)."
        )
    return f"{message} Built-in commands still run."


SOURCE_ONLY_COMMANDS: tuple[str, ...] = ("bundle",)
"""Commands that promise not to import the project they read."""


def main() -> None:
    """Console-script entry point.

    Mounts the project's management commands (``[tool.tempest] commands``
    or the conventional ``src.commands`` / ``app.commands`` / ``commands``
    modules) onto the root app, then runs the CLI. Discovery failures are
    caught broadly and reported, never raised: a broken project command
    module must not brick the built-in commands that would let the user fix
    it. The report says the error is the project's and names the file and
    line it was raised from (#1094, #1097) — see :func:`project_import_error`.

    :data:`SOURCE_ONLY_COMMANDS` skip the discovery, which imports the project.
    """
    if sys.argv[1:2] not in [[name] for name in SOURCE_ONLY_COMMANDS]:
        try:
            mount_project_commands(app, modules=load_project_commands())
        except Exception as exc:
            typer.secho(project_import_error(exc), err=True, fg="red")
    app()


if __name__ == "__main__":  # pragma: no cover - manual invocation only
    main()

"""``tempest hostbridge serve`` — the host agent a container talks to.

A service inside Docker cannot reach ``powershell.exe`` or ``/mnt/c``; the
machine it runs on can. This command runs, **on that machine**, a minimal
app with :func:`~tempest_fastapi_sdk.hostbridge.make_hostbridge_router`
behind a shared-secret check, and the service reaches it through
:class:`~tempest_fastapi_sdk.hostbridge.RemoteHostBridge`:

    HOST_BRIDGE_TOKEN=$(tempest secrets generate) \\
    HOST_ALLOWED_BASE_PATHS='["/mnt/c/Users/me/Documents"]' \\
        tempest hostbridge serve --host 172.17.0.1 --port 8765

Configuration comes from the environment (and a ``.env`` in the working
directory) through :class:`~tempest_fastapi_sdk.settings.HostBridgeSettings`
— the same ``HOST_*`` names the in-process bridge reads — and each flag
overrides its variable. The token is required and must have at least
:data:`~tempest_fastapi_sdk.hostbridge.MIN_AGENT_TOKEN_LENGTH` characters;
the command exits 2 before binding anything otherwise.

FastAPI, uvicorn and the bridge are imported inside the command, so
``tempest --help`` stays as light as the rest of the CLI. uvicorn is not a
dependency of the SDK; a host without it gets the install line and exit 2.
"""

from __future__ import annotations

from typing import NoReturn

import typer

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

register_extracted_errors("tempest_hostbridge", "tempest_common.pdf")

DEFAULT_AGENT_PORT: int = 8765
"""TCP port the agent listens on when neither flag nor variable names one."""

hostbridge_app: typer.Typer = typer.Typer(
    name="hostbridge",
    help="Run the host agent a containerized service controls the host through.",
    no_args_is_help=True,
)


def _fail(message: str) -> NoReturn:
    """Print an error and exit with the CLI's validation code.

    Args:
        message (str): What went wrong and how to fix it.

    Raises:
        typer.Exit: Always, with code 2.
    """
    typer.secho(f"error: {message}", fg="red", err=True)
    raise typer.Exit(2)


@hostbridge_app.command("serve")
def serve_command(
    host: str = typer.Option(
        "127.0.0.1",
        "--host",
        "-h",
        envvar="HOST_BRIDGE_BIND",
        help=(
            "Interface to bind. Loopback by default; the Docker bridge "
            "address (e.g. 172.17.0.1) lets containers reach it without "
            "exposing it to the network."
        ),
    ),
    port: int = typer.Option(
        DEFAULT_AGENT_PORT,
        "--port",
        "-p",
        min=1,
        max=65535,
        envvar="HOST_BRIDGE_PORT",
        help="TCP port.",
    ),
    token: str = typer.Option(
        "",
        "--token",
        help=(
            "Shared secret every request must carry in X-Token. Prefer the "
            "HOST_BRIDGE_TOKEN variable: a flag shows up in the process list."
        ),
        show_default=False,
    ),
    allow: list[str] = typer.Option(
        [],
        "--allow",
        "-a",
        help=(
            "Directory the file surface may reach; repeat for several. "
            "Replaces HOST_ALLOWED_BASE_PATHS. None at all denies every path."
        ),
    ),
    destructive: bool = typer.Option(
        False,
        "--destructive/--read-only",
        envvar="HOST_BRIDGE_DESTRUCTIVE",
        help="Also serve commands, writes, deletes and power actions.",
    ),
    powershell: str = typer.Option(
        "",
        "--powershell",
        help="PowerShell executable. Defaults to HOST_POWERSHELL_BINARY.",
        show_default=False,
    ),
    cmd: str = typer.Option(
        "",
        "--cmd",
        help="cmd executable. Defaults to HOST_CMD_BINARY.",
        show_default=False,
    ),
    command_timeout: int = typer.Option(
        0,
        "--command-timeout",
        min=0,
        help="Default command timeout in seconds. Defaults to HOST_COMMAND_TIMEOUT.",
        show_default=False,
    ),
    locale: str = typer.Option(
        "",
        "--locale",
        help="Language of error sentences when a request names none (pt-BR, en-US).",
        show_default=False,
    ),
) -> None:
    """Serve the host bridge over HTTP for a service on another machine.

    Raises:
        typer.Exit: Exit code 2 when uvicorn is not installed, the settings
            do not load, or the token is missing or too short.
    """
    import importlib.util
    from dataclasses import replace

    from pydantic import ValidationError
    from tempest_hostbridge import HostBridge, HostBridgeConfig

    from tempest_fastapi_sdk.exceptions.i18n import DEFAULT_LOCALE
    from tempest_fastapi_sdk.hostbridge import (
        make_hostbridge_agent_app,
        validate_agent_token,
    )
    from tempest_fastapi_sdk.settings import HostBridgeSettings

    if importlib.util.find_spec("uvicorn") is None:
        _fail(
            "the agent needs uvicorn, which the SDK does not install: "
            'uv tool install "tempest-fastapi-sdk[cli-ops,pdf-read]" --with uvicorn'
        )
    try:
        settings: HostBridgeSettings = HostBridgeSettings()
    except ValidationError as exc:
        _fail(f"the HOST_* settings do not load: {exc}")
    secret: str = token or settings.HOST_BRIDGE_TOKEN.get_secret_value()
    try:
        secret = validate_agent_token(secret)
    except ValueError as exc:
        _fail(str(exc))
    try:
        base: HostBridgeConfig = HostBridgeConfig(**settings.hostbridge_kwargs())
        config: HostBridgeConfig = replace(
            base,
            allowed_base_paths=tuple(allow) or base.allowed_base_paths,
            powershell_binary=powershell or base.powershell_binary,
            cmd_binary=cmd or base.cmd_binary,
            default_command_timeout=command_timeout or base.default_command_timeout,
        )
    except ValueError as exc:
        _fail(str(exc))
    app = make_hostbridge_agent_app(
        HostBridge(config),
        token=secret,
        destructive=destructive,
        locale=locale or DEFAULT_LOCALE,
    )
    typer.echo(
        f"hostbridge agent on http://{host}:{port} "
        f"({'destructive' if destructive else 'read-only'}, "
        f"{len(config.allowed_base_paths)} allowed base path(s))",
        err=True,
    )
    if not config.allowed_base_paths:
        typer.secho(
            "warning: no allowed base path — every file call will be refused.",
            fg="yellow",
            err=True,
        )
    if host in ("0.0.0.0", "::"):
        typer.secho(
            "warning: bound to every interface — keep a firewall rule in front "
            "of this port; the token is all that stands before a shell.",
            fg="yellow",
            err=True,
        )

    from tempest_fastapi_sdk.api.server import run_server

    run_server(app, host=host, port=port, reload=False)


__all__: list[str] = ["DEFAULT_AGENT_PORT", "hostbridge_app", "serve_command"]

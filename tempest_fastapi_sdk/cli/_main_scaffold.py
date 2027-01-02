"""The ``new`` and ``generate`` commands of the ``tempest`` CLI."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from tempest_fastapi_sdk.cli import generate as generate_module
from tempest_fastapi_sdk.cli import new as new_module


def new_cmd(
    name: Annotated[
        str,
        typer.Argument(
            help=(
                "Project / package name (must be a valid Python identifier), "
                "or '.' to scaffold flatly in the current working directory. "
                "Omitting the argument is equivalent to '.'."
            ),
        ),
    ] = ".",
    path: Annotated[
        str | None,
        typer.Option(
            "--path",
            "-p",
            help="Parent directory where the project folder is created. "
            "Defaults to the current working directory.",
        ),
    ] = None,
    bind_host: Annotated[
        str,
        typer.Option(
            "--bind-host",
            help=(
                "Default HOST value injected into the scaffolded settings. "
                "Use 127.0.0.1 for internal services and 0.0.0.0 only when "
                "another origin (e.g. a frontend dev server) needs to reach "
                "the service."
            ),
        ),
    ] = "127.0.0.1",
    bind_port: Annotated[
        int,
        typer.Option(
            "--bind-port",
            min=1,
            max=65535,
            help="Default PORT value injected into the scaffolded settings.",
        ),
    ] = 8000,
    extras: Annotated[
        str,
        typer.Option(
            "--extras",
            help=(
                "Comma-separated SDK extras to pin in the generated "
                "pyproject.toml (e.g. 'cache,upload'). 'auth' adds the "
                "UserModel and the JWT settings; 'admin' mounts the admin "
                "panel and brings 'auth' along, since its login checks the "
                "password. Without them the service has no user table. "
                "Duplicates are dropped and the result is sorted."
            ),
        ),
    ] = "",
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            "-f",
            help="Overwrite the target directory if it already exists.",
        ),
    ] = False,
    agent_memory: Annotated[
        bool,
        typer.Option(
            "--agent-memory/--no-agent-memory",
            help=(
                "Write .ai-memory.toml and the CLAUDE.md sections that the "
                "ai-memory and playbook tools read. Neither tool is required."
            ),
        ),
    ] = True,
) -> None:
    """Scaffold a new layered FastAPI service using the SDK conventions."""
    new_module.scaffold(
        name=name,
        path=path,
        bind_host=bind_host,
        bind_port=bind_port,
        extras=extras,
        force=force,
        agent_memory=agent_memory,
    )


def generate_cmd(
    docker: Annotated[
        bool,
        typer.Option(
            "--docker",
            help=(
                "Regenerate docker-compose.yaml + .env.example service "
                "block from the project's currently pinned SDK extras."
            ),
        ),
    ] = False,
    dockerfile: Annotated[
        bool,
        typer.Option(
            "--dockerfile",
            help=(
                "Regenerate the Dockerfile + .dockerignore. The EXPOSE "
                "port is read from the project's .env / .env.example "
                "(SERVER_PORT), falling back to 8000."
            ),
        ),
    ] = False,
    src: Annotated[
        bool,
        typer.Option(
            "--src",
            help=(
                "Add the optional source layers triggered by the "
                "project's pinned SDK extras (e.g. [queue] -> src/queue/, "
                "[tasks] -> src/tasks/). Idempotent — existing files are "
                "skipped unless --force is passed."
            ),
        ),
    ] = False,
    standard: Annotated[
        bool,
        typer.Option(
            "--standard",
            help=(
                "Bring the project to the service standard: write the "
                "missing core/constants, core/enums, core/types packages "
                "and tests/unit guards, migrate a flat core/exceptions.py "
                "into one module per HTTP status, and freeze the "
                "exception contract in tests/unit/core."
            ),
        ),
    ] = False,
    target: Annotated[
        str,
        typer.Option(
            "--path",
            "-p",
            help=(
                "Project root to regenerate inside. Defaults to the "
                "current working directory."
            ),
        ),
    ] = ".",
    extras: Annotated[
        str | None,
        typer.Option(
            "--extras",
            help=(
                "Override the SDK extras used to decide which services "
                "land in docker-compose.yaml. When omitted, the extras "
                "are read from the project's pyproject.toml."
            ),
        ),
    ] = None,
    project_name: Annotated[
        str | None,
        typer.Option(
            "--name",
            help=(
                "Override the project name used as the container-name "
                "prefix. Defaults to the ``[project] name`` value in "
                "pyproject.toml or the directory basename."
            ),
        ),
    ] = None,
    spa_dir: Annotated[
        str | None,
        typer.Option(
            "--spa-dir",
            help=(
                "Frontend directory to compile in a Node stage of the "
                "Dockerfile (e.g. 'web'). Omitted, a co-located SPA is "
                "auto-detected by its package.json."
            ),
        ),
    ] = None,
    no_spa: Annotated[
        bool,
        typer.Option(
            "--no-spa",
            help=(
                "Emit a backend-only Dockerfile even when the project "
                "has a frontend directory."
            ),
        ),
    ] = False,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            "-f",
            help="Overwrite generated files if they already exist.",
        ),
    ] = False,
) -> None:
    """Regenerate scaffolded artifacts in an existing project.

    Pick what to regenerate with ``--docker`` (docker-compose.yaml +
    .env.example block), ``--dockerfile`` (Dockerfile + .dockerignore),
    and/or ``--src`` (optional source layers from the pinned extras).
    New generators land here as the SDK grows.

    The Dockerfile is fullstack-aware: when the project holds a frontend
    (a ``package.json`` under ``web/``, ``frontend/``, ``client/`` or
    ``ui/``), it gains a Node stage that compiles the SPA and copies only
    the emitted ``dist/`` into the runtime image. Point at a different
    directory with ``--spa-dir``, or force a backend-only image with
    ``--no-spa``.
    """
    if not docker and not dockerfile and not src and not standard:
        typer.echo(
            "error: pass --docker, --dockerfile, --src and/or --standard to select "
            "what to regenerate.",
            err=True,
        )
        raise typer.Exit(2)

    resolved_target = Path(target).expanduser().resolve()

    if docker:
        generate_module.regenerate_docker_compose(
            resolved_target,
            project_name=project_name,
            extras=extras,
            force=force,
        )
    if dockerfile:
        generate_module.regenerate_dockerfile(
            resolved_target,
            project_name=project_name,
            force=force,
            spa_dir=spa_dir,
            detect_spa=not no_spa,
        )
    if src:
        generate_module.regenerate_src(
            resolved_target,
            extras=extras,
            force=force,
        )
    if standard:
        generate_module.regenerate_standard(resolved_target, force=force)

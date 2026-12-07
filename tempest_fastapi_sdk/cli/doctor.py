"""``tempest doctor`` — check what this service can actually reach.

``tempest check-config`` reads the settings and reasons about them; it
never opens a socket. That is the right trade for a fast gate and the
wrong one for "why does the service not come up", where the answer is
almost always a dependency that is down, unreachable from this host, or
configured with credentials nobody updated.

Every check here connects for real. A capability the project did not
configure is reported as skipped, not as healthy — a green line for a
Redis that was never set up would be the kind of reassurance that costs
an outage.
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import sys
from dataclasses import dataclass
from typing import Any

import typer
from pydantic import SecretStr

from tempest_fastapi_sdk.utils._settings_discovery import (
    SettingsDiscovery,
    discover_settings,
)
from tempest_fastapi_sdk.utils._url import mask_url_password

_OK: str = "ok"
_FAIL: str = "fail"
_SKIP: str = "skip"


@dataclass(frozen=True)
class CheckOutcome:
    """One line of the report.

    Attributes:
        name (str): What was checked.
        status (str): ``ok``, ``fail`` or ``skip``.
        detail (str): The evidence — a version, an endpoint, or the
            error the attempt raised.
    """

    name: str
    status: str
    detail: str


def _python_check() -> CheckOutcome:
    """Report the interpreter running the CLI.

    Returns:
        CheckOutcome: Always ``ok``; the version is the evidence.
    """
    return CheckOutcome(
        "python",
        _OK,
        f"{platform.python_version()} ({sys.executable})",
    )


def _sdk_check() -> CheckOutcome:
    """Report the installed SDK version.

    Returns:
        CheckOutcome: Always ``ok``; a broken install could not have
        reached this line.
    """
    from tempest_fastapi_sdk import __version__

    return CheckOutcome("sdk", _OK, f"tempest-fastapi-sdk {__version__}")


def _settings_check(discovery: SettingsDiscovery) -> CheckOutcome:
    """Report whether the project's settings could be loaded.

    Three states, not two. A directory that is not a Tempest project at
    all (no ``<root>/core/settings.py``) is ``skip`` — the operator may
    be standing outside the project, which is not a defect. A settings
    file that exists but yields nothing usable is ``fail``: the project
    asked to be diagnosed and its settings could not be read, which is
    exactly what the operator needs told, and never the "no
    core/settings.py here" that would send them looking for a file they
    already have.

    Args:
        discovery (SettingsDiscovery): What the working directory exposed.

    Returns:
        CheckOutcome: ``ok`` naming the class; ``skip`` when no settings
        file exists; ``fail`` naming the reason otherwise.
    """
    if discovery.candidates:
        return CheckOutcome(
            "settings",
            _OK,
            type(discovery.candidates[0]).__name__,
        )
    if not discovery.has_settings_file:
        return CheckOutcome(
            "settings",
            _SKIP,
            "no <root>/core/settings.py here — run inside the project root",
        )
    detail = discovery.notes[-1] if discovery.notes else "no usable settings"
    return CheckOutcome("settings", _FAIL, detail.removeprefix("note: "))


def _is_untouched_default(settings: Any, field: str, *env_vars: str) -> bool:
    """Return whether a settings field still holds the mixin's default.

    ``EmailSettings`` defaults ``SMTP_HOST`` to ``localhost``,
    ``StorageSettings`` defaults ``STORAGE_ENDPOINT`` to
    ``localhost:9000``, ``RedisSettings`` defaults ``REDIS_URL`` to
    ``redis://localhost:6379/0`` and ``RabbitMQSettings`` defaults
    ``RABBITMQ_URL`` to ``amqp://guest:guest@localhost:5672/``, so a
    project that composes the mixin without using the capability looks
    configured — and a probe could even answer ``ok`` from another
    project's server on the same port (#1044). Connecting anyway would
    report a failure the operator never asked for — the same reasoning
    ``check_secrets`` uses when it compares a secret against
    ``model_fields[name].default``.

    Args:
        settings (Any): The project's settings instance.
        field (str): The field name to inspect.
        *env_vars (str): Every environment variable that would override
            it — a renamed field still reads its deprecated name.

    Returns:
        bool: True when the environment is silent and the value equals
        the declared default.
    """
    if any(os.environ.get(name) for name in env_vars):
        return False
    fields = getattr(type(settings), "model_fields", {})
    declared = fields.get(field)
    if declared is None:
        return False
    return bool(getattr(settings, field, None) == declared.default)


def _database_check(settings: Any) -> CheckOutcome:
    """Connect to the database and run its health check.

    Args:
        settings (Any): The project's settings, or ``None``.

    Returns:
        CheckOutcome: ``ok`` with the redacted URL, ``fail`` with the
        driver's message, or ``skip`` when no URL is configured.
    """
    url = os.environ.get("DATABASE_URL") or getattr(settings, "DATABASE_URL", "")
    if not url:
        return CheckOutcome("database", _SKIP, "no DATABASE_URL")

    async def _probe() -> tuple[bool, str]:
        from tempest_fastapi_sdk.cli._database import cli_database_manager

        manager = cli_database_manager(url)
        await manager.connect()
        try:
            return (await manager.health_check(), manager.db_url_safe)
        finally:
            await manager.disconnect()

    try:
        alive, safe_url = asyncio.run(_probe())
    except Exception as exc:
        return CheckOutcome(
            "database",
            _FAIL,
            f"{type(exc).__name__}: {mask_url_password(str(exc))}",
        )
    return CheckOutcome(
        "database",
        _OK if alive else _FAIL,
        safe_url if alive else f"{safe_url} did not answer SELECT 1",
    )


def _redis_check(settings: Any, timeout: float) -> CheckOutcome:
    """Connect to Redis and send ``PING``.

    Args:
        settings (Any): The project's settings, or ``None``.
        timeout (float): Seconds to wait for the connection.

    Returns:
        CheckOutcome: ``ok``, ``fail`` with the driver's message, or
        ``skip`` when Redis is not configured or the extra is absent.
    """
    url = os.environ.get("REDIS_URL") or getattr(settings, "REDIS_URL", "")
    if not url:
        return CheckOutcome("redis", _SKIP, "no REDIS_URL")
    if _is_untouched_default(settings, "REDIS_URL", "REDIS_URL"):
        return CheckOutcome("redis", _SKIP, "REDIS_URL is still the mixin default")

    async def _probe() -> bool:
        from tempest_fastapi_sdk.cache import AsyncRedisManager

        manager = AsyncRedisManager(
            url,
            socket_connect_timeout=timeout,
            socket_timeout=timeout,
        )
        await manager.connect()
        try:
            return await manager.health_check()
        finally:
            await manager.disconnect()

    try:
        alive = asyncio.run(_probe())
    except ImportError:
        return CheckOutcome("redis", _SKIP, "the [cache] extra is not installed")
    except Exception as exc:
        return CheckOutcome(
            "redis",
            _FAIL,
            f"{type(exc).__name__}: {mask_url_password(str(exc))}",
        )
    return CheckOutcome("redis", _OK if alive else _FAIL, mask_url_password(url))


def _rabbitmq_check(settings: Any) -> CheckOutcome:
    """Open the broker connection and close it again.

    After the start handshake, :meth:`AsyncQueueManager.health_check`
    runs the FastStream broker's ``ping``: a broker that connects,
    answers the ping and closes is one the service can publish through.

    Args:
        settings (Any): The project's settings, or ``None``.

    Returns:
        CheckOutcome: ``ok``, ``fail`` with the error, or ``skip`` when
        RabbitMQ is not configured or the extra is absent.
    """
    url = os.environ.get("RABBITMQ_URL") or getattr(settings, "RABBITMQ_URL", "")
    if not url:
        return CheckOutcome("rabbitmq", _SKIP, "no RABBITMQ_URL")
    if _is_untouched_default(settings, "RABBITMQ_URL", "RABBITMQ_URL"):
        return CheckOutcome(
            "rabbitmq", _SKIP, "RABBITMQ_URL is still the mixin default"
        )

    async def _probe() -> bool:
        from faststream.rabbit import RabbitBroker

        from tempest_fastapi_sdk.queue import AsyncQueueManager

        manager = AsyncQueueManager(RabbitBroker(url))
        await manager.connect()
        try:
            return bool(await manager.health_check())
        finally:
            await manager.disconnect()

    try:
        started = asyncio.run(_probe())
    except ImportError:
        return CheckOutcome("rabbitmq", _SKIP, "the [queue] extra is not installed")
    except Exception as exc:
        return CheckOutcome(
            "rabbitmq",
            _FAIL,
            f"{type(exc).__name__}: {mask_url_password(str(exc))}",
        )
    return CheckOutcome("rabbitmq", _OK if started else _FAIL, mask_url_password(url))


def _smtp_check(settings: Any, timeout: float) -> CheckOutcome:
    """Open the SMTP connection without sending anything.

    Args:
        settings (Any): The project's settings, or ``None``.
        timeout (float): Seconds to wait for the connection.

    Returns:
        CheckOutcome: ``ok`` naming host and port, ``fail`` with the
        error, or ``skip`` when the project composes no
        ``EmailSettings`` or switched it off (``EMAIL_ENABLED=false``).
    """
    host = getattr(settings, "SMTP_HOST", "")
    port = getattr(settings, "SMTP_PORT", 0)
    if getattr(settings, "EMAIL_ENABLED", True) is False:
        return CheckOutcome("smtp", _SKIP, "EMAIL_ENABLED=false")
    if not host:
        return CheckOutcome("smtp", _SKIP, "no SMTP_HOST")
    if _is_untouched_default(settings, "SMTP_HOST", "SMTP_HOST"):
        return CheckOutcome("smtp", _SKIP, "SMTP_HOST is still the mixin default")

    async def _probe() -> None:
        import aiosmtplib

        client = aiosmtplib.SMTP(hostname=host, port=int(port), timeout=timeout)
        await client.connect()
        await client.quit()

    try:
        asyncio.run(_probe())
    except ImportError:
        return CheckOutcome("smtp", _SKIP, "the [email] extra is not installed")
    except Exception as exc:
        return CheckOutcome(
            "smtp", _FAIL, f"{host}:{port} — {type(exc).__name__}: {exc}"
        )
    return CheckOutcome("smtp", _OK, f"{host}:{port}")


def _secret_text(value: object) -> str:
    """Unwrap a settings secret into the plain text a client takes.

    The SDK mixins hold their secrets as ``SecretStr`` (``str()`` of one
    is ``**********``); a hand-written settings class may still hold a
    plain ``str``. Both come out as the real value.

    Args:
        value (object): The field value, ``SecretStr`` or ``str``.

    Returns:
        str: The secret in clear text.
    """
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    return str(value)


def _minio_check(settings: Any) -> CheckOutcome:
    """List the buckets, which is the cheapest authenticated call.

    Args:
        settings (Any): The project's settings, or ``None``.

    Returns:
        CheckOutcome: ``ok`` with the bucket count, ``fail`` with the
        error, or ``skip`` when MinIO is not configured or switched off
        (``STORAGE_ENABLED=false``).
    """
    endpoint = getattr(settings, "STORAGE_ENDPOINT", "")
    if getattr(settings, "STORAGE_ENABLED", True) is False:
        return CheckOutcome("minio", _SKIP, "STORAGE_ENABLED=false")
    if not endpoint:
        return CheckOutcome("minio", _SKIP, "no STORAGE_ENDPOINT")
    if _is_untouched_default(
        settings, "STORAGE_ENDPOINT", "STORAGE_ENDPOINT", "MINIO_ENDPOINT"
    ):
        return CheckOutcome(
            "minio", _SKIP, "STORAGE_ENDPOINT is still the mixin default"
        )
    try:
        from minio import Minio

        client = Minio(
            endpoint,
            access_key=getattr(settings, "STORAGE_ACCESS_KEY", ""),
            secret_key=_secret_text(getattr(settings, "STORAGE_SECRET_KEY", "")),
            secure=bool(getattr(settings, "STORAGE_SECURE", True)),
        )
        buckets = client.list_buckets()
    except ImportError:
        return CheckOutcome("minio", _SKIP, "the [minio] extra is not installed")
    except Exception as exc:
        return CheckOutcome("minio", _FAIL, f"{endpoint} — {type(exc).__name__}: {exc}")
    return CheckOutcome("minio", _OK, f"{endpoint} ({len(buckets)} bucket(s))")


def _config_checks(settings: Any) -> CheckOutcome:
    """Run the registered configuration checks over the settings.

    This is the static half — the same registry ``tempest check-config``
    walks — folded in so one command answers both halves of "is this
    deployment sane".

    Args:
        settings (Any): The project's settings, or ``None``.

    Returns:
        CheckOutcome: ``ok`` when nothing reaches error level, ``fail``
        with the count and the first message otherwise, or ``skip``
        without settings.
    """
    if settings is None:
        return CheckOutcome("config checks", _SKIP, "no settings to check")
    from tempest_fastapi_sdk.checks import run_checks

    messages = run_checks(settings)
    errors = [message for message in messages if message.is_serious()]
    if errors:
        return CheckOutcome(
            "config checks",
            _FAIL,
            f"{len(errors)} error(s), first: {errors[0].message}",
        )
    warnings = [message for message in messages if not message.is_serious()]
    return CheckOutcome(
        "config checks",
        _OK,
        f"no error ({len(warnings)} warning(s))",
    )


def doctor_command(
    timeout: float = typer.Option(
        10.0,
        "--timeout",
        min=0.1,
        help=(
            "Seconds to wait for each network probe. Honoured by the Redis "
            "and SMTP checks; the database and object-store clients use "
            "their own driver timeouts."
        ),
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Print the report as a JSON array instead of a table.",
    ),
) -> None:
    """Connect to everything this service depends on and report back.

    Unlike ``tempest check-config``, which only reads the settings, each
    line here is the result of a real connection. A dependency the
    project never configured reads ``skip``, never ``ok``.

    Raises:
        typer.Exit: Exit code 1 when any check failed, so the command
            works as a deployment smoke test.
    """
    discovery = discover_settings()
    settings = discovery.candidates[0] if discovery.candidates else None
    outcomes = [
        _python_check(),
        _sdk_check(),
        _settings_check(discovery),
        _database_check(settings),
        _redis_check(settings, timeout),
        _rabbitmq_check(settings),
        _smtp_check(settings, timeout),
        _minio_check(settings),
        _config_checks(settings),
    ]

    if as_json:
        typer.echo(
            json.dumps(
                [
                    {
                        "name": outcome.name,
                        "status": outcome.status,
                        "detail": outcome.detail,
                    }
                    for outcome in outcomes
                ],
                indent=2,
            )
        )
    else:
        width = max(len(outcome.name) for outcome in outcomes)
        for outcome in outcomes:
            typer.echo(
                f"{outcome.status.upper().ljust(4)}  "
                f"{outcome.name.ljust(width)}  {outcome.detail}"
            )

    failures = [outcome for outcome in outcomes if outcome.status == _FAIL]
    if failures:
        typer.echo(
            f"{len(failures)} check(s) failed: "
            f"{', '.join(outcome.name for outcome in failures)}",
            err=True,
        )
        raise typer.Exit(1)


__all__: list[str] = [
    "CheckOutcome",
    "doctor_command",
]

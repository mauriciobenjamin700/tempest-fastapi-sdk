"""The ``send-verification`` and ``trust-emails`` commands of ``tempest user``."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import typer

from tempest_fastapi_sdk.cli._user_loaders import (
    _build_auth_service,
    _build_mailer,
    _load_user_model,
    _load_user_token_model,
    _resolve_database_url,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.auth import UserAuthService

_MODEL_OPTION: str = "src.db.models:UserModel"
_TOKEN_MODEL_OPTION: str = "src.db.models:UserTokenModel"


async def _send_verifications(
    database_url: str,
    service: UserAuthService,
    *,
    email: str | None,
    limit: int,
    delay: float,
) -> tuple[int, int]:
    """Mail the verification link to one account or to a batch.

    Each account is committed on its own, so a run that stops halfway keeps
    the links it already sent and the next one continues from there.

    Args:
        database_url (str): The resolved database URL.
        service (UserAuthService): The service, with the mailer wired.
        email (str | None): One account, or ``None`` for the batch.
        limit (int): The most accounts of a batch.
        delay (float): Seconds between two messages.

    Returns:
        tuple[int, int]: How many links went out, and how many accounts
        were skipped or refused by the server.

    Raises:
        LookupError: When ``email`` matches no account.
    """
    from sqlalchemy import select

    from tempest_fastapi_sdk.cli._database import cli_database_manager

    db = cli_database_manager(database_url)
    await db.connect()
    sent = 0
    left = 0
    try:
        async with db.get_session_context() as session:
            if email is None:
                users = await service.list_unverified_users(session, limit=limit)
            else:
                model = service.user_model
                found = await session.execute(
                    select(model).where(model.email == email.strip().lower())
                )
                users = list(found.scalars().all())
                if not users:
                    raise LookupError(email)
            user_ids = [user.id for user in users]
            for position, user_id in enumerate(user_ids):
                if position and delay:
                    await asyncio.sleep(delay)
                user = await service.get_user(user_id, session)
                if await service.send_email_verification(session, user=user):
                    sent += 1
                else:
                    left += 1
                await session.commit()
    finally:
        await db.disconnect()
    return sent, left


def user_send_verification(
    email: str | None = typer.Option(
        None,
        "--email",
        "-e",
        help="Send to this account only.",
    ),
    all_unverified: bool = typer.Option(
        False,
        "--all",
        help="Send to every active account with an unconfirmed e-mail.",
    ),
    limit: int = typer.Option(
        100,
        "--limit",
        min=1,
        help="Most accounts of one --all run. Run again for the next ones.",
    ),
    delay: float = typer.Option(
        1.0,
        "--delay",
        min=0.0,
        help="Seconds between two messages.",
    ),
    template_dir: Path | None = typer.Option(
        None,
        "--template-dir",
        help="The project's e-mail templates. Defaults to the SDK's own.",
    ),
    model: str = typer.Option(
        _MODEL_OPTION,
        "--model",
        help="Dotted spec for the concrete UserModel.",
    ),
    token_model: str = typer.Option(
        _TOKEN_MODEL_OPTION,
        "--token-model",
        help="Dotted spec for the single-use token model.",
    ),
) -> None:
    """Mail the link that confirms the e-mail of an existing account."""
    if all_unverified == (email is not None):
        typer.echo("error: pass either --email or --all.", err=True)
        raise typer.Exit(2)
    from tempest_fastapi_sdk.exceptions.integration import (
        IntegrationDisabledException,
    )

    service = _build_auth_service(
        _load_user_model(model),
        None,
        token_model=_load_user_token_model(token_model),
        email=_build_mailer(template_dir),
    )
    try:
        sent, left = asyncio.run(
            _send_verifications(
                _resolve_database_url(),
                service,
                email=email,
                limit=limit,
                delay=delay,
            )
        )
    except LookupError as exc:
        typer.echo(f"error: no user found with email {email!r}.", err=True)
        raise typer.Exit(1) from exc
    except (RuntimeError, IntegrationDisabledException) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Sent {sent} verification link(s); {left} not sent.")
    if left:
        typer.echo(
            "note: an account is not sent a link when it is already verified, "
            "inactive, refuses e-mailed links, or the server refused the "
            "message (see the log).",
            err=True,
        )
        raise typer.Exit(1)


async def _trust_emails(
    database_url: str,
    service: UserAuthService,
    *,
    created_before: datetime,
    allow: bool | None,
) -> int:
    """Mark the accounts of a legacy base as verified.

    Args:
        database_url (str): The resolved database URL.
        service (UserAuthService): The service.
        created_before (datetime): Only accounts older than this.
        allow (bool | None): ``True`` when the flag was given, ``None`` to
            read the setting.

    Returns:
        int: How many accounts were marked.
    """
    from tempest_fastapi_sdk.cli._database import cli_database_manager

    db = cli_database_manager(database_url)
    await db.connect()
    try:
        async with db.get_session_context() as session:
            marked = await service.trust_unverified_emails(
                session, created_before=created_before, allow=allow
            )
            await session.commit()
            return marked
    finally:
        await db.disconnect()


def user_trust_emails(
    created_before: datetime = typer.Option(
        ...,
        "--created-before",
        help="Only accounts created before this moment (UTC).",
    ),
    without_proof: bool = typer.Option(
        False,
        "--without-proof",
        help=(
            "Accept that nobody confirmed these addresses. Not needed with "
            "AUTH_ALLOW_UNPROVEN_EMAIL_VERIFICATION=true."
        ),
    ),
    model: str = typer.Option(
        _MODEL_OPTION,
        "--model",
        help="Dotted spec for the concrete UserModel.",
    ),
) -> None:
    """Mark existing accounts as verified without a confirmed link."""
    moment = (
        created_before.replace(tzinfo=UTC)
        if created_before.tzinfo is None
        else created_before
    )
    service = _build_auth_service(_load_user_model(model), None)
    try:
        marked = asyncio.run(
            _trust_emails(
                _resolve_database_url(),
                service,
                created_before=moment,
                allow=True if without_proof else None,
            )
        )
    except PermissionError as exc:
        typer.echo(
            "error: marking e-mails as verified without proof is off. Pass "
            "--without-proof or set AUTH_ALLOW_UNPROVEN_EMAIL_VERIFICATION=true.",
            err=True,
        )
        raise typer.Exit(2) from exc
    typer.echo(f"Marked {marked} account(s) as verified without proof.")


__all__: list[str] = ["user_send_verification", "user_trust_emails"]

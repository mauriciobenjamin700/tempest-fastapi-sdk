"""Password policy and the write operations of ``tempest user``."""

from __future__ import annotations

import asyncio
from getpass import getpass
from typing import TYPE_CHECKING, Any, cast

import typer

from tempest_fastapi_sdk.cli._user_loaders import (
    DEFAULT_USER_CREATED_EVENT,
    DEFAULT_USER_MFA_RESET_EVENT,
    DEFAULT_USER_PASSWORD_SET_EVENT,
    _build_auth_service,
    _load_project_settings,
    _read_mfa_code,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.db import (
        BaseAuditLogModel,
        BaseUserModel,
        BaseUserRecoveryCodeModel,
        BaseUserRefreshTokenModel,
        BaseWebAuthnCredentialModel,
    )
    from tempest_fastapi_sdk.utils.password import PasswordPolicy


_POLICY_SETTINGS_FIELDS: tuple[str, ...] = (
    "AUTH_PASSWORD_MIN_LENGTH",
    "AUTH_PASSWORD_MAX_BYTES",
    "AUTH_PASSWORD_REQUIRE_COMPLEXITY",
)
"""The three ``AuthSettings`` fields :class:`PasswordPolicy` is built from.

Checked one by one before calling ``PasswordPolicy.from_settings``: a
project composes only the mixins it uses, so a ``Settings`` without
``AuthSettings`` is ordinary, not broken, and must fall back to the
defaults rather than raise ``AttributeError`` at the operator.
"""


def _resolve_password_policy() -> PasswordPolicy:
    """Read the project's password policy, or fall back to the defaults.

    The CLI writes to the same column ``signup`` and the admin panel
    write to, so it has to accept exactly the same passwords they do.
    Hard-coding a floor here is how the three drift: a value the CLI
    seeds is then rejected the first time its owner tries to change it.

    Reads ``src.core.settings:settings`` when the scaffolded layout is
    present and it carries the ``AUTH_PASSWORD_*`` fields; anything else
    — no project on disk, a ``Settings`` that never composed
    ``AuthSettings``, an import that blows up — yields the
    :class:`PasswordPolicy` defaults, which mirror the ``AuthSettings``
    field defaults.

    Returns:
        PasswordPolicy: The rules a plaintext password must satisfy.
    """
    from tempest_fastapi_sdk.utils.password import PasswordPolicy as _PasswordPolicy

    try:
        settings = _load_project_settings()
    except Exception:
        return _PasswordPolicy()
    if settings is None:
        return _PasswordPolicy()
    if not all(hasattr(settings, name) for name in _POLICY_SETTINGS_FIELDS):
        return _PasswordPolicy()
    return _PasswordPolicy.from_settings(settings)


def _validate_password(password: str) -> None:
    """Reject a plaintext the project's password policy refuses.

    Runs before anything touches the database, so a password bcrypt
    cannot hash (over 72 UTF-8 bytes) exits with a message naming the
    bound instead of surfacing the ``ValueError`` from
    ``PasswordUtils.hash`` as a traceback.

    Args:
        password (str): The plaintext to check.

    Raises:
        typer.Exit: With code 2 when the policy rejects it.
    """
    from tempest_fastapi_sdk.utils.password import check_password_policy

    violation = check_password_policy(password, _resolve_password_policy())
    if violation is not None:
        typer.echo(f"error: {violation.message}.", err=True)
        raise typer.Exit(2)


def _read_password(password: str | None) -> str:
    """Return a validated plaintext, prompting twice when none was given.

    Omitting ``--password`` keeps the secret out of shell history and
    out of the process list, so the prompt is the recommended path and
    the confirmation catches the typo that would otherwise lock the
    account out.

    Args:
        password (str | None): The value of ``--password``, or ``None``
            to read it from the terminal.

    Returns:
        str: The plaintext, already checked against the policy.

    Raises:
        typer.Exit: With code 2 when the two prompts disagree or the
            policy rejects the password.
    """
    if not password:
        password = getpass("Password: ")
        confirm = getpass("Confirm: ")
        if password != confirm:
            typer.echo("error: passwords do not match.", err=True)
            raise typer.Exit(2)
    _validate_password(password)
    return password


async def _create_user(
    database_url: str,
    user_model: type[BaseUserModel],
    *,
    email: str,
    password: str,
    is_admin: bool,
    extra: dict[str, Any] | None = None,
    recovery_code_model: type[BaseUserRecoveryCodeModel] | None = None,
    audit_model: type[BaseAuditLogModel] | None = None,
    event: str = DEFAULT_USER_CREATED_EVENT,
) -> tuple[str, list[str]]:
    """Insert one user row, return its id as a string.

    With ``recovery_code_model`` the second factor is enrolled before
    anything is committed: the URI drawn as a terminal QR code (when
    ``segno`` is installed), the ``otpauth://`` URI and the secret are
    printed, the operator types a code from the authenticator app (up to
    :data:`MFA_CODE_ATTEMPTS` times), and only an accepted code lets the row
    reach the database. With ``audit_model`` a ``record_event`` row is
    written in that same transaction, so the account and its audit entry
    land together or not at all.

    Args:
        database_url (str): The resolved database URL.
        user_model (type[BaseUserModel]): The concrete user model.
        email (str): Login identifier, stored lowercased.
        password (str): Plaintext password, hashed before the insert.
        is_admin (bool): Whether the user may log in to ``/admin``.
        extra (dict[str, Any] | None): Values for the model's own
            columns, already validated and converted.
        recovery_code_model (type[BaseUserRecoveryCodeModel] | None): The
            project's recovery-code table; given, MFA is enrolled and
            confirmed before the commit.
        audit_model (type[BaseAuditLogModel] | None): The project's audit
            table; given, ``event`` is recorded for the new user.
        event (str): The audit event name.

    Returns:
        tuple[str, list[str]]: The new row's id and the plaintext recovery
        codes (empty without MFA), to be shown once.

    Raises:
        ConflictException: When the insert is rejected by the database.
        typer.Exit: With code 1 when no valid MFA code was typed, or when
            a table the command writes to does not exist yet (a database
            never migrated with ``tempest db upgrade``); nothing is written.
    """
    from sqlalchemy import Table

    from tempest_fastapi_sdk import BaseRepository
    from tempest_fastapi_sdk.cli._database import (
        cli_database_manager,
        missing_tables,
    )
    from tempest_fastapi_sdk.exceptions import (
        ConflictException,
        UnauthorizedException,
    )
    from tempest_fastapi_sdk.utils.totp import provisioning_qr_terminal

    db = cli_database_manager(database_url)
    await db.connect()
    try:
        touched: list[type[Any]] = [user_model]
        if recovery_code_model is not None:
            touched.append(recovery_code_model)
        if audit_model is not None:
            touched.append(audit_model)
        absent = await missing_tables(
            db,
            [cast(Table, model.__table__) for model in touched],
        )
        if absent:
            typer.echo(
                f"error: table(s) {', '.join(absent)} not found in the "
                "database. Run `tempest db upgrade` first; nothing was "
                "written.",
                err=True,
            )
            raise typer.Exit(1)
        async with db.get_session_context() as session:
            user = user_model(
                email=email.lower(),
                is_admin=is_admin,
                is_active=True,
                **(extra or {}),
            )
            await asyncio.to_thread(user.set_password, password)
            session.add(user)
            try:
                await session.flush()
            except Exception as exc:
                await session.rollback()
                raise ConflictException(
                    message=f"could not insert user: {exc}",
                ) from exc
            codes: list[str] = []
            if recovery_code_model is not None:
                service = _build_auth_service(user_model, None)
                secret, uri, codes = await service.mfa_enroll(
                    session,
                    user=user,
                    recovery_code_model=recovery_code_model,
                )
                typer.echo("Add this account to the authenticator app:")
                try:
                    drawing: str | None = provisioning_qr_terminal(uri)
                except ImportError:
                    drawing = None
                if drawing is not None:
                    typer.echo(drawing)
                typer.echo(f"  otpauth URI: {uri}")
                typer.echo(f"  secret:      {secret}")

                async def confirm(code: str) -> bool:
                    """Confirm the enrollment with ``code``.

                    Args:
                        code (str): The code the operator typed.

                    Returns:
                        bool: Whether the service accepted it.
                    """
                    try:
                        await service.mfa_confirm(
                            session,
                            user=user,
                            code=code,
                            revoke_sessions=False,
                        )
                    except UnauthorizedException:
                        return False
                    return True

                if not await _read_mfa_code(confirm):
                    typer.echo(
                        "error: no valid MFA code, nothing was written.",
                        err=True,
                    )
                    raise typer.Exit(1)
            if audit_model is not None:
                await BaseRepository(
                    session,
                    model=user_model,
                    audit_model=audit_model,
                    autocommit=False,
                ).record_event(
                    event,
                    subject=user,
                    actor="cli",
                    changes={
                        "email": user.email,
                        "is_admin": is_admin,
                        "mfa_enrolled": recovery_code_model is not None,
                    },
                )
            try:
                await session.commit()
            except Exception as exc:
                await session.rollback()
                raise ConflictException(
                    message=f"could not insert user: {exc}",
                ) from exc
            await session.refresh(user)
            return str(user.id), codes
    finally:
        await db.disconnect()


async def _set_user_admin(
    database_url: str,
    user_model: type[BaseUserModel],
    *,
    email: str,
    is_admin: bool,
) -> str | None:
    """Flip ``is_admin`` for one user, found by email.

    Args:
        database_url (str): The resolved database URL.
        user_model (type[BaseUserModel]): The concrete user model.
        email (str): Email of the user to update (normalized to lower).
        is_admin (bool): The new ``is_admin`` value.

    Returns:
        str | None: The user's id as a string, or ``None`` when no user
        matches the email.
    """
    from sqlalchemy import select

    from tempest_fastapi_sdk.cli._database import cli_database_manager

    db = cli_database_manager(database_url)
    await db.connect()
    try:
        async with db.get_session_context() as session:
            result = await session.execute(
                select(user_model).where(user_model.email == email.lower()),
            )
            user = result.scalar_one_or_none()
            if user is None:
                return None
            user.is_admin = is_admin
            await session.commit()
            await session.refresh(user)
            return str(user.id)
    finally:
        await db.disconnect()


async def _set_user_password(
    database_url: str,
    user_model: type[BaseUserModel],
    *,
    email: str,
    password: str,
    refresh_token_model: type[BaseUserRefreshTokenModel] | None,
    recovery_code_model: type[BaseUserRecoveryCodeModel] | None = None,
    webauthn_credential_model: type[BaseWebAuthnCredentialModel] | None = None,
    audit_model: type[BaseAuditLogModel] | None = None,
    event: str = DEFAULT_USER_PASSWORD_SET_EVENT,
) -> tuple[str, int, int] | None:
    """Re-hash one user's password, found by email, and kill its sessions.

    The revocation runs inside the same transaction as the new hash, so
    the two land together: a commit that wrote the password but not the
    revocation would leave every stolen refresh token exchangeable
    against an account whose owner believes it was just secured. With
    ``webauthn_credential_model`` every passkey of the user is deleted in
    that same transaction
    (:meth:`~tempest_fastapi_sdk.auth.UserAuthService.revoke_user_passkeys`):
    a passkey signs in without the password, so one registered by whoever
    held the account would survive the rotation.

    An account with MFA active (and the ``AUTH_MFA_ENABLED`` kill-switch on,
    as at login) is changed through
    :meth:`~tempest_fastapi_sdk.auth.UserAuthService.change_password_with_mfa`:
    the operator types a TOTP code — or a recovery code, when
    ``recovery_code_model`` is known — up to :data:`MFA_CODE_ATTEMPTS`
    times, and without an accepted one nothing is written. Only an account
    with ``totp_enabled_at`` set, or a run that deletes passkeys, builds the
    service at all, so a project with neither never has its settings read
    here.

    With ``audit_model`` a ``record_event`` row is written before the single
    commit, carrying how many sessions and passkeys the rotation revoked, so
    the rotation and its audit entry land together or not at all -- the
    same contract as ``mfa-reset``.

    Args:
        database_url (str): The resolved database URL.
        user_model (type[BaseUserModel]): The concrete user model.
        email (str): Email of the user to update (normalized to lower).
        password (str): The new plaintext, hashed before the update.
        refresh_token_model (type[BaseUserRefreshTokenModel] | None):
            The project's concrete refresh-token table, or ``None`` to
            leave existing sessions alone.
        recovery_code_model (type[BaseUserRecoveryCodeModel] | None): The
            project's recovery-code table, or ``None`` to accept TOTP codes
            only.
        webauthn_credential_model (type[BaseWebAuthnCredentialModel] | None):
            The project's passkey table, or ``None`` to leave passkeys
            alone.
        audit_model (type[BaseAuditLogModel] | None): The project's audit
            table; given, ``event`` is recorded for the user.
        event (str): The audit event name.

    Returns:
        tuple[str, int, int] | None: The user's id, how many refresh tokens
        were revoked and how many passkeys were deleted, or ``None`` when no
        user matches the email.

    Raises:
        typer.Exit: With code 1 when the account has MFA active and no
            valid code was typed.
    """
    from sqlalchemy import select

    from tempest_fastapi_sdk.auth.service import revoke_user_refresh_tokens
    from tempest_fastapi_sdk.cli._database import cli_database_manager
    from tempest_fastapi_sdk.db.mixins import MFAMixin
    from tempest_fastapi_sdk.exceptions import (
        UnauthorizedException,
        ValidationException,
    )

    db = cli_database_manager(database_url)
    await db.connect()
    try:
        async with db.get_session_context() as session:
            result = await session.execute(
                select(user_model).where(user_model.email == email.lower()),
            )
            user = result.scalar_one_or_none()
            if user is None:
                return None
            service = (
                _build_auth_service(user_model, None, webauthn_credential_model)
                if (isinstance(user, MFAMixin) and user.totp_enabled_at is not None)
                or webauthn_credential_model is not None
                else None
            )
            if service is not None and service.is_mfa_enrolled(user):

                async def change(code: str) -> bool:
                    """Change the password on proof of ``code``.

                    Args:
                        code (str): The code the operator typed.

                    Returns:
                        bool: Whether the service accepted it.

                    Raises:
                        typer.Exit: With code 2 when the project's
                            ``AuthSettings`` policy refuses the password.
                    """
                    try:
                        await service.change_password_with_mfa(
                            session,
                            user=user,
                            code=code,
                            new_password=password,
                            recovery_code_model=recovery_code_model,
                            revoke_sessions=False,
                        )
                    except UnauthorizedException:
                        return False
                    except ValidationException as exc:
                        typer.echo(f"error: {exc.message}.", err=True)
                        raise typer.Exit(2) from exc
                    return True

                typer.echo(f"{email.lower()} has MFA active.")
                if not await _read_mfa_code(change):
                    typer.echo(
                        "error: no valid MFA code, the password was not changed.",
                        err=True,
                    )
                    raise typer.Exit(1)
            else:
                await asyncio.to_thread(user.set_password, password)
            revoked = 0
            if refresh_token_model is not None:
                revoked = await revoke_user_refresh_tokens(
                    session,
                    refresh_token_model,
                    user_id=user.id,
                )
            removed = 0
            if service is not None and webauthn_credential_model is not None:
                removed = await service.revoke_user_passkeys(
                    session,
                    user_id=user.id,
                )
            if audit_model is not None:
                from tempest_fastapi_sdk import BaseRepository

                await BaseRepository(
                    session,
                    model=user_model,
                    audit_model=audit_model,
                    autocommit=False,
                ).record_event(
                    event,
                    subject=user,
                    actor="cli",
                    changes={
                        "password_changed": True,
                        "sessions_revoked": revoked,
                        "passkeys_revoked": removed,
                    },
                )
            await session.commit()
            await session.refresh(user)
            return str(user.id), revoked, removed
    finally:
        await db.disconnect()


async def _reset_user_mfa(
    database_url: str,
    user_model: type[BaseUserModel],
    *,
    email: str,
    recovery_code_model: type[BaseUserRecoveryCodeModel],
    refresh_token_model: type[BaseUserRefreshTokenModel] | None,
    audit_model: type[BaseAuditLogModel] | None = None,
    event: str = DEFAULT_USER_MFA_RESET_EVENT,
    webauthn_credential_model: type[BaseWebAuthnCredentialModel] | None = None,
) -> tuple[str, int, int] | None:
    """Switch one user's MFA off, found by email, without proof of the factor.

    Runs :meth:`~tempest_fastapi_sdk.auth.UserAuthService.mfa_reset`, which
    clears the TOTP columns and deletes the recovery codes; with
    ``refresh_token_model`` it also revokes every refresh token of the
    user, and with ``webauthn_credential_model`` it deletes every passkey
    of the user
    (:meth:`~tempest_fastapi_sdk.auth.UserAuthService.revoke_user_passkeys`).
    With ``audit_model`` a ``record_event`` row is written before the
    single commit, so the reset and its audit entry land together or not
    at all.

    Args:
        database_url (str): The resolved database URL.
        user_model (type[BaseUserModel]): The concrete user model, with
            :class:`~tempest_fastapi_sdk.db.MFAMixin` composed in.
        email (str): Email of the user (normalized to lower).
        recovery_code_model (type[BaseUserRecoveryCodeModel]): The
            project's recovery-code table, whose rows for the user are
            deleted.
        refresh_token_model (type[BaseUserRefreshTokenModel] | None): The
            project's refresh-token table, or ``None`` to leave existing
            sessions alone.
        audit_model (type[BaseAuditLogModel] | None): The project's audit
            table; given, ``event`` is recorded for the user.
        event (str): The audit event name.
        webauthn_credential_model (type[BaseWebAuthnCredentialModel] | None):
            The project's passkey table, or ``None`` to leave passkeys
            alone.

    Returns:
        tuple[str, int, int] | None: The user's id, how many refresh tokens
        were revoked and how many passkeys were deleted, or ``None`` when no
        user matches the email.

    Raises:
        typer.Exit: With code 2 when the account has no MFA active; nothing
            is written.
    """
    from sqlalchemy import select

    from tempest_fastapi_sdk import BaseRepository
    from tempest_fastapi_sdk.cli._database import cli_database_manager
    from tempest_fastapi_sdk.exceptions import ValidationException

    db = cli_database_manager(database_url)
    await db.connect()
    try:
        async with db.get_session_context() as session:
            result = await session.execute(
                select(user_model).where(user_model.email == email.lower()),
            )
            user = result.scalar_one_or_none()
            if user is None:
                return None
            service = _build_auth_service(
                user_model,
                refresh_token_model,
                webauthn_credential_model,
            )
            try:
                revoked = await service.mfa_reset(
                    session,
                    user=user,
                    recovery_code_model=recovery_code_model,
                    revoke_sessions=refresh_token_model is not None,
                    revoke_passkeys=False,
                )
            except ValidationException as exc:
                typer.echo(
                    f"error: {email.lower()} has no MFA active, nothing to reset.",
                    err=True,
                )
                raise typer.Exit(2) from exc
            removed = await service.revoke_user_passkeys(session, user_id=user.id)
            if audit_model is not None:
                await BaseRepository(
                    session,
                    model=user_model,
                    audit_model=audit_model,
                    autocommit=False,
                ).record_event(
                    event,
                    subject=user,
                    actor="cli",
                    changes={
                        "mfa_enabled": False,
                        "sessions_revoked": revoked,
                        "passkeys_revoked": removed,
                    },
                )
            await session.commit()
            return str(user.id), revoked, removed
    finally:
        await db.disconnect()

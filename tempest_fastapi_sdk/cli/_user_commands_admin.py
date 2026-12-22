"""The ``mfa-reset``, ``show`` and account-state commands of ``tempest user``."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

import typer

from tempest_fastapi_sdk.cli import _user_loaders
from tempest_fastapi_sdk.cli._user_loaders import (
    _DEFAULT_RECOVERY_CODE_MODEL,
    _DEFAULT_REFRESH_TOKEN_MODEL,
    _DEFAULT_WEBAUTHN_CREDENTIAL_MODEL,
    DEFAULT_USER_MFA_RESET_EVENT,
    _find_default_recovery_code_model,
    _find_default_refresh_token_model,
    _load_audit_model,
    _load_recovery_code_model,
    _load_refresh_token_model,
    _load_user_model,
    _resolve_database_url,
    _resolve_webauthn_credential_model,
)
from tempest_fastapi_sdk.cli._user_reads import (
    _delete_user,
    _fetch_user,
    _list_user_sessions,
    _revoke_sessions,
    _set_user_active,
)
from tempest_fastapi_sdk.cli._user_writes import _reset_user_mfa, _set_user_admin

if TYPE_CHECKING:
    from tempest_fastapi_sdk.db import (
        BaseUserRefreshTokenModel,
        BaseWebAuthnCredentialModel,
    )


def user_mfa_reset(
    email: str = typer.Option(
        ...,
        "--email",
        "-e",
        help="Email of the user whose second factor is being removed.",
    ),
    yes: bool = typer.Option(
        False,
        "--yes",
        "-y",
        help="Confirm the reset. Required outside an interactive terminal.",
    ),
    model: str = typer.Option(
        "src.db.models:UserModel",
        "--model",
        help="Dotted spec for the concrete UserModel (with MFAMixin).",
    ),
    recovery_code_model: str | None = typer.Option(
        None,
        "--recovery-code-model",
        help=(
            "Dotted spec for the concrete recovery-code model, whose rows "
            f"for the user are deleted. Omitted, {_DEFAULT_RECOVERY_CODE_MODEL!r} "
            "is tried."
        ),
    ),
    refresh_token_model: str | None = typer.Option(
        None,
        "--refresh-token-model",
        help=(
            "Dotted spec for the concrete refresh-token model. Omitted, "
            f"{_DEFAULT_REFRESH_TOKEN_MODEL!r} is tried, so the user's "
            "sessions are revoked along with the factor whenever the "
            "project has that table."
        ),
    ),
    keep_sessions: bool = typer.Option(
        False,
        "--keep-sessions",
        help=(
            "Do not revoke anything: every refresh token the user holds "
            "stays exchangeable after the factor is removed."
        ),
    ),
    webauthn_credential_model: str | None = typer.Option(
        None,
        "--webauthn-credential-model",
        help=(
            "Dotted spec for the concrete WebAuthn credential model. Omitted, "
            f"{_DEFAULT_WEBAUTHN_CREDENTIAL_MODEL!r} is tried, so the user's "
            "passkeys are deleted along with the factor whenever the "
            "project has that table."
        ),
    ),
    keep_passkeys: bool = typer.Option(
        False,
        "--keep-passkeys",
        help=(
            "Do not delete the user's passkeys: each one keeps signing in "
            "after the factor is removed."
        ),
    ),
    audit_model: str | None = typer.Option(
        None,
        "--audit-model",
        help=(
            "Dotted spec for the audit-log model (with AuditRequestMixin). "
            "Given, the reset is recorded in the same transaction."
        ),
    ),
    event: str | None = typer.Option(
        None,
        "--event",
        help=(
            "Audit event name. Needs --audit-model; defaults to "
            f"{DEFAULT_USER_MFA_RESET_EVENT!r}."
        ),
    ),
) -> None:
    """Remove the second factor of an account that lost it, found by email.

    The operator's way back in for a user who lost both the authenticator
    and the recovery codes: ``set-password`` asks for the factor of an
    account with MFA active, and ``UserAuthService.mfa_disable`` asks for
    the password and a code, so neither helps. This command proves nothing
    — it runs ``UserAuthService.mfa_reset``, which clears the TOTP secret
    and ``totp_enabled_at`` and deletes every recovery code — so it asks
    for confirmation and records who did it.

    Notes:
        The user's refresh tokens are revoked **by default**, in the same
        transaction: whoever has the lost device may hold a live session
        too. ``--keep-sessions`` is the explicit opt-out. After the reset
        the account logs in with the password alone until it enrolls
        again.

        The user's passkeys are deleted **by default** too, in the same
        transaction: a passkey signs in without the second factor, and one
        registered by whoever held the lost device would survive the
        reset. ``--keep-passkeys`` is the explicit opt-out.

        With ``--audit-model`` the event (``--event``, default
        ``user.mfa_reset``) is written in the same transaction as the
        reset, so one never lands without the other. Without it the reset
        still runs and says on stderr that nothing was recorded.

        Every dotted spec is resolved before the confirmation, so a typo
        costs one error message rather than a confirmed command that was
        never going to run.

    Raises:
        typer.Exit: With code 1 when no user matches the email or the
            reset is not confirmed; code 2 when the account has no MFA
            active, the model has no MFA columns, no recovery-code model
            resolves, two flags contradict each other, or a dotted spec
            cannot be resolved.
    """
    if event is not None and audit_model is None:
        typer.echo("error: --event needs --audit-model.", err=True)
        raise typer.Exit(2)
    if keep_sessions and refresh_token_model:
        typer.echo(
            "error: --keep-sessions and --refresh-token-model contradict "
            "each other. Pass one or neither.",
            err=True,
        )
        raise typer.Exit(2)
    if keep_passkeys and webauthn_credential_model:
        typer.echo(
            "error: --keep-passkeys and --webauthn-credential-model contradict "
            "each other. Pass one or neither.",
            err=True,
        )
        raise typer.Exit(2)
    database_url = _resolve_database_url()
    user_model = _load_user_model(model)
    from tempest_fastapi_sdk.db.mixins import MFAMixin

    if not issubclass(user_model, MFAMixin):
        typer.echo(
            f"error: {user_model.__name__} has no MFA columns; there is no "
            "second factor to reset.",
            err=True,
        )
        raise typer.Exit(2)
    codes_model = (
        _load_recovery_code_model(recovery_code_model)
        if recovery_code_model
        else _find_default_recovery_code_model()
    )
    if codes_model is None:
        typer.echo(
            "error: mfa-reset needs a recovery-code model and there is none "
            f"at {_DEFAULT_RECOVERY_CODE_MODEL!r}. Pass --recovery-code-model.",
            err=True,
        )
        raise typer.Exit(2)
    token_model: type[BaseUserRefreshTokenModel] | None = None
    if not keep_sessions:
        token_model = _resolve_refresh_token_model(refresh_token_model or "")
    passkey_model: type[BaseWebAuthnCredentialModel] | None = None
    if not keep_passkeys:
        passkey_model = _resolve_webauthn_credential_model(
            webauthn_credential_model or ""
        )
    audit = _load_audit_model(audit_model) if audit_model else None
    if not yes:
        if not _user_loaders._stdin_is_interactive():
            typer.echo(
                "error: resetting MFA removes the account's second factor. "
                "Pass --yes to confirm.",
                err=True,
            )
            raise typer.Exit(1)
        if not typer.confirm(
            f"Remove the second factor of {email.lower()}? It will log in "
            "with the password alone until it enrolls again.",
        ):
            typer.echo("Aborted.", err=True)
            raise typer.Exit(1)
    outcome = asyncio.run(
        _reset_user_mfa(
            database_url,
            user_model,
            email=email,
            recovery_code_model=codes_model,
            refresh_token_model=token_model,
            audit_model=audit,
            event=event or DEFAULT_USER_MFA_RESET_EVENT,
            webauthn_credential_model=passkey_model,
        )
    )
    if outcome is None:
        typer.echo(f"error: no user found with email {email!r}.", err=True)
        raise typer.Exit(1)
    user_id, revoked, removed = outcome
    typer.echo(f"MFA reset for {email.lower()} (id={user_id})")
    if token_model is not None:
        typer.echo(f"Revoked {revoked} active refresh token(s).")
    elif keep_sessions:
        typer.echo(
            "note: --keep-sessions given, so every refresh token the user "
            "holds is still exchangeable.",
            err=True,
        )
    else:
        typer.echo(
            f"note: no refresh-token model at {_DEFAULT_REFRESH_TOKEN_MODEL!r}, "
            "so no session was revoked. Pass --refresh-token-model if yours "
            "lives elsewhere.",
            err=True,
        )
    if passkey_model is not None:
        typer.echo(f"Deleted {removed} passkey(s).")
    elif keep_passkeys:
        typer.echo(
            "note: --keep-passkeys given, so every passkey of the user still signs in.",
            err=True,
        )
    else:
        typer.echo(
            "note: no WebAuthn credential model at "
            f"{_DEFAULT_WEBAUTHN_CREDENTIAL_MODEL!r}, so no passkey was "
            "deleted. Pass --webauthn-credential-model if yours lives "
            "elsewhere.",
            err=True,
        )
    if audit is None:
        typer.echo(
            "note: no --audit-model given, so no audit event was recorded.",
            err=True,
        )


def _resolve_refresh_token_model(
    spec: str,
) -> type[BaseUserRefreshTokenModel] | None:
    """Resolve the refresh-token model from a spec or the convention.

    Args:
        spec (str): The ``--refresh-token-model`` value, empty when the
            operator did not type one.

    Returns:
        type[BaseUserRefreshTokenModel] | None: The model, or ``None``
        when the project has none at the conventional path.

    Raises:
        typer.Exit: Code 2 when a typed spec does not resolve — a spec
            the operator wrote is a promise, not a guess.
    """
    if spec:
        return _load_refresh_token_model(spec)
    return _find_default_refresh_token_model()


def user_show(
    email: str = typer.Option(
        ...,
        "--email",
        "-e",
        help="Email of the user to print.",
    ),
    model: str = typer.Option(
        "src.db.models:UserModel",
        "--model",
        help="Dotted spec for the concrete UserModel.",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Print the row as a JSON object instead of aligned pairs.",
    ),
) -> None:
    """Print every mapped column of one user, found by email.

    ``list`` answers "who exists"; this answers "what does this row
    actually hold", including the columns a concrete ``UserModel``
    added. ``hashed_password`` and every column the model declares in
    ``__secret_columns__`` (``BaseModel.get_secret_columns()``, e.g.
    ``MFAMixin.totp_secret``) are redacted — printing them puts a
    credential in the terminal scrollback and in CI logs, and no
    question this command answers needs it.

    Raises:
        typer.Exit: Code 1 when no user matches the email.
    """
    database_url = _resolve_database_url()
    user_model = _load_user_model(model)
    row = asyncio.run(_fetch_user(database_url, user_model, email=email))
    if row is None:
        typer.echo(f"error: no user found with email {email!r}.", err=True)
        raise typer.Exit(1)

    hidden: frozenset[str] = (
        frozenset({"hashed_password"}) | user_model.get_secret_columns()
    )
    printable = {
        name: "(redacted)" if name in hidden else value for name, value in row.items()
    }
    if as_json:
        typer.echo(json.dumps(printable, indent=2, default=str))
        return
    width = max(len(name) for name in printable)
    for name, value in printable.items():
        typer.echo(f"{name.ljust(width)}  {value}")


def _run_set_active(
    email: str,
    model: str,
    refresh_token_model_spec: str,
    *,
    is_active: bool,
) -> None:
    """Resolve resources, flip ``is_active`` and report the outcome.

    Args:
        email (str): Email of the user to update.
        model (str): Dotted spec for the concrete UserModel.
        refresh_token_model_spec (str): Dotted spec for the
            refresh-token model, empty to use the convention.
        is_active (bool): The new ``is_active`` value.

    Raises:
        typer.Exit: Code 1 when no user matches the email.
    """
    database_url = _resolve_database_url()
    user_model = _load_user_model(model)
    token_model = (
        None
        if is_active
        else _resolve_refresh_token_model(
            refresh_token_model_spec,
        )
    )
    outcome = asyncio.run(
        _set_user_active(
            database_url,
            user_model,
            email=email,
            is_active=is_active,
            refresh_token_model=token_model,
        )
    )
    if outcome is None:
        typer.echo(f"error: no user found with email {email!r}.", err=True)
        raise typer.Exit(1)
    user_id, revoked = outcome
    verb = "Activated" if is_active else "Deactivated"
    typer.echo(f"{verb} {email.lower()} (id={user_id})")
    if is_active:
        return
    if token_model is None:
        typer.echo(
            f"note: no refresh-token model at '{_DEFAULT_REFRESH_TOKEN_MODEL}', "
            "so no session was revoked. Pass --refresh-token-model if yours "
            "lives elsewhere.",
            err=True,
        )
        return
    typer.echo(f"Revoked {revoked} active refresh token(s).")


def user_activate(
    email: str = typer.Option(
        ...,
        "--email",
        "-e",
        help="Email of the user to re-enable.",
    ),
    model: str = typer.Option(
        "src.db.models:UserModel",
        "--model",
        help="Dotted spec for the concrete UserModel.",
    ),
) -> None:
    """Set ``is_active=True`` for an existing user."""
    _run_set_active(email, model, "", is_active=True)


def user_deactivate(
    email: str = typer.Option(
        ...,
        "--email",
        "-e",
        help="Email of the user to disable.",
    ),
    model: str = typer.Option(
        "src.db.models:UserModel",
        "--model",
        help="Dotted spec for the concrete UserModel.",
    ),
    refresh_token_model: str = typer.Option(
        "",
        "--refresh-token-model",
        help=(
            "Dotted spec for the refresh-token table. Defaults to "
            "'src.db.models:UserRefreshTokenModel' when it exists."
        ),
    ),
) -> None:
    """Set ``is_active=False`` and revoke the user's sessions.

    Deactivating without revoking leaves a stolen refresh token
    exchangeable against an account the operator just turned off, so the
    revocation runs in the same transaction rather than behind a flag.
    """
    _run_set_active(email, model, refresh_token_model, is_active=False)


def user_delete(
    email: str = typer.Option(
        ...,
        "--email",
        "-e",
        help="Email of the user to delete.",
    ),
    yes: bool = typer.Option(
        False,
        "--yes",
        "-y",
        help="Confirm the deletion. Required outside an interactive terminal.",
    ),
    model: str = typer.Option(
        "src.db.models:UserModel",
        "--model",
        help="Dotted spec for the concrete UserModel.",
    ),
    refresh_token_model: str = typer.Option(
        "",
        "--refresh-token-model",
        help=(
            "Dotted spec for the refresh-token table whose rows are removed "
            "with the user. Defaults to the scaffolded one when it exists."
        ),
    ),
) -> None:
    """Delete one user row, found by email.

    This is irreversible and takes the user's refresh tokens with it.
    ``tempest user deactivate`` is the reversible answer to "this person
    should not be able to log in", and is usually the one you want.

    Raises:
        typer.Exit: Code 1 when no user matches the email or the
            deletion is not confirmed; code 2 when a typed
            ``--refresh-token-model`` does not resolve.
    """
    if not yes:
        if not _user_loaders._stdin_is_interactive():
            typer.echo(
                "error: deleting a user is irreversible. Pass --yes to confirm.",
                err=True,
            )
            raise typer.Exit(1)
        if not typer.confirm(f"Delete {email.lower()} permanently?"):
            typer.echo("Aborted.", err=True)
            raise typer.Exit(1)

    database_url = _resolve_database_url()
    user_model = _load_user_model(model)
    token_model = _resolve_refresh_token_model(refresh_token_model)
    user_id = asyncio.run(
        _delete_user(
            database_url,
            user_model,
            email=email,
            refresh_token_model=token_model,
        )
    )
    if user_id is None:
        typer.echo(f"error: no user found with email {email!r}.", err=True)
        raise typer.Exit(1)
    typer.echo(f"Deleted {email.lower()} (id={user_id})")


def user_sessions(
    email: str = typer.Option(
        ...,
        "--email",
        "-e",
        help="Email of the user whose sessions to inspect.",
    ),
    revoke: bool = typer.Option(
        False,
        "--revoke",
        help="Revoke every active refresh token instead of listing them.",
    ),
    model: str = typer.Option(
        "src.db.models:UserModel",
        "--model",
        help="Dotted spec for the concrete UserModel.",
    ),
    refresh_token_model: str = typer.Option(
        "",
        "--refresh-token-model",
        help=(
            "Dotted spec for the refresh-token table. Defaults to "
            "'src.db.models:UserRefreshTokenModel'."
        ),
    ),
) -> None:
    """List (or revoke) the DB-backed sessions of one user.

    A user with no session prints an empty table and exits 0 — "this
    account is not logged in anywhere" is an answer, not a failure.

    Raises:
        typer.Exit: Code 1 when no user matches the email; code 2 when
            the project exposes no refresh-token table, since there is
            then nothing this command could be reporting on.
    """
    database_url = _resolve_database_url()
    user_model = _load_user_model(model)
    token_model = _resolve_refresh_token_model(refresh_token_model)
    if token_model is None:
        typer.echo(
            f"error: no refresh-token model at '{_DEFAULT_REFRESH_TOKEN_MODEL}'. "
            "Pass --refresh-token-model if yours lives elsewhere.",
            err=True,
        )
        raise typer.Exit(2)

    if revoke:
        revoked = asyncio.run(
            _revoke_sessions(database_url, user_model, token_model, email=email)
        )
        if revoked is None:
            typer.echo(f"error: no user found with email {email!r}.", err=True)
            raise typer.Exit(1)
        typer.echo(f"Revoked {revoked} active refresh token(s).")
        return

    rows = asyncio.run(
        _list_user_sessions(database_url, user_model, token_model, email=email)
    )
    if rows is None:
        typer.echo(f"error: no user found with email {email!r}.", err=True)
        raise typer.Exit(1)
    typer.echo("ID  FAMILY  CREATED  EXPIRES  STATE")
    for row in rows:
        state = "revoked" if row["revoked_at"] else "active"
        typer.echo(
            f"{row['id']}  {row['family_id']}  {row['created_at']}  "
            f"{row['expires_at']}  {state}"
        )


def _run_set_admin(email: str, model: str, *, is_admin: bool) -> None:
    """Resolve resources, flip ``is_admin`` and report the outcome.

    Args:
        email (str): Email of the user to update.
        model (str): Dotted spec for the concrete UserModel.
        is_admin (bool): The new ``is_admin`` value (True promotes,
            False revokes).

    Raises:
        typer.Exit: With code 1 when no user matches the email.
    """
    database_url = _resolve_database_url()
    user_model = _load_user_model(model)
    user_id = asyncio.run(
        _set_user_admin(
            database_url,
            user_model,
            email=email,
            is_admin=is_admin,
        )
    )
    if user_id is None:
        typer.echo(f"error: no user found with email {email!r}.", err=True)
        raise typer.Exit(1)
    verb = "Promoted" if is_admin else "Revoked admin from"
    typer.echo(f"{verb} {email.lower()} (id={user_id})")


def user_promote(
    email: str = typer.Option(
        ...,
        "--email",
        "-e",
        help="Email of the existing user to promote to administrator.",
    ),
    model: str = typer.Option(
        "src.db.models:UserModel",
        "--model",
        help="Dotted spec for the concrete UserModel.",
    ),
) -> None:
    """Set ``is_admin=True`` for an existing user (grant ``/admin`` access)."""
    _run_set_admin(email, model, is_admin=True)


def user_revoke(
    email: str = typer.Option(
        ...,
        "--email",
        "-e",
        help="Email of the existing user to demote to a regular account.",
    ),
    model: str = typer.Option(
        "src.db.models:UserModel",
        "--model",
        help="Dotted spec for the concrete UserModel.",
    ),
) -> None:
    """Set ``is_admin=False`` for an existing user (revoke ``/admin`` access)."""
    _run_set_admin(email, model, is_admin=False)

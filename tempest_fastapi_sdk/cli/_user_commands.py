"""The ``create``, ``list`` and ``set-password`` commands of ``tempest user``."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import typer

from tempest_fastapi_sdk.cli import _user_loaders
from tempest_fastapi_sdk.cli._user_loaders import (
    _DEFAULT_RECOVERY_CODE_MODEL,
    _DEFAULT_REFRESH_TOKEN_MODEL,
    _DEFAULT_WEBAUTHN_CREDENTIAL_MODEL,
    DEFAULT_USER_CREATED_EVENT,
    DEFAULT_USER_PASSWORD_SET_EVENT,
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
    _fill_required_columns,
    _list_users,
    _parse_set_options,
)
from tempest_fastapi_sdk.cli._user_writes import (
    _create_user,
    _read_password,
    _set_user_password,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.db import (
        BaseUserRecoveryCodeModel,
        BaseUserRefreshTokenModel,
        BaseWebAuthnCredentialModel,
    )


def user_create(
    email: str = typer.Option(
        ...,
        "--email",
        "-e",
        help="Email — normalized to lowercase, must be unique.",
    ),
    password: str | None = typer.Option(
        None,
        "--password",
        "-p",
        help=(
            "Password. Omit to read it interactively (avoids leaving the "
            "secret in shell history)."
        ),
    ),
    is_admin: bool | None = typer.Option(
        None,
        "--admin/--no-admin",
        help=(
            "Set ``is_admin=True`` so the user can log in to ``/admin``. "
            "Omit both flags in an interactive terminal to be prompted; "
            "non-interactive runs default to a regular (non-admin) user."
        ),
    ),
    model: str = typer.Option(
        "src.db.models:UserModel",
        "--model",
        help=(
            "Dotted spec for the concrete UserModel. Override only when "
            "your model lives outside the scaffolded layout."
        ),
    ),
    set_values: list[str] = typer.Option(
        [],
        "--set",
        metavar="COLUMN=VALUE",
        help=(
            "Value for a column your UserModel adds, repeatable "
            "(--set display_name=Ana --set locale=pt-BR). Validated "
            "against the model's mapped columns and converted to the "
            "column type. Use --email / --password / --admin for the "
            "columns those flags own."
        ),
    ),
    require_mfa: bool = typer.Option(
        False,
        "--require-mfa",
        help=(
            "Enroll a TOTP second factor before committing: prints the "
            "otpauth URI and secret, asks for a code from the authenticator "
            "app (3 tries) and writes nothing without a valid one."
        ),
    ),
    recovery_code_model: str | None = typer.Option(
        None,
        "--recovery-code-model",
        help=(
            "Dotted spec for the concrete recovery-code model (needed by "
            f"--require-mfa). Omitted, {_DEFAULT_RECOVERY_CODE_MODEL!r} is "
            "used."
        ),
    ),
    audit_model: str | None = typer.Option(
        None,
        "--audit-model",
        help=(
            "Dotted spec for the audit-log model (BaseAuditLogModel + "
            "AuditRequestMixin). Given, an audit event is recorded in the "
            "same transaction as the user."
        ),
    ),
    event: str | None = typer.Option(
        None,
        "--event",
        help=(
            "Name of the audit event (needs --audit-model). Default: "
            f"{DEFAULT_USER_CREATED_EVENT!r}."
        ),
    ),
) -> None:
    """Create one user row + print its id.

    Notes:
        The email is lowercased once, up front, so the confirmation line
        prints the address as it was stored, the one ``user list`` and
        every other ``user`` command show.

        With neither ``--admin`` nor ``--no-admin`` given, the choice is
        prompted when attached to a terminal and defaults to non-admin
        otherwise, so a scripted or CI run never blocks waiting on input.

        A database that rejects the insert (a duplicate email, most
        often) exits with code 1 and the database's own message, instead
        of a traceback.

        The password is checked against the project's own policy — the
        three ``AUTH_PASSWORD_*`` fields of ``src.core.settings``, or the
        ``PasswordPolicy`` defaults when the project does not compose
        ``AuthSettings`` — so a seeded account is never one its owner
        cannot log in to change.

        A ``UserModel`` that adds a ``NOT NULL`` column with no default
        cannot be seeded from ``--email``/``--password``/``--admin``
        alone. Pass each one as ``--set <column>=<value>``; on a terminal
        the ones still missing are prompted for, and a non-interactive
        run exits with code 2 naming them instead of letting the database
        reject the insert.

        ``--require-mfa`` bootstraps an account that never exists without
        its second factor: the ``UserModel`` must compose ``MFAMixin``, the
        enrollment runs through ``UserAuthService.mfa_enroll`` /
        ``mfa_confirm`` inside the insert's transaction, and the recovery
        codes are printed once, after the commit. Without a valid code in
        three tries the run exits with code 1 and no row is written.

        ``--audit-model`` records an audit event (``--event``, default
        ``user.created``) with ``BaseRepository.record_event`` in the same
        transaction. Omitted, no event is written, and ``--require-mfa``
        says so on stderr rather than failing — a project without an audit
        table can still bootstrap its first MFA account.
    """
    if event is not None and audit_model is None:
        typer.echo("error: --event needs --audit-model.", err=True)
        raise typer.Exit(2)
    if recovery_code_model is not None and not require_mfa:
        typer.echo("error: --recovery-code-model needs --require-mfa.", err=True)
        raise typer.Exit(2)
    password = _read_password(password)
    email = email.lower()

    if is_admin is None:
        if _user_loaders._stdin_is_interactive():
            is_admin = typer.confirm(
                "Should this user be an administrator?",
                default=False,
            )
        else:
            is_admin = False

    database_url = _resolve_database_url()
    user_model = _load_user_model(model)
    codes_model: type[BaseUserRecoveryCodeModel] | None = None
    if require_mfa:
        from tempest_fastapi_sdk.db.mixins import MFAMixin

        if not issubclass(user_model, MFAMixin):
            typer.echo(
                f"error: {user_model.__name__} has no MFA columns; compose "
                "MFAMixin into it to use --require-mfa.",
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
                "error: --require-mfa needs a recovery-code model and there is "
                f"none at {_DEFAULT_RECOVERY_CODE_MODEL!r}. Pass "
                "--recovery-code-model.",
                err=True,
            )
            raise typer.Exit(2)
    audit = _load_audit_model(audit_model) if audit_model else None
    extra = _fill_required_columns(
        user_model,
        _parse_set_options(user_model, set_values),
    )
    from tempest_fastapi_sdk.exceptions import ConflictException

    try:
        user_id, codes = asyncio.run(
            _create_user(
                database_url,
                user_model,
                email=email,
                password=password,
                is_admin=is_admin,
                extra=extra,
                recovery_code_model=codes_model,
                audit_model=audit,
                event=event or DEFAULT_USER_CREATED_EVENT,
            )
        )
    except ConflictException as exc:
        typer.echo(f"error: {exc.message}", err=True)
        raise typer.Exit(1) from exc
    role = "admin" if is_admin else "user"
    typer.echo(f"Created {role}: {email} (id={user_id})")
    if codes:
        typer.echo("MFA active. Recovery codes (shown once, store them now):")
        for code in codes:
            typer.echo(f"  {code}")
    if require_mfa and audit is None:
        typer.echo(
            "note: no --audit-model given, so no audit event was recorded.",
            err=True,
        )


def user_list(
    admin_only: bool = typer.Option(
        False,
        "--admin",
        help="List only users with ``is_admin=True``.",
    ),
    model: str = typer.Option(
        "src.db.models:UserModel",
        "--model",
        help="Dotted spec for the concrete UserModel.",
    ),
) -> None:
    """Print one row per user — ``id  email  admin  active``."""
    database_url = _resolve_database_url()
    user_model = _load_user_model(model)
    rows = asyncio.run(
        _list_users(database_url, user_model, admin_only=admin_only),
    )
    if not rows:
        typer.echo("(no users)")
        return
    for uid, email, admin, active in rows:
        flags = "+admin" if admin else "      "
        status = "active" if active else "inactive"
        typer.echo(f"{uid}  {email}  {flags}  {status}")


def user_set_password(
    email: str = typer.Option(
        ...,
        "--email",
        "-e",
        help="Email of the existing user whose password is being replaced.",
    ),
    password: str | None = typer.Option(
        None,
        "--password",
        "-p",
        help=(
            "New password. Omit to read it interactively (avoids leaving "
            "the secret in shell history)."
        ),
    ),
    model: str = typer.Option(
        "src.db.models:UserModel",
        "--model",
        help="Dotted spec for the concrete UserModel.",
    ),
    refresh_token_model: str | None = typer.Option(
        None,
        "--refresh-token-model",
        help=(
            "Dotted spec for the concrete refresh-token model. Omitted, "
            f"{_DEFAULT_REFRESH_TOKEN_MODEL!r} is tried, so the user's "
            "sessions are revoked along with the password whenever the "
            "project has that table."
        ),
    ),
    keep_sessions: bool = typer.Option(
        False,
        "--keep-sessions",
        help=(
            "Do not revoke anything: every refresh token the user holds "
            "stays exchangeable after the password changes."
        ),
    ),
    recovery_code_model: str | None = typer.Option(
        None,
        "--recovery-code-model",
        help=(
            "Dotted spec for the concrete recovery-code model, so an account "
            "with MFA active can prove the factor with a recovery code. "
            f"Omitted, {_DEFAULT_RECOVERY_CODE_MODEL!r} is tried; without it "
            "only TOTP codes are accepted."
        ),
    ),
    webauthn_credential_model: str | None = typer.Option(
        None,
        "--webauthn-credential-model",
        help=(
            "Dotted spec for the concrete WebAuthn credential model. Omitted, "
            f"{_DEFAULT_WEBAUTHN_CREDENTIAL_MODEL!r} is tried, so the user's "
            "passkeys are deleted along with the password whenever the "
            "project has that table."
        ),
    ),
    keep_passkeys: bool = typer.Option(
        False,
        "--keep-passkeys",
        help=(
            "Do not delete the user's passkeys: each one keeps signing in "
            "after the password changes."
        ),
    ),
    audit_model: str | None = typer.Option(
        None,
        "--audit-model",
        help=(
            "Dotted spec for the audit-log model (with AuditRequestMixin). "
            "Given, the rotation is recorded in the same transaction, with "
            "how many sessions and passkeys it revoked."
        ),
    ),
    event: str | None = typer.Option(
        None,
        "--event",
        help=(
            "Audit event name. Needs --audit-model; defaults to "
            f"{DEFAULT_USER_PASSWORD_SET_EVENT!r}."
        ),
    ),
) -> None:
    """Replace an existing user's password, found by email.

    The operator-side half of the reset flow: the account nobody can
    mail a link to, the first admin locked out of a fresh environment,
    the credential rotated after a report. The new plaintext is hashed
    with the model's own ``set_password``, so it is the same hash the
    login endpoint verifies.

    Notes:
        The password is checked against the project's own policy before
        anything is written, exactly like ``create``. Every dotted spec
        is resolved before the prompt, so a typo in ``--model`` costs one
        error message rather than a password typed twice into a command
        that was never going to run.

        Changing the hash does not, by itself, end a session — an access
        token already issued stays valid until it expires, and a
        DB-backed refresh token can still be exchanged for a fresh one.
        So the user's refresh tokens are revoked **by default**, in the
        same transaction that writes the hash: the command resolves
        ``--refresh-token-model``, falling back to
        ``src.db.models:UserRefreshTokenModel``. Every path says which
        of the two happened, so a run that left sessions alive is never
        silent about it.

        The rotation is account recovery, so the user's passkeys are
        deleted **by default** too, in the same transaction, exactly as in
        ``mfa-reset``: a passkey signs in without the password, and one
        registered by whoever held the account would survive the new hash.
        The command resolves ``--webauthn-credential-model``, falling back
        to ``src.db.models:UserWebAuthnCredentialModel``;
        ``--keep-passkeys`` is the explicit opt-out.

        An account with MFA active (and ``AUTH_MFA_ENABLED`` on, as at
        login) must prove the factor: the command asks for a code from the
        authenticator app — or a recovery code — up to three times and
        changes the password through
        ``UserAuthService.change_password_with_mfa``. Without a valid code
        it exits with code 1 and nothing is written.

    Raises:
        typer.Exit: With code 1 when no user matches the email or no valid
            MFA code was typed, or code 2 when the password is rejected,
            two flags contradict each other, or a dotted spec cannot be
            resolved.
    """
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
    if event and not audit_model:
        typer.echo("error: --event needs --audit-model.", err=True)
        raise typer.Exit(2)
    database_url = _resolve_database_url()
    user_model = _load_user_model(model)
    audit = _load_audit_model(audit_model) if audit_model else None
    token_model: type[BaseUserRefreshTokenModel] | None = None
    if not keep_sessions:
        token_model = (
            _load_refresh_token_model(refresh_token_model)
            if refresh_token_model
            else _find_default_refresh_token_model()
        )
    codes_model = (
        _load_recovery_code_model(recovery_code_model)
        if recovery_code_model
        else _find_default_recovery_code_model()
    )
    passkey_model: type[BaseWebAuthnCredentialModel] | None = None
    if not keep_passkeys:
        passkey_model = _resolve_webauthn_credential_model(
            webauthn_credential_model or ""
        )
    password = _read_password(password)
    outcome = asyncio.run(
        _set_user_password(
            database_url,
            user_model,
            email=email,
            password=password,
            refresh_token_model=token_model,
            recovery_code_model=codes_model,
            webauthn_credential_model=passkey_model,
            audit_model=audit,
            event=event or DEFAULT_USER_PASSWORD_SET_EVENT,
        )
    )
    if outcome is None:
        typer.echo(f"error: no user found with email {email!r}.", err=True)
        raise typer.Exit(1)
    user_id, revoked, removed = outcome
    typer.echo(f"Password updated for {email.lower()} (id={user_id})")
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

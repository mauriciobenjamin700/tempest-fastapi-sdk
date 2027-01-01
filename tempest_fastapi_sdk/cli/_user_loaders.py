"""Settings, model and service loaders behind ``tempest user``."""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

from tempest_fastapi_sdk.utils._settings_discovery import (
    discover_settings,
    project_database_url,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from tempest_fastapi_sdk.auth import UserAuthService
    from tempest_fastapi_sdk.db import (
        BaseAuditLogModel,
        BaseUserModel,
        BaseUserRecoveryCodeModel,
        BaseUserRefreshTokenModel,
        BaseUserTokenModel,
        BaseWebAuthnCredentialModel,
    )
    from tempest_fastapi_sdk.utils import EmailUtils


_OWN_FLAG_COLUMNS: dict[str, str] = {
    "email": "--email",
    "hashed_password": "--password",
    "is_admin": "--admin/--no-admin",
}
"""Columns ``create`` writes from its own options, so ``--set`` refuses them.

Accepting both spellings would let ``--set email=...`` silently lose to
``--email`` (or the other way round) depending on the order the values
are merged, and ``--set hashed_password=...`` would put a credential in
the shell history in a shape the CLI never verified.
"""


_TRUE_WORDS: frozenset[str] = frozenset({"1", "true", "t", "yes", "y", "on"})


_FALSE_WORDS: frozenset[str] = frozenset({"0", "false", "f", "no", "n", "off"})


def _stdin_is_interactive() -> bool:
    """Return whether stdin is attached to an interactive terminal.

    Isolated as a one-liner so the interactive admin prompt can be
    exercised in tests without faking the global ``sys.stdin``. Every
    caller looks it up as ``_user_loaders._stdin_is_interactive``, so one
    patch on this module reaches all of them.

    Returns:
        bool: True when stdin is a TTY, False under pipes / CI / tests.
    """
    return sys.stdin.isatty()


def _load_project_settings() -> Any | None:
    """Import the project's settings object, or ``None`` when absent.

    Accepts every shape the CLI elsewhere accepts: a
    ``pydantic_settings.BaseSettings`` instance on the module, a zero-arg
    factory that builds one (``get_settings()``), or a plain object bound
    to ``settings``/``config`` (a project may expose its config without
    instantiating ``BaseSettings``). The first two are found under either
    code root (``src`` or ``app``); the plain object only under a root
    that carries a settings file.

    Every failure reads as "nothing to load" rather than as a broken
    project: the callers either have a fallback (the password policy) or
    resolve the URL from ``.env`` server-side.

    Returns:
        Any | None: The project's settings object, or ``None`` when there
        is nothing to load.
    """
    discovery = discover_settings(Path.cwd())
    if discovery.candidates:
        return discovery.candidates[0]
    for module in discovery.modules:
        for name in ("settings", "config"):
            value = getattr(module, name, None)
            if value is not None:
                return value
    return None


def _resolve_database_url() -> str:
    """Pull the active DB URL from env / settings / ``.env`` / fail loudly.

    Returns:
        str: The resolved URL.

    Raises:
        typer.Exit: When no URL can be found.
    """
    env = os.environ.get("DATABASE_URL")
    if env:
        return env
    notes: list[str] = []
    resolved: str | None = project_database_url(Path.cwd(), notes=notes)
    if resolved:
        return resolved
    for note in notes:
        typer.echo(note, err=True)
    typer.echo(
        "error: DATABASE_URL not set and no usable settings or .env here. "
        "Run inside the project root or export DATABASE_URL.",
        err=True,
    )
    raise typer.Exit(2)


def _import_symbol(dotted: str, option: str) -> Any:
    """Import ``"module.path:ClassName"`` from the project root.

    The parse / import / ``getattr`` half of every ``--*-model`` option,
    shared so each loader below only owns the type check that is
    actually its own. ``sys.path`` gains the working directory first, so
    a spec like ``src.db.models:UserModel`` resolves against the project
    the operator is standing in rather than the installed SDK.

    Args:
        dotted (str): The ``"module.path:ClassName"`` spec.
        option (str): The CLI flag the spec came from, named back to the
            operator in every error message.

    Returns:
        Any: Whatever the module binds under that name — the caller
        checks the type.

    Raises:
        typer.Exit: With code 2 when the spec is malformed, the module
            cannot be imported, or the attribute is missing.
    """
    module_path, _, class_name = dotted.partition(":")
    if not module_path or not class_name:
        typer.echo(
            f"error: {option} must be 'module.path:ClassName', got {dotted!r}",
            err=True,
        )
        raise typer.Exit(2)
    sys.path.insert(0, str(Path.cwd()))
    try:
        module = importlib.import_module(module_path)
    except ImportError as exc:
        typer.echo(f"error: cannot import {module_path!r}: {exc}", err=True)
        raise typer.Exit(2) from exc
    try:
        return getattr(module, class_name)
    except AttributeError as exc:
        typer.echo(
            f"error: {module_path!r} has no attribute {class_name!r}",
            err=True,
        )
        raise typer.Exit(2) from exc


def _load_user_model(dotted: str) -> type[BaseUserModel]:
    """Import the project's concrete ``UserModel`` via dotted spec.

    Args:
        dotted (str): ``"module.path:ClassName"`` (the default
            ``"src.db.models:UserModel"`` is what the scaffold ships).

    Returns:
        type[BaseUserModel]: The concrete user model class.

    Raises:
        typer.Exit: When the import fails or the class is not a
            :class:`BaseUserModel` subclass.
    """
    from tempest_fastapi_sdk.db import BaseUserModel as _BaseUserModel

    model = _import_symbol(dotted, "--model")
    if not isinstance(model, type) or not issubclass(model, _BaseUserModel):
        typer.echo(
            f"error: {dotted} is not a BaseUserModel subclass.",
            err=True,
        )
        raise typer.Exit(2)
    return model


_DEFAULT_REFRESH_TOKEN_MODEL: str = "src.db.models:UserRefreshTokenModel"
"""Dotted spec ``set-password`` tries when ``--refresh-token-model`` is omitted.

The name ``tempest new`` scaffolds. Revoking the user's sessions is the
behaviour a password reset is supposed to have, so it has to be what
happens when the operator types nothing — a flag that must be
remembered to be secure is one that will be forgotten. Projects that
never wired the opt-in refresh table simply have nothing at this path,
which is why the lookup is allowed to come back empty instead of
failing.
"""


def _load_refresh_token_model(dotted: str) -> type[BaseUserRefreshTokenModel]:
    """Import the project's concrete refresh-token model via dotted spec.

    Args:
        dotted (str): ``"module.path:ClassName"`` for the concrete
            :class:`BaseUserRefreshTokenModel` subclass — the table the
            project passes as ``refresh_token_model=`` to
            :class:`~tempest_fastapi_sdk.auth.UserAuthService`.

    Returns:
        type[BaseUserRefreshTokenModel]: The concrete model class.

    Raises:
        typer.Exit: When the import fails or the class is not a
            :class:`BaseUserRefreshTokenModel` subclass.
    """
    from tempest_fastapi_sdk.db import (
        BaseUserRefreshTokenModel as _BaseUserRefreshTokenModel,
    )

    model = _import_symbol(dotted, "--refresh-token-model")
    if not isinstance(model, type) or not issubclass(
        model,
        _BaseUserRefreshTokenModel,
    ):
        typer.echo(
            f"error: {dotted} is not a BaseUserRefreshTokenModel subclass.",
            err=True,
        )
        raise typer.Exit(2)
    return model


def _find_default_refresh_token_model() -> type[BaseUserRefreshTokenModel] | None:
    """Import :data:`_DEFAULT_REFRESH_TOKEN_MODEL`, or return ``None``.

    The tolerant sibling of :func:`_load_refresh_token_model`: a spec the
    operator typed is a promise the CLI must keep or refuse, but the
    conventional path is a guess, and a project that never opted into
    DB-backed refresh tokens has no such module. Every failure — absent
    module, absent attribute, wrong base — reads the same here, and the
    caller says out loud that no session was revoked.

    Returns:
        type[BaseUserRefreshTokenModel] | None: The scaffolded
        refresh-token model, or ``None`` when the project has none.
    """
    from tempest_fastapi_sdk.db import (
        BaseUserRefreshTokenModel as _BaseUserRefreshTokenModel,
    )

    module_path, _, class_name = _DEFAULT_REFRESH_TOKEN_MODEL.partition(":")
    sys.path.insert(0, str(Path.cwd()))
    try:
        module = importlib.import_module(module_path)
    except ImportError:
        return None
    model = getattr(module, class_name, None)
    if not isinstance(model, type) or not issubclass(
        model,
        _BaseUserRefreshTokenModel,
    ):
        return None
    return model


_DEFAULT_RECOVERY_CODE_MODEL: str = "src.db.models:UserRecoveryCodeModel"
"""Dotted spec tried when ``--recovery-code-model`` is omitted.

The name the MFA recipe gives the table ``make_user_recovery_code_model``
builds. ``create --require-mfa`` needs it (enrolling issues the codes) and
fails naming the flag when it is absent; ``set-password`` only uses it to
accept a recovery code in place of a TOTP code, so there the lookup may come
back empty.
"""


_DEFAULT_WEBAUTHN_CREDENTIAL_MODEL: str = "src.db.models:UserWebAuthnCredentialModel"
"""Dotted spec ``mfa-reset`` and ``set-password`` try with no passkey flag.

Used when the operator types no ``--webauthn-credential-model``.

The name the WebAuthn recipe gives the table
``make_web_authn_credential_model`` builds. Removing the user's passkeys is
part of both recoveries — a passkey signs in without the password and
without the second factor — so it has to happen when the operator types
nothing. A project without passkeys has
nothing at this path, which is why the lookup may come back empty.
"""


MFA_CODE_ATTEMPTS: int = 3
"""How many codes ``create --require-mfa`` and ``set-password`` read before giving up.

Three covers a code typed across a step boundary and a mistyped digit; past
that the run exits with code 1 and nothing is written, so a fourth try is a
fresh command, not a loop an unattended terminal can spin in.
"""


DEFAULT_USER_CREATED_EVENT: str = "user.created"
"""Event name ``create`` records when ``--audit-model`` is given without ``--event``."""


DEFAULT_USER_MFA_RESET_EVENT: str = "user.mfa_reset"
"""Event ``mfa-reset`` records when ``--audit-model`` is given without ``--event``."""


DEFAULT_USER_PASSWORD_SET_EVENT: str = "user.password_set"
"""Event ``set-password`` records under ``--audit-model`` without ``--event``."""


def _load_recovery_code_model(dotted: str) -> type[BaseUserRecoveryCodeModel]:
    """Import the project's concrete recovery-code model via dotted spec.

    Args:
        dotted (str): ``"module.path:ClassName"`` for the concrete
            :class:`BaseUserRecoveryCodeModel` subclass.

    Returns:
        type[BaseUserRecoveryCodeModel]: The concrete model class.

    Raises:
        typer.Exit: When the import fails or the class is not a
            :class:`BaseUserRecoveryCodeModel` subclass.
    """
    from tempest_fastapi_sdk.db import (
        BaseUserRecoveryCodeModel as _BaseUserRecoveryCodeModel,
    )

    model = _import_symbol(dotted, "--recovery-code-model")
    if not isinstance(model, type) or not issubclass(
        model,
        _BaseUserRecoveryCodeModel,
    ):
        typer.echo(
            f"error: {dotted} is not a BaseUserRecoveryCodeModel subclass.",
            err=True,
        )
        raise typer.Exit(2)
    return model


def _find_default_recovery_code_model() -> type[BaseUserRecoveryCodeModel] | None:
    """Import :data:`_DEFAULT_RECOVERY_CODE_MODEL`, or return ``None``.

    The tolerant counterpart of :func:`_load_recovery_code_model`, for the
    caller that can work without the table: every failure — absent module,
    absent attribute, wrong base — reads as "no recovery codes here".

    Returns:
        type[BaseUserRecoveryCodeModel] | None: The conventional model, or
        ``None`` when the project has none at that path.
    """
    from tempest_fastapi_sdk.db import (
        BaseUserRecoveryCodeModel as _BaseUserRecoveryCodeModel,
    )

    module_path, _, class_name = _DEFAULT_RECOVERY_CODE_MODEL.partition(":")
    sys.path.insert(0, str(Path.cwd()))
    try:
        module = importlib.import_module(module_path)
    except ImportError:
        return None
    model = getattr(module, class_name, None)
    if not isinstance(model, type) or not issubclass(
        model,
        _BaseUserRecoveryCodeModel,
    ):
        return None
    return model


def _resolve_webauthn_credential_model(
    spec: str,
) -> type[BaseWebAuthnCredentialModel] | None:
    """Resolve the passkey table from a spec or the convention.

    A spec the operator typed is a promise: it must import and be a
    :class:`~tempest_fastapi_sdk.db.BaseWebAuthnCredentialModel` subclass, or
    the command stops. The conventional path
    (:data:`_DEFAULT_WEBAUTHN_CREDENTIAL_MODEL`) is a guess, so every failure
    there — absent module, absent attribute, wrong base — reads as "this
    project has no passkeys".

    Args:
        spec (str): The ``--webauthn-credential-model`` value, empty when the
            operator did not type one.

    Returns:
        type[BaseWebAuthnCredentialModel] | None: The model, or ``None``
        when the project has none at the conventional path.

    Raises:
        typer.Exit: Code 2 when a typed spec does not resolve to a
            credential model.
    """
    from tempest_fastapi_sdk.db import (
        BaseWebAuthnCredentialModel as _BaseWebAuthnCredentialModel,
    )

    if spec:
        model = _import_symbol(spec, "--webauthn-credential-model")
        if not isinstance(model, type) or not issubclass(
            model,
            _BaseWebAuthnCredentialModel,
        ):
            typer.echo(
                f"error: {spec} is not a BaseWebAuthnCredentialModel subclass.",
                err=True,
            )
            raise typer.Exit(2)
        return model
    module_path, _, class_name = _DEFAULT_WEBAUTHN_CREDENTIAL_MODEL.partition(":")
    sys.path.insert(0, str(Path.cwd()))
    try:
        module = importlib.import_module(module_path)
    except ImportError:
        return None
    found = getattr(module, class_name, None)
    if not isinstance(found, type) or not issubclass(
        found,
        _BaseWebAuthnCredentialModel,
    ):
        return None
    return found


def _load_audit_model(dotted: str) -> type[BaseAuditLogModel]:
    """Import the project's audit-log model via dotted spec.

    ``record_event`` stores the event name in the ``event`` column that
    :class:`~tempest_fastapi_sdk.db.AuditRequestMixin` adds, so a model
    without the mixin is refused here, before anything is written, rather
    than by a ``ValueError`` after the user row is already flushed.

    Args:
        dotted (str): ``"module.path:ClassName"`` for the concrete
            :class:`BaseAuditLogModel` subclass.

    Returns:
        type[BaseAuditLogModel]: The concrete audit model.

    Raises:
        typer.Exit: When the import fails, the class is not a
            :class:`BaseAuditLogModel` subclass, or it lacks
            :class:`~tempest_fastapi_sdk.db.AuditRequestMixin`.
    """
    from tempest_fastapi_sdk.db import AuditRequestMixin as _AuditRequestMixin
    from tempest_fastapi_sdk.db import BaseAuditLogModel as _BaseAuditLogModel

    model = _import_symbol(dotted, "--audit-model")
    if not isinstance(model, type) or not issubclass(model, _BaseAuditLogModel):
        typer.echo(
            f"error: {dotted} is not a BaseAuditLogModel subclass.",
            err=True,
        )
        raise typer.Exit(2)
    if not issubclass(model, _AuditRequestMixin):
        typer.echo(
            f"error: {dotted} has no 'event' column; compose "
            "AuditRequestMixin into it to record events.",
            err=True,
        )
        raise typer.Exit(2)
    return model


def _build_auth_service(
    user_model: type[BaseUserModel],
    refresh_token_model: type[BaseUserRefreshTokenModel] | None,
    webauthn_credential_model: type[BaseWebAuthnCredentialModel] | None = None,
    *,
    token_model: type[BaseUserTokenModel] | None = None,
    email: EmailUtils | None = None,
) -> UserAuthService:
    """Build the ``UserAuthService`` the MFA paths of the CLI run through.

    Enrolling, confirming and the MFA password change are the service's own
    methods, so the CLI calls them instead of re-deriving the TOTP rules.
    The settings are the project's when its settings object composes
    :class:`~tempest_fastapi_sdk.settings.AuthSettings` (and
    :class:`~tempest_fastapi_sdk.settings.JWTSettings`); otherwise each mixin is read
    from the environment on its own, which is where ``AUTH_MFA_ENABLED`` and
    ``AUTH_MFA_ISSUER`` live in a project that never composed them.

    ``token_model`` defaults to the abstract :class:`BaseUserTokenModel`: the service
    requires one, and none of the methods the MFA paths call (``mfa_enroll``,
    ``mfa_confirm``, ``is_mfa_enrolled``, ``change_password_with_mfa``,
    ``mfa_reset``) reads the single-use-link table. So the pending
    password-reset and email-change links that the HTTP recovery flows
    spend (``AUTH_CREDENTIAL_CHANGE_SPENDS_LINKS``) are left as they are by
    the CLI's password change and MFA reset.

    Args:
        user_model (type[BaseUserModel]): The concrete user model.
        refresh_token_model (type[BaseUserRefreshTokenModel] | None): The
            project's refresh-token table, or ``None``.
        webauthn_credential_model (type[BaseWebAuthnCredentialModel] | None):
            The project's passkey table, or ``None``.
        token_model (type[BaseUserTokenModel] | None): The project's
            single-use-link table, for a command that issues one.
        email (EmailUtils | None): The mailer, for a command that sends.

    Returns:
        UserAuthService: The service wired for the CLI.
    """
    from tempest_fastapi_sdk.auth import UserAuthService
    from tempest_fastapi_sdk.db import BaseUserTokenModel
    from tempest_fastapi_sdk.settings import AuthSettings, JWTSettings

    try:
        settings = _load_project_settings()
    except Exception:
        settings = None
    auth_settings = settings if isinstance(settings, AuthSettings) else AuthSettings()
    jwt_settings = settings if isinstance(settings, JWTSettings) else JWTSettings()
    return UserAuthService(
        user_model=user_model,
        token_model=token_model or BaseUserTokenModel,
        auth_settings=auth_settings,
        jwt_settings=jwt_settings,
        refresh_token_model=refresh_token_model,
        webauthn_credential_model=webauthn_credential_model,
        email=email,
    )


def _load_auth_service(dotted: str) -> UserAuthService:
    """Import the project's own ``UserAuthService``.

    Args:
        dotted (str): ``"module.path:name"`` of an instance, or of a function
            that builds one without arguments.

    Returns:
        UserAuthService: The service the application uses.

    Raises:
        typer.Exit: When the import fails or the name is neither.
    """
    from tempest_fastapi_sdk.auth import UserAuthService as _UserAuthService

    found = _import_symbol(dotted, "--service")
    service = (
        found()
        if callable(found) and not isinstance(found, (type, _UserAuthService))
        else found
    )
    if not isinstance(service, _UserAuthService):
        typer.echo(f"error: {dotted} is not a UserAuthService.", err=True)
        raise typer.Exit(2)
    return service


def _load_user_token_model(dotted: str) -> type[BaseUserTokenModel]:
    """Import the project's single-use token model via dotted spec.

    Args:
        dotted (str): ``"module.path:ClassName"`` of the table passed as
            ``token_model=`` to :class:`~tempest_fastapi_sdk.auth.UserAuthService`.

    Returns:
        type[BaseUserTokenModel]: The concrete model class.

    Raises:
        typer.Exit: When the import fails or the class is not a
            :class:`BaseUserTokenModel` subclass.
    """
    from tempest_fastapi_sdk.db import BaseUserTokenModel as _BaseUserTokenModel

    model = _import_symbol(dotted, "--token-model")
    if not isinstance(model, type) or not issubclass(model, _BaseUserTokenModel):
        typer.echo(f"error: {dotted} is not a BaseUserTokenModel subclass.", err=True)
        raise typer.Exit(2)
    return model


def _build_mailer(template_dir: Path | None) -> EmailUtils:
    """Build the mailer from the project's SMTP settings.

    Args:
        template_dir (Path | None): The project's e-mail templates.

    Returns:
        EmailUtils: The mailer.

    Raises:
        typer.Exit: Code 2 when the project composes no ``EmailSettings`` or
            the ``[email]`` extra is missing.
    """
    settings = _load_project_settings()
    if settings is None or not hasattr(settings, "email_kwargs"):
        typer.echo(
            "error: this project has no SMTP settings. Compose EmailSettings "
            "into your Settings class.",
            err=True,
        )
        raise typer.Exit(2)
    try:
        from tempest_fastapi_sdk.utils import EmailUtils

        return EmailUtils(**settings.email_kwargs(), template_dir=template_dir)
    except ImportError as exc:
        typer.echo(
            "error: sending email needs the [email] extra. Install it: "
            'uv add "tempest-fastapi-sdk[email]".',
            err=True,
        )
        raise typer.Exit(2) from exc


async def _read_mfa_code(attempt: Callable[[str], Awaitable[bool]]) -> bool:
    """Prompt for codes until ``attempt`` accepts one or the budget runs out.

    Args:
        attempt (Callable[[str], Awaitable[bool]]): Takes the typed code and
            answers whether it was accepted.

    Returns:
        bool: ``True`` when a code was accepted within
        :data:`MFA_CODE_ATTEMPTS` tries.
    """
    for remaining in range(MFA_CODE_ATTEMPTS - 1, -1, -1):
        code = str(typer.prompt("Code from the authenticator app")).strip()
        if await attempt(code):
            return True
        typer.echo(
            f"error: invalid MFA code ({remaining} attempt(s) left).",
            err=True,
        )
    return False

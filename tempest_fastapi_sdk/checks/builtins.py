"""Built-in checks for common settings misconfigurations.

Each check reads attributes off the ``context`` (the settings object)
defensively with ``getattr`` and simply returns nothing when the
attribute is absent — so they work against any ``*Settings`` shape and
never assume a field exists. They are registered on the process-wide
:data:`~tempest_fastapi_sdk.checks.registry.default_registry` at import
time under the ``"security"`` / ``"database"`` / ``"deployment"`` tags.

Reading defensively is not the same as reading the right name. A check
that names a field the SDK's own mixins never define is silently inert,
and its default-valued ``getattr`` can invert the condition it guards —
which is what ``DEBUG`` did to :func:`check_debug` and
:func:`check_database` until v0.272.0. Every attribute read here goes
through :func:`_first_present`, which resolves the name the SDK mixins
declare first and keeps a hand-declared alias working.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import Any

from pydantic import SecretStr
from pydantic.fields import FieldInfo

from tempest_fastapi_sdk.checks.messages import CheckMessage, info, warning
from tempest_fastapi_sdk.checks.registry import default_registry

#: Minimum acceptable length for a signing secret.
MIN_SECRET_LENGTH: int = 32

#: Personal SMTP providers unsuitable for production transactional email.
PERSONAL_SMTP_HOSTS: frozenset[str] = frozenset(
    {
        "smtp.aol.com",
        "smtp.gmail.com",
        "smtp.icloud.com",
        "smtp.live.com",
        "smtp-mail.outlook.com",
        "smtp.mail.yahoo.com",
        "smtp.office365.com",
    }
)

#: Path parameter names that must never travel in URL paths (logs/history/encoding).
SENSITIVE_PATH_PARAMS: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "code",
        "otp",
        "passwd",
        "password",
        "pin",
        "secret",
        "senha",
        "token",
    }
)

#: Email path parameter names flagged on mutating or public-write HTTP methods.
_EMAIL_PATH_PARAMS: frozenset[str] = frozenset({"email", "e_mail"})

#: Mutating HTTP methods where email in the path is especially risky.
_MUTATING_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: Pattern extracting ``{name}`` or ``{name:converter}`` segments from route paths.
_PATH_PARAM_RE: re.Pattern[str] = re.compile(r"\{([^}:]+)(?::[^}]*)?\}")

#: Attributes carrying the SMTP host, in precedence order.
_SMTP_HOST_ATTRS: tuple[str, ...] = ("SMTP_HOST", "SMTP_SERVER", "EMAIL_HOST")

#: Attributes that, if present, are treated as signing secrets.
_SECRET_ATTRS: tuple[str, ...] = (
    "JWT_SECRET",
    "JWT_SECRET_KEY",
    "SECRET_KEY",
    "TOKEN_SECRET",
)

#: Attributes carrying the debug flag, in precedence order. ``ServerSettings``
#: names it ``SERVER_DEBUG``; a bare ``DEBUG`` is honoured for projects that
#: declared one by hand.
_DEBUG_ATTRS: tuple[str, ...] = ("SERVER_DEBUG", "DEBUG")

#: Sentinel distinguishing "this field declares no usable default" from a
#: field whose declared default really is ``None``.
_NO_DEFAULT: Any = object()


def _first_present(context: object, *names: str) -> tuple[str, Any] | None:
    """Return the first ``(name, value)`` present and non-``None``.

    Args:
        context (object): The settings object.
        *names (str): Candidate attribute names, in priority order.

    Returns:
        tuple[str, Any] | None: The first hit, or ``None``.
    """
    for name in names:
        value = getattr(context, name, None)
        if value is not None:
            return name, value
    return None


def _debug_enabled(context: object) -> bool:
    """Resolve whether debug mode is on, by field-name precedence.

    Both :func:`check_debug` and :func:`check_database` need the same
    answer, and both used to ask for a bare ``DEBUG`` — a field no SDK
    mixin declares. The miss was not symmetric: it made ``check_debug``
    permanently silent, and it pinned ``check_database`` to the
    non-debug branch, so the SQLite warning fired precisely when debug
    was on.

    Args:
        context (object): The settings object.

    Returns:
        bool: Whether debug mode is on. ``False`` when neither name is
        declared, which is the safe reading — an unknown deployment is
        treated as production.
    """
    hit = _first_present(context, *_DEBUG_ATTRS)
    return bool(hit[1]) if hit is not None else False


def _declared_default(context: object, name: str) -> Any:
    """Return the default declared for ``name`` on a Pydantic settings class.

    Reads ``model_fields`` off the context's **class**, so the answer
    follows a future change of the placeholder instead of being compared
    against a literal the SDK has stopped shipping.

    Args:
        context (object): The settings object.
        name (str): The field name to look up.

    Returns:
        Any: The declared default, or :data:`_NO_DEFAULT` when the
        context is not a Pydantic model, the field is unknown, the field
        is required, or its default comes from a factory (which would
        have to be called to be compared, and calling it may have side
        effects).
    """
    fields: Any = getattr(type(context), "model_fields", None)
    if not isinstance(fields, dict):
        return _NO_DEFAULT
    field: Any = fields.get(name)
    if not isinstance(field, FieldInfo):
        return _NO_DEFAULT
    if field.is_required() or field.default_factory is not None:
        return _NO_DEFAULT
    return field.default


def check_secrets(context: object) -> list[CheckMessage]:
    """Flag empty, still-default or weak signing secrets.

    The three branches are ordered by how specific the advice is, and
    each secret yields at most one message: an empty secret is reported
    as empty even when empty is also its declared default, and a secret
    still carrying its declared default is reported as such even when
    that default is also too short. ``JWT_SECRET`` is skipped under
    ``JWT_SECRET_SOURCE=database``: the key is not read from it, and the
    settings already refuse a short one.

    Args:
        context (object): The settings object.

    Returns:
        list[CheckMessage]: One message per problematic secret.
    """
    if context is None:
        return []
    messages: list[CheckMessage] = []
    for name in _SECRET_ATTRS:
        value = getattr(context, name, None)
        if value is None:
            continue
        if (
            name == "JWT_SECRET"
            and getattr(context, "JWT_SECRET_SOURCE", "env") == "database"
        ):
            continue
        text = value.get_secret_value() if isinstance(value, SecretStr) else str(value)
        default = _declared_default(context, name)
        if text == "":
            messages.append(
                warning(
                    f"{name} is empty — token verification is effectively disabled.",
                    hint="Set a random secret in production (dev-only when empty).",
                    id="security.W001",
                )
            )
        elif default is not _NO_DEFAULT and value == default:
            messages.append(
                warning(
                    f"{name} still holds the default declared by its settings "
                    "field — a deployment that never set it signs tokens with "
                    "a value that lives in source control.",
                    hint="Generate one with `tempest secrets rotate`.",
                    id="security.W004",
                )
            )
        elif len(text) < MIN_SECRET_LENGTH:
            messages.append(
                warning(
                    f"{name} is only {len(text)} chars; use at least "
                    f"{MIN_SECRET_LENGTH}.",
                    hint="Generate one with `tempest secrets rotate`.",
                    id="security.W002",
                )
            )
    return messages


def check_debug(context: object) -> list[CheckMessage]:
    """Note when debug mode is on.

    Args:
        context (object): The settings object.

    Returns:
        list[CheckMessage]: A single info message when debug is on,
        naming whichever of ``SERVER_DEBUG`` / ``DEBUG`` carried it.
    """
    if context is None:
        return []
    hit = _first_present(context, *_DEBUG_ATTRS)
    if hit is None or not hit[1]:
        return []
    name, _ = hit
    return [
        info(
            f"{name} is enabled.",
            hint=f"Ensure {name} is off in production (it leaks internals).",
            id="deployment.I001",
        )
    ]


def check_cors(context: object) -> list[CheckMessage]:
    """Flag wildcard CORS origins combined with credentials.

    Starlette's ``CORSMiddleware`` does not send
    ``Access-Control-Allow-Origin: *`` when credentials are allowed: it
    echoes the request's own ``Origin`` together with
    ``Access-Control-Allow-Credentials: true``, so every site may make
    credentialed reads. ``CORSSettings.production_violations`` refuses the
    pair under ``ENV=production``; this check also warns elsewhere.

    Args:
        context (object): The settings object.

    Returns:
        list[CheckMessage]: A warning when the combination is present.
    """
    if context is None:
        return []
    origins_hit = _first_present(context, "CORS_ORIGINS", "ALLOW_ORIGINS")
    creds_hit = _first_present(context, "CORS_ALLOW_CREDENTIALS", "ALLOW_CREDENTIALS")
    if origins_hit is None:
        return []
    _, origins = origins_hit
    wildcard = origins == "*" or (
        isinstance(origins, (list, tuple, set)) and "*" in origins
    )
    credentials = bool(creds_hit and creds_hit[1])
    if wildcard and credentials:
        return [
            warning(
                "CORS allows all origins ('*') with credentials enabled.",
                hint=(
                    "List explicit origins; with credentials, '*' echoes "
                    "every request Origin back."
                ),
                id="security.W003",
            )
        ]
    return []


def check_database(context: object) -> list[CheckMessage]:
    """Warn when SQLite is configured outside debug mode.

    Args:
        context (object): The settings object.

    Returns:
        list[CheckMessage]: A warning when a non-debug build points at
        SQLite. SQLite under debug is the ordinary development setup and
        is left alone.
    """
    if context is None:
        return []
    hit = _first_present(context, "DATABASE_URL", "DB_URL", "database_url")
    if hit is None:
        return []
    _, url = hit
    if str(url).startswith("sqlite") and not _debug_enabled(context):
        return [
            warning(
                "DATABASE_URL points at SQLite while debug is off.",
                hint="Use PostgreSQL in production; SQLite is for development.",
                id="database.W001",
            )
        ]
    return []


def check_bind_host(context: object) -> list[CheckMessage]:
    """Note when the server binds to all interfaces.

    Args:
        context (object): The settings object.

    Returns:
        list[CheckMessage]: An info message when bound to ``0.0.0.0``.
    """
    if context is None:
        return []
    hit = _first_present(context, "SERVER_HOST", "HOST")
    if hit is not None and str(hit[1]) == "0.0.0.0":
        return [
            info(
                f"{hit[0]} binds to 0.0.0.0 (all interfaces).",
                hint="Prefer 127.0.0.1 for internal services; 0.0.0.0 only "
                "when a separate origin must reach it.",
                id="deployment.I002",
            )
        ]
    return []


def check_email_provider(context: object) -> list[CheckMessage]:
    """Warn when a personal SMTP provider is configured outside debug mode.

    Personal accounts (Gmail, Outlook, Yahoo, iCloud) enforce tight daily
    limits, drop messages into spam and lock out automated senders without
    warning. Debug/development setups are left alone.

    Args:
        context (object): The settings object.

    Returns:
        list[CheckMessage]: A warning when debug is off and the SMTP host
        matches :data:`PERSONAL_SMTP_HOSTS`.
    """
    if context is None or _debug_enabled(context):
        return []
    hit = _first_present(context, *_SMTP_HOST_ATTRS)
    if hit is None:
        return []
    name, raw_host = hit
    host = str(raw_host).strip().lower()
    if host in PERSONAL_SMTP_HOSTS:
        return [
            warning(
                f"{name} points at personal SMTP provider '{host}' while debug is off.",
                hint=(
                    "Use a transactional email provider (SES, Resend, Postmark, "
                    "Brevo, etc.) in production."
                ),
                id="email.W001",
            )
        ]
    return []


def check_sensitive_path_params(
    routes: Sequence[object],
    *,
    allowlist: Collection[str | tuple[str, str]] = (),
) -> list[CheckMessage]:
    """Flag routes that accept sensitive values as URL path parameters.

    URL paths end up in proxy/Nginx access logs, browser history and error
    trackers, and break when values contain ``/``, ``%``, ``?`` or ``#``.
    Flags names in :data:`SENSITIVE_PATH_PARAMS` on any HTTP method, and
    ``email`` / ``e_mail`` on mutating methods (``POST``, ``PUT``, ``PATCH``,
    ``DELETE``).

    Args:
        routes (Sequence[object]): Route objects exposing ``path`` and
            optional ``methods`` attributes (for example ``app.routes``).
        allowlist (Collection[str | tuple[str, str]]): Exempt paths or
            ``(METHOD, path)`` pairs kept on purpose during deprecation.

    Returns:
        list[CheckMessage]: One warning per offending parameter.
    """
    exempt_paths: set[str] = set()
    exempt_pairs: set[tuple[str, str]] = set()
    for entry in allowlist:
        if isinstance(entry, tuple):
            exempt_pairs.add((entry[0].upper(), entry[1]))
        else:
            exempt_paths.add(entry)
    messages: list[CheckMessage] = []
    for route in routes:
        path = getattr(route, "path", None)
        if not isinstance(path, str) or path in exempt_paths:
            continue
        raw_methods = getattr(route, "methods", None)
        methods = (
            {str(m).upper() for m in raw_methods}
            if isinstance(raw_methods, (set, list, tuple, frozenset))
            else set()
        )
        if methods and all((method, path) in exempt_pairs for method in methods):
            continue
        active_methods = {
            method for method in methods if (method, path) not in exempt_pairs
        }
        mutating = bool(active_methods & _MUTATING_METHODS)
        for param in _PATH_PARAM_RE.findall(path):
            lowered = param.strip().lower()
            is_secret = lowered in SENSITIVE_PATH_PARAMS
            is_mutating_email = lowered in _EMAIL_PATH_PARAMS and mutating
            if not (is_secret or is_mutating_email):
                continue
            messages.append(
                warning(
                    f"Route '{path}' accepts sensitive parameter '{{{param}}}' "
                    "in the URL path.",
                    hint=(
                        "Move passwords, tokens, codes and emails to the request "
                        "body (or an Authorization header) so proxies and logs "
                        "never record them."
                    ),
                    id="security.W005",
                )
            )
    return messages


def check_env_example(
    env_example_path: str | Path,
    settings_cls: type[object] | None = None,
) -> list[CheckMessage]:
    """Validate ``.env.example`` syntax and drift against a Settings class.

    Catches spaces around ``=`` and outer quotes that Docker Compose
    ``env_file`` handles differently from local dotenv parsers, plus keys
    not declared on ``settings_cls.model_fields`` that ``extra="ignore"``
    would silently discard.

    Args:
        env_example_path (str | Path): Path to ``.env.example``.
        settings_cls (type[object] | None): Optional Pydantic settings
            class whose ``model_fields`` are compared for drift.

    Returns:
        list[CheckMessage]: Warnings for syntax issues and unknown keys.
    """
    path = Path(env_example_path)
    if not path.is_file():
        return [
            warning(
                f"Environment template '{path}' was not found.",
                hint="Check the path passed to check_env_example().",
                id="config.W001",
            )
        ]
    known_fields: set[str] | None = None
    if settings_cls is not None:
        fields = getattr(settings_cls, "model_fields", None)
        if isinstance(fields, dict):
            known_fields = {str(key) for key in fields}
    messages: list[CheckMessage] = []
    for lineno, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            continue
        key_part, value_part = stripped.split("=", 1)
        key = key_part.strip()
        if key_part != key or value_part != value_part.lstrip():
            messages.append(
                warning(
                    f"{path}:{lineno}: key '{key}' has whitespace around '='.",
                    hint=(
                        "Write KEY=value with no spaces around '=' for Docker "
                        "env_file compatibility."
                    ),
                    id="config.W001",
                )
            )
        value = value_part.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            messages.append(
                warning(
                    f"{path}:{lineno}: key '{key}' wraps its value in outer quotes.",
                    hint=(
                        "Remove outer quotes unless literally required; Docker "
                        "env_file preserves them."
                    ),
                    id="config.W002",
                )
            )
        if (
            settings_cls is not None
            and known_fields is not None
            and key not in known_fields
        ):
            messages.append(
                warning(
                    f"{path}:{lineno}: key '{key}' is not declared on "
                    f"{settings_cls.__name__}.",
                    hint="Fix the typo or add the field to your Settings class.",
                    id="config.W003",
                )
            )
    return messages


def register_builtin_checks() -> None:
    """Register every built-in check on the default registry.

    Idempotent-safe to call once at import; re-registering would
    duplicate messages, so it is guarded by the module-level flag.
    """
    default_registry.register(check_secrets, "settings", "security")
    default_registry.register(check_debug, "settings", "deployment")
    default_registry.register(check_cors, "settings", "security")
    default_registry.register(check_database, "settings", "database")
    default_registry.register(check_bind_host, "settings", "deployment")
    default_registry.register(check_email_provider, "settings", "email", "deployment")


register_builtin_checks()


__all__: list[str] = [
    "MIN_SECRET_LENGTH",
    "PERSONAL_SMTP_HOSTS",
    "SENSITIVE_PATH_PARAMS",
    "check_bind_host",
    "check_cors",
    "check_database",
    "check_debug",
    "check_email_provider",
    "check_env_example",
    "check_secrets",
    "check_sensitive_path_params",
    "register_builtin_checks",
]

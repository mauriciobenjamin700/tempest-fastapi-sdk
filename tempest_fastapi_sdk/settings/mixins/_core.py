"""Environment, server and logging settings mixins."""

from __future__ import annotations

from typing import Any, Literal, Self

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from tempest_fastapi_sdk.core.docs_locale import (
    DEFAULT_DOCS_LOCALE,
    DocsLocale,
    normalize_docs_locale,
)
from tempest_fastapi_sdk.core.logging import (
    DEFAULT_LOG_BACKUP_COUNT,
    DEFAULT_LOG_MAX_BYTES,
    validate_rotate_when,
)
from tempest_fastapi_sdk.settings.base import (
    BaseAppSettings,
    DeprecatedEnvAliasesSettingsSource,
)
from tempest_fastapi_sdk.settings.kwargs import LoggingKwargs
from tempest_fastapi_sdk.settings.mixins._shared import (
    SPOOFABLE_IP_HEADERS,
    AppEnvironment,
)


class EnvironmentSettings(BaseAppSettings):
    """Deployment environment plus the production guard.

    Compose it like any mixin. With ``ENV=production`` the settings
    refuse to build while any composed mixin still holds a development
    value, listing every offending field at once; with ``development``
    or ``test`` nothing changes::

        class Settings(EnvironmentSettings, DatabaseSettings, BaseAppSettings):
            ...

    What counts as a development value is declared by each mixin in its
    :meth:`~BaseAppSettings.production_violations` override, so the
    guard only checks the mixins the service actually lists:

    * :class:`ServerSettings` — ``SERVER_DEBUG`` or ``SERVER_RELOAD`` on.
    * :class:`DatabaseSettings` — a SQLite ``DATABASE_URL``.
    * :class:`JWTSettings` — ``JWT_SECRET`` equal to the declared
      placeholder.
    * :class:`CORSSettings` — ``"*"`` in ``CORS_ORIGINS``.
    * :class:`TokenSettings` — an empty ``TOKEN_SECRET``.
    * :class:`TaskIQSettings` — an empty ``TASKIQ_BROKER_URL``.
    * :class:`StorageSettings` — the local MinIO default access or secret key,
      ``STORAGE_SECURE`` off, or ``STORAGE_PUBLIC_SECURE`` explicitly
      off.
    * :class:`EmailSettings` — a Mailpit/MailHog host, loopback on port
      ``1025``, or a placeholder ``SMTP_FROM_ADDR`` domain.
    * :class:`RevenueCatSettings` — both webhook secrets empty.

    A third-party integration can be switched off instead of configured
    (``STORAGE_ENABLED``, ``EMAIL_ENABLED``, ``FIREBASE_ENABLED``,
    ``REVENUECAT_ENABLED`` set to ``false``): its checks are skipped, the
    boot succeeds, and :meth:`~BaseAppSettings.disabled_integrations`
    names it so the app can log the switch.

    The error message names fields and reasons, never values.

    ``ENV`` has no default. A missing value refuses to build: with a
    ``development`` default, a production host that forgot to set it
    booted with every development value and the guard never ran.

    Attributes:
        ENV (AppEnvironment): ``"development"``, ``"test"`` or
            ``"production"``. Required.
    """

    ENV: AppEnvironment = Field(
        title="Deployment environment",
        description=(
            "Required. ``production`` refuses to build while a composed "
            "mixin holds a development value (SQLite, placeholder secrets, "
            "CORS ``*``, debug/reload, in-memory broker, local MinIO default keys)."
        ),
        examples=["development", "test", "production"],
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Drop the ``.env`` source when ``ENV=test`` comes from outside it.

        A test suite pins ``ENV=test`` in the process environment (or
        passes ``ENV="test"`` to the constructor) so it never inherits the
        developer's configuration. Without this hook the ``.env`` in the
        working directory was still read, and every value the suite did
        not pin itself -- a real ``DATABASE_URL``, an SMTP host, an API
        key -- leaked into the tests.

        The decision reads only the constructor keyword arguments and the
        process environment, never the ``.env`` itself: ``ENV=test``
        written **in** the ``.env`` sets the field like any other value
        and the file is read as usual, because a source cannot be the
        reason it is discarded. With ``ENV`` resolving to anything else,
        or absent from both, the sources are the ones
        :meth:`BaseAppSettings.settings_customise_sources` returns,
        including the deprecated-alias check.

        A ``Settings`` class that overrides this hook itself replaces the
        behaviour; call ``super().settings_customise_sources(...)`` from
        the override to keep it.

        Args:
            settings_cls (type[BaseSettings]): The class being built.
            init_settings (PydanticBaseSettingsSource): Keyword
                arguments passed to the constructor.
            env_settings (PydanticBaseSettingsSource): The process
                environment.
            dotenv_settings (PydanticBaseSettingsSource): The ``.env``
                file.
            file_secret_settings (PydanticBaseSettingsSource): The
                secrets directory.

        Returns:
            tuple[PydanticBaseSettingsSource, ...]: The sources in
            priority order, without ``dotenv_settings`` when the suite
            pinned ``ENV=test``.

        Raises:
            SettingsError: When a deprecated environment variable and
                its replacement are both set to different values.
        """
        explicit: Any = init_settings().get("ENV", env_settings().get("ENV"))
        if isinstance(explicit, str) and explicit.strip() == "test":
            deprecated_aliases = DeprecatedEnvAliasesSettingsSource(
                settings_cls,
                (env_settings,),
            )
            return (
                init_settings,
                env_settings,
                deprecated_aliases,
                file_secret_settings,
            )
        return super().settings_customise_sources(
            settings_cls,
            init_settings,
            env_settings,
            dotenv_settings,
            file_secret_settings,
        )

    @model_validator(mode="after")
    def _refuse_development_values_in_production(self) -> Self:
        """Collect every mixin's violations and refuse to build on any.

        Returns:
            Self: The validated settings, unchanged.

        Raises:
            ValueError: When ``ENV`` is ``"production"`` and
                :meth:`production_violations` returns entries. Pydantic
                wraps it in a ``ValidationError``.
        """
        if self.ENV != "production":
            return self
        violations: list[str] = self.production_violations()
        if violations:
            raise ValueError(
                "ENV=production refuses development values:\n- "
                + "\n- ".join(sorted(violations))
            )
        return self


class ServerSettings(BaseAppSettings):
    """HTTP server bind configuration.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        SERVER_HOST (str): Interface to bind to. Default: ``"127.0.0.1"``.
        SERVER_PORT (int): TCP port the application listens on. Default: ``8000``.
        SERVER_RELOAD (bool): Hot-reload on file changes (dev only). Default: ``False``.
        SERVER_DEBUG (bool): Generic application debug flag. Default: ``False``.
        TRUSTED_IP_HEADER (str | None): The single header the edge proxy
            overwrites with the client address (``x-real-ip``,
            ``cf-connecting-ip``), lowercased. ``None`` uses the TCP peer.
            Pass it as ``trusted_ip_header=`` to ``RateLimitMiddleware``,
            ``AccessLogMiddleware`` and ``HoneypotBanMiddleware``, and as
            ``trusted_header=`` to ``get_client_ip``. ``X-Forwarded-For``
            and ``Forwarded`` are refused. Default: ``None``.
        SERVER_PUBLIC_SCHEME (Literal["http", "https", ""]): The scheme the
            browser uses to reach the service. Pass it as ``scheme=`` to
            ``PublicSchemeMiddleware`` so every absolute URL the server
            builds — the admin login form's ``action`` included — comes
            out in that scheme behind a TLS-terminating proxy. ``""``
            keeps the connection's scheme. Default: ``""``.
        API_DOCS_LOCALE (Literal["en-US", "pt-BR"]): The language the
            SDK's bundled routers (``make_auth_router``,
            ``make_sse_router``, ``make_health_router``, …) write their
            OpenAPI ``summary`` and ``description`` in, when the factory
            is not given ``docs_locale=``. Matched case-insensitively
            (``pt_br``, ``pt`` resolve to ``pt-BR``); any other language
            is refused. Default: ``"en-US"``.

    In ``ENV=production`` (see :class:`EnvironmentSettings`)
    ``SERVER_DEBUG`` and ``SERVER_RELOAD`` must be off.
    """

    SERVER_HOST: str = Field(
        default="127.0.0.1",
        title="Server bind host",
        description=(
            "Interface to bind to. ``127.0.0.1`` for internal services, "
            "``0.0.0.0`` only when consumed from a different origin "
            "(e.g. local frontend dev server)."
        ),
        examples=["127.0.0.1", "0.0.0.0"],
    )
    SERVER_PORT: int = Field(
        default=8000,
        ge=1,
        le=65535,
        title="Server listen port",
        description="TCP port the application listens on.",
        examples=[8000, 8080, 9000],
    )
    SERVER_RELOAD: bool = Field(
        default=False,
        title="Uvicorn auto-reload",
        description=(
            "Whether uvicorn should hot-reload on file changes — development only."
        ),
        examples=[False, True],
    )
    SERVER_DEBUG: bool = Field(
        default=False,
        title="Application debug mode",
        description=(
            "Generic debug flag for the application (verbose error "
            "responses, extra logging hooks)."
        ),
        examples=[False, True],
    )
    TRUSTED_IP_HEADER: str | None = Field(
        default=None,
        title="Trusted client-IP header",
        description=(
            "Single header the edge proxy overwrites with the client "
            "address on every request. ``None`` resolves the client from "
            "the TCP peer, which behind a proxy is the proxy itself. "
            "``X-Forwarded-For`` and ``Forwarded`` are refused: clients "
            "append to them, so their content is client-controlled."
        ),
        examples=[None, "x-real-ip", "cf-connecting-ip"],
    )
    SERVER_PUBLIC_SCHEME: Literal["http", "https", ""] = Field(
        default="",
        title="Public scheme",
        description=(
            "Scheme the browser uses to reach this service. Behind a proxy "
            "that terminates TLS the app sees ``http``, so every absolute "
            "URL it builds (``request.url_for``, the admin login form's "
            "``action``) comes out as ``http://`` and the browser flags "
            "the password form as not secure. Declared rather than read "
            "from ``X-Forwarded-Proto`` because a published port lets a "
            "request skip the proxy and forge forwarded headers. ``''`` "
            "keeps the connection's scheme (local development)."
        ),
        examples=["", "https"],
    )
    API_DOCS_LOCALE: DocsLocale = Field(
        default=DEFAULT_DOCS_LOCALE,
        title="OpenAPI language of the bundled routers",
        description=(
            "Language of the ``summary`` and ``description`` the SDK's "
            "bundled routers write into the OpenAPI document (``/docs``, "
            "``/redoc``, generated clients). ``en-US`` (default) or "
            "``pt-BR``; matched case-insensitively. Paths, field names, "
            "error codes and schema titles are the same in both, so a "
            "client generated from either document is the same client. "
            "A factory's ``docs_locale=`` argument wins over this value."
        ),
        examples=["en-US", "pt-BR"],
    )

    @field_validator("API_DOCS_LOCALE", mode="before")
    @classmethod
    def _normalize_api_docs_locale(cls, value: Any) -> Any:
        """Coerce ``API_DOCS_LOCALE`` into a supported canonical tag.

        Args:
            value (Any): The raw configured value.

        Returns:
            Any: ``"en-US"`` or ``"pt-BR"`` for a string; anything else
            unchanged, for the ``Literal`` check to refuse.

        Raises:
            ValueError: When the string names no supported language.
        """
        if isinstance(value, str):
            return normalize_docs_locale(value)
        return value

    @field_validator("TRUSTED_IP_HEADER")
    @classmethod
    def _refuse_spoofable_ip_header(cls, value: str | None) -> str | None:
        """Normalise the header name and refuse the spoofable ones.

        Header names are case-insensitive on the wire, so the value is
        lowercased; an empty string means "not configured" and becomes
        ``None``.

        ``X-Forwarded-For`` and ``Forwarded`` are refused because a
        proxy **appends** to them: whatever the client sent arrives
        intact in front of the proxy's entry, and every consumer of this
        setting reads the header whole. Trusting one lets a client pick
        the address it is rate limited, logged and banned under.

        Args:
            value (str | None): The configured header name.

        Returns:
            str | None: The lowercased name, or ``None`` when unset.

        Raises:
            ValueError: When the name is ``x-forwarded-for`` or
                ``forwarded``.
        """
        if value is None or not value.strip():
            return None
        name: str = value.strip().lower()
        if name in SPOOFABLE_IP_HEADERS:
            raise ValueError(
                f"TRUSTED_IP_HEADER={name!r} is refused: proxies append to "
                f"this header instead of overwriting it, so its content is "
                f"whatever the client sent. Configure the edge to overwrite "
                f"a single-hop header (e.g. nginx `proxy_set_header "
                f"X-Real-IP $remote_addr`) and name that one, or use the "
                f"CDN's verified header (cf-connecting-ip, true-client-ip)."
            )
        return name

    def production_violations(self) -> list[str]:
        """Refuse the debug and reload switches in production.

        Returns:
            list[str]: The parent's entries plus one per switch left on.
        """
        violations: list[str] = super().production_violations()
        if self.SERVER_DEBUG:
            violations.append(
                "SERVER_DEBUG: debug mode is on (verbose errors leak internals)"
            )
        if self.SERVER_RELOAD:
            violations.append(
                "SERVER_RELOAD: uvicorn auto-reload is a development feature"
            )
        return violations


class LogSettings(BaseAppSettings):
    """Structured logging configuration.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        LOG_LEVEL (str): Default logger level for ``configure_logging``.
            Default: ``"INFO"``.
        LOG_JSON (bool): Emit stdout logs as JSON. Default: ``True``.
        LOG_DIR (str): Directory for per-level + ``500.log`` files; empty
            disables file logging. Default: ``"logs"``.
        LOG_MAX_BYTES (int): Size at which each log file rotates; ``0``
            disables rotation. Default: ``10_000_000``.
        LOG_BACKUP_COUNT (int): Rotated files kept per level.
            Default: ``5``.
        LOG_ROTATE_WHEN (str): Rotate by time instead of size —
            ``midnight``, ``H``, ``D``, ``W0``-``W6``, ``S`` or ``M``
            (case-insensitive). Empty keeps size-based rotation.
            Default: ``""``.
        LOG_ROTATE_INTERVAL (int): Units of ``LOG_ROTATE_WHEN`` per
            period. Default: ``1``.
        LOG_REDACT (bool): Redact e-mails, credentials and sensitive
            ``extra=`` keys from every record with the default
            :class:`~tempest_fastapi_sdk.core.RedactionPolicy`. Default:
            ``False``.
    """

    LOG_LEVEL: str = Field(
        default="INFO",
        title="Root log level",
        description=(
            "Default logger level passed to "
            ":func:`tempest_fastapi_sdk.core.configure_logging`."
        ),
        examples=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    LOG_JSON: bool = Field(
        default=True,
        title="JSON log output",
        description="Whether stdout logs are emitted as JSON.",
        examples=[True, False],
    )
    LOG_DIR: str = Field(
        default="logs",
        title="Log directory",
        description=(
            "Directory for per-level + ``500.log`` files, relative to "
            "the service root. Empty disables file logging (stdout only)."
        ),
        examples=["logs", "/var/log/myapp", ""],
    )
    LOG_MAX_BYTES: int = Field(
        default=DEFAULT_LOG_MAX_BYTES,
        ge=0,
        title="Log rotation size",
        description=(
            "Size in bytes at which each per-level file rotates. ``0`` "
            "turns rotation off, leaving plain ``FileHandler``s for a "
            "host where ``logrotate`` or a sidecar owns retention. "
            "Rotating by default is the safe end of that choice: the "
            "service that never thought about log growth is exactly the "
            "one that fills the disk."
        ),
        examples=[10_000_000, 5_000_000, 0],
    )
    LOG_BACKUP_COUNT: int = Field(
        default=DEFAULT_LOG_BACKUP_COUNT,
        ge=0,
        title="Rotated files kept per level",
        description=(
            "How many rotated files to keep for each level. The disk "
            "budget is ``LOG_MAX_BYTES * (LOG_BACKUP_COUNT + 1)`` per "
            "level, times the six files this SDK writes."
        ),
        examples=[5, 3, 0],
    )
    LOG_ROTATE_WHEN: str = Field(
        default="",
        title="Time-based log rotation",
        description=(
            "Rotate by time instead of size: ``midnight``, ``H``, ``D``, "
            "``W0``-``W6`` (``W0`` is Monday), ``S`` or ``M``, "
            "case-insensitive, always in UTC. When set, ``LOG_MAX_BYTES`` is "
            "ignored and ``LOG_BACKUP_COUNT`` counts past periods: "
            "``midnight`` with ``LOG_BACKUP_COUNT=7`` keeps one week. Empty "
            "keeps size-based rotation."
        ),
        examples=["", "midnight", "H", "W0"],
    )
    LOG_ROTATE_INTERVAL: int = Field(
        default=1,
        ge=1,
        title="Time-based rotation interval",
        description=(
            "How many ``LOG_ROTATE_WHEN`` units make one period — ``6`` "
            "with ``H`` rotates every six hours. Ignored when "
            "``LOG_ROTATE_WHEN`` is empty."
        ),
        examples=[1, 6],
    )
    LOG_REDACT: bool = Field(
        default=False,
        title="Redact log records",
        description=(
            "Whether every handler gets a ``RedactionFilter`` with the "
            "default ``RedactionPolicy`` (e-mails, ``Bearer`` "
            "credentials, JWTs, and sensitive keys such as ``password``, "
            "``token`` or ``email``). A policy with domain keys is passed "
            "to ``configure_logging(redact=...)`` directly."
        ),
        examples=[False, True],
    )

    @field_validator("LOG_ROTATE_WHEN")
    @classmethod
    def _check_rotate_when(cls, value: str) -> str:
        """Refuse an unknown rotation unit at boot, not at the first log.

        Args:
            value (str): The configured unit; empty means size-based.

        Returns:
            str: The value, stripped.

        Raises:
            ValueError: When the unit is not one
                :class:`~logging.handlers.TimedRotatingFileHandler` accepts.
        """
        stripped = value.strip()
        if stripped:
            validate_rotate_when(stripped)
        return stripped

    def logging_kwargs(self) -> LoggingKwargs:
        """Map these settings onto :func:`configure_logging` kwargs.

        Without this, a service wires the call by hand and the two
        rotation knobs are the ones that get left out — they are the
        newest, and a missing one degrades to a default rather than to
        an error.

        ``log_dir`` is passed through as-is, including the empty string,
        which :func:`configure_logging` reads as "no file logging". An
        empty ``LOG_ROTATE_WHEN`` becomes ``rotate_when=None``
        (size-based rotation).

        Returns:
            LoggingKwargs: Keyword arguments ready to splat into
            ``configure_logging(**settings.logging_kwargs())``.
        """
        return {
            "level": self.LOG_LEVEL,
            "json_output": self.LOG_JSON,
            "log_dir": self.LOG_DIR,
            "max_bytes": self.LOG_MAX_BYTES,
            "backup_count": self.LOG_BACKUP_COUNT,
            "rotate_when": self.LOG_ROTATE_WHEN or None,
            "rotate_interval": self.LOG_ROTATE_INTERVAL,
            "redact": self.LOG_REDACT,
        }

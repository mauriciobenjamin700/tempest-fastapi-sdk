"""Database, Redis, RabbitMQ, JWT and CORS settings mixins."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator

from tempest_fastapi_sdk._placeholders import is_placeholder
from tempest_fastapi_sdk.settings.base import BaseAppSettings, in_production
from tempest_fastapi_sdk.settings.kwargs import (
    DatabaseKwargs,
    DeferredJWTKwargs,
    JWTKwargs,
    QueryWarningKwargs,
    RedisKwargs,
)
from tempest_fastapi_sdk.settings.mixins._shared import _cors_regex_probe_origins


class DatabaseSettings(BaseAppSettings):
    """SQLAlchemy database connection configuration.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        DATABASE_URL (str): Async SQLAlchemy connection URL.
            Default: ``"sqlite+aiosqlite:///./app.db"``.
        DATABASE_ECHO (bool): Print every SQL statement to the logger
            (dev only). Default: ``False``.
        DATABASE_POOL_SIZE (int): Number of persistent pool connections.
            Default: ``10``.
        DATABASE_MAX_OVERFLOW (int): Max extra connections opened past the
            pool size under load. Default: ``20``.
        DATABASE_POOL_RECYCLE (int): Seconds before a pooled connection is
            recycled. Default: ``3600``.
        DATABASE_SQLITE_WAL (bool): Put SQLite engines in WAL mode.
            Ignored on other backends. Default: ``True``.
        DATABASE_SQLITE_BUSY_TIMEOUT (float): Seconds a SQLite
            connection waits on a lock before failing. Ignored on other
            backends. Default: ``30.0``.
        DATABASE_SQLITE_FOREIGN_KEYS (bool): Make SQLite enforce
            ``FOREIGN KEY`` constraints and ``ON DELETE`` actions.
            Ignored on other backends. Default: ``True``.
        QUERY_WARN_REPEATED (int | None): Times a request may run the same
            query before it is logged, with the line that runs it. Ignored in
            production. Default: ``None``, which never looks.
    """

    DATABASE_URL: str = Field(
        default="sqlite+aiosqlite:///./app.db",
        title="Database URL",
        description="Async SQLAlchemy connection URL.",
        examples=[
            "sqlite+aiosqlite:///./app.db",
            "postgresql+asyncpg://app:app@localhost:5432/app",
        ],
    )
    DATABASE_ECHO: bool = Field(
        default=False,
        title="Echo SQL statements",
        description="Print every SQL statement to the logger (dev only).",
        examples=[False, True],
    )
    DATABASE_POOL_SIZE: int = Field(
        default=10,
        ge=1,
        title="Connection pool size",
        description="Number of persistent connections (ignored on SQLite).",
        examples=[10, 20, 50],
    )
    DATABASE_MAX_OVERFLOW: int = Field(
        default=20,
        ge=0,
        title="Pool overflow capacity",
        description=(
            "Maximum extra connections opened past ``DATABASE_POOL_SIZE`` "
            "when under load."
        ),
        examples=[0, 10, 20],
    )
    DATABASE_POOL_RECYCLE: int = Field(
        default=3600,
        ge=1,
        title="Pool recycle interval (seconds)",
        description=(
            "Seconds before a pooled connection is recycled. Lower this "
            "if the database server closes idle connections aggressively."
        ),
        examples=[300, 1800, 3600],
    )

    DATABASE_SQLITE_WAL: bool = Field(
        default=True,
        title="SQLite WAL mode",
        description=(
            "Put SQLite engines in WAL mode so a reader and a writer "
            "stop excluding each other (web process plus worker on one "
            "file). Ignored on other backends."
        ),
        examples=[True, False],
    )
    DATABASE_SQLITE_BUSY_TIMEOUT: float = Field(
        default=30.0,
        ge=0.0,
        title="SQLite busy timeout (seconds)",
        description=(
            "Seconds a SQLite connection waits for a lock another "
            "connection holds before failing with ``database is "
            "locked``. Ignored on other backends."
        ),
        examples=[5.0, 30.0, 60.0],
    )
    DATABASE_SQLITE_FOREIGN_KEYS: bool = Field(
        default=True,
        title="SQLite foreign key enforcement",
        description=(
            "Run ``PRAGMA foreign_keys=ON`` on every SQLite connection, so "
            "an orphan row raises and ``ON DELETE CASCADE`` deletes the "
            "children, as on PostgreSQL. Turn off only for a database that "
            "already holds orphan rows. Ignored on other backends."
        ),
        examples=[True, False],
    )

    QUERY_WARN_REPEATED: int | None = Field(
        default=None,
        ge=2,
        title="Repeated query warning",
        description=(
            "Times a request may run the same query before it is logged, "
            "with the line that runs it. Ignored in production."
        ),
        examples=[3, 5],
    )

    def database_kwargs(self) -> DatabaseKwargs:
        """Map these settings onto :class:`AsyncDatabaseManager` kwargs.

        Returns:
            DatabaseKwargs: Keyword arguments ready to splat into
            ``AsyncDatabaseManager(**settings.database_kwargs())``.
        """
        return {
            "db_url": self.DATABASE_URL,
            "echo": self.DATABASE_ECHO,
            "pool_size": self.DATABASE_POOL_SIZE,
            "max_overflow": self.DATABASE_MAX_OVERFLOW,
            "pool_recycle": self.DATABASE_POOL_RECYCLE,
            "sqlite_wal": self.DATABASE_SQLITE_WAL,
            "sqlite_busy_timeout": self.DATABASE_SQLITE_BUSY_TIMEOUT,
            "sqlite_foreign_keys": self.DATABASE_SQLITE_FOREIGN_KEYS,
        }

    def query_warning_kwargs(self) -> QueryWarningKwargs:
        """Map ``QUERY_WARN_REPEATED`` onto ``install_query_warning`` kwargs.

        In production the value is ignored: finding the line that runs a query
        reads the stack on every statement.

        Returns:
            QueryWarningKwargs: Keyword arguments ready to splat into
            ``install_query_warning(app, db, **settings.query_warning_kwargs())``.
        """
        return {
            "warn_repeated": None if in_production(self) else self.QUERY_WARN_REPEATED
        }

    def production_violations(self) -> list[str]:
        """Refuse SQLite as the production database.

        Returns:
            list[str]: The parent's entries plus one when
            ``DATABASE_URL`` uses a ``sqlite`` dialect.
        """
        violations: list[str] = super().production_violations()
        if self.DATABASE_URL.strip().lower().startswith("sqlite"):
            violations.append(
                "DATABASE_URL: points at SQLite (the development default)"
            )
        return violations


class RedisSettings(BaseAppSettings):
    """Redis connection configuration.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        REDIS_URL (str): ``redis://[user:pass@]host:port/db`` connection URL.
            Default: ``"redis://localhost:6379/0"``.
        REDIS_DECODE_RESPONSES (bool): Decode bytes to ``str`` automatically.
            Default: ``True``.
    """

    REDIS_URL: str = Field(
        default="redis://localhost:6379/0",
        title="Redis URL",
        description="``redis://[user:pass@]host:port/db`` connection URL.",
        examples=[
            "redis://localhost:6379/0",
            "rediss://:secret@redis.internal:6380/1",
        ],
    )
    REDIS_DECODE_RESPONSES: bool = Field(
        default=True,
        title="Decode responses to str",
        description=(
            "Whether the client decodes bytes to ``str`` automatically. "
            "Set ``False`` for binary payloads."
        ),
        examples=[True, False],
    )

    def redis_kwargs(self) -> RedisKwargs:
        """Map these settings onto :class:`AsyncRedisManager` kwargs.

        Returns:
            RedisKwargs: Keyword arguments ready to splat into
            ``AsyncRedisManager(**settings.redis_kwargs())``.
        """
        return {
            "url": self.REDIS_URL,
            "decode_responses": self.REDIS_DECODE_RESPONSES,
        }


class RabbitMQSettings(BaseAppSettings):
    """RabbitMQ / FastStream broker configuration.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        RABBITMQ_URL (str): ``amqp://user:pass@host:port/vhost`` connection
            URL. Default: ``"amqp://guest:guest@localhost:5672/"``.
        RABBITMQ_PREFETCH_COUNT (int): Number of unacked messages a consumer
            can hold. Default: ``10``.
    """

    RABBITMQ_URL: str = Field(
        default="amqp://guest:guest@localhost:5672/",
        title="RabbitMQ AMQP URL",
        description="``amqp://user:pass@host:port/vhost`` connection URL.",
        examples=[
            "amqp://guest:guest@localhost:5672/",
            "amqps://app:secret@rabbit.internal:5671/prod",
        ],
    )
    RABBITMQ_PREFETCH_COUNT: int = Field(
        default=10,
        ge=1,
        title="Consumer prefetch count",
        description=(
            "Number of unacked messages a consumer can hold. Tune for "
            "throughput vs. fairness across consumers."
        ),
        examples=[1, 10, 50],
    )


class JWTSettings(BaseAppSettings):
    """JWT signing and verification configuration.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        JWT_SECRET (SecretStr): Shared secret used to sign JWTs (>= 32 bytes for
            HS256). Default: ``"change-me-change-me-change-me-32"``.
        JWT_ALGORITHM (str): JOSE algorithm used to sign and verify tokens.
            Default: ``"HS256"``.
        JWT_ACCESS_TTL_SECONDS (int): Lifetime of issued access tokens.
            Default: ``3600``.
        JWT_REFRESH_TTL_SECONDS (int): Lifetime of issued refresh tokens.
            Default: ``604800``.
        JWT_ISSUER (str | None): Value of the ``iss`` claim; ``None`` omits
            it. Default: ``None``.
        JWT_SECRET_SOURCE (Literal["env", "database"]): Where the signing key
            comes from. ``"env"`` is ``JWT_SECRET``. ``"database"`` accepts a
            production boot without one: the placeholder is erased from
            ``JWT_SECRET`` (it reads empty, so nothing can sign with it) and
            :func:`~tempest_fastapi_sdk.auth.bind_jwt_secret` finds the key at
            startup. A real ``JWT_SECRET`` still wins. Default: ``"env"``.
    """

    JWT_SECRET: SecretStr = Field(
        default=SecretStr("change-me-change-me-change-me-32"),
        min_length=32,
        title="JWT signing secret",
        description=(
            "Shared secret used to sign JWTs. MUST be at least 32 bytes "
            "for ``HS256``; production deployments **MUST** override the "
            "default at deploy time."
        ),
        examples=["change-me-change-me-change-me-32"],
    )
    JWT_ALGORITHM: str = Field(
        default="HS256",
        title="JWT signing algorithm",
        description="JOSE algorithm identifier used to sign and verify tokens.",
        examples=["HS256", "HS512", "RS256"],
    )
    JWT_ACCESS_TTL_SECONDS: int = Field(
        default=3600,
        ge=1,
        title="Access-token TTL (seconds)",
        description="Lifetime of access tokens issued by the service.",
        examples=[900, 3600, 7200],
    )
    JWT_REFRESH_TTL_SECONDS: int = Field(
        default=86_400 * 7,
        ge=1,
        title="Refresh-token TTL (seconds)",
        description="Lifetime of refresh tokens issued by the service.",
        examples=[86_400, 86_400 * 7, 86_400 * 30],
    )
    JWT_ISSUER: str | None = Field(
        default=None,
        title="JWT issuer claim",
        description=("Value of the ``iss`` claim. ``None`` omits the claim entirely."),
        examples=[None, "tempest-api", "https://auth.example.com"],
    )
    JWT_SECRET_SOURCE: Literal["env", "database"] = Field(
        default="env",
        title="JWT signing key source",
        description=(
            "``env`` signs with ``JWT_SECRET``. ``database`` signs with the key "
            "the service generates on its first boot and stores, in plain text, "
            "in its own database; a real ``JWT_SECRET`` still wins."
        ),
        examples=["env", "database"],
    )

    @model_validator(mode="after")
    def _erase_placeholder_when_the_key_is_in_the_database(self) -> Self:
        """Empty ``JWT_SECRET`` when it is not a real key and the database has it.

        The production guard lets the placeholder through with
        ``JWT_SECRET_SOURCE=database``, so any code that still reads
        ``JWT_SECRET`` would sign with a public value. Empty makes it fail.

        Returns:
            Self: The settings.
        """
        if self.JWT_SECRET_SOURCE == "database":
            declared = type(self).model_fields["JWT_SECRET"].default
            if declared == self.JWT_SECRET or is_placeholder(
                self.JWT_SECRET.get_secret_value()
            ):
                object.__setattr__(self, "JWT_SECRET", SecretStr(""))
        return self

    def jwt_kwargs(self) -> JWTKwargs:
        """Map these settings onto :class:`JWTUtils` constructor kwargs.

        ``JWT_ACCESS_TTL_SECONDS`` becomes the ``default_ttl`` timedelta;
        the refresh TTL is not a ``JWTUtils`` parameter (it is consumed by
        the bundled auth flow) and is intentionally left out.

        Returns:
            JWTKwargs: Keyword arguments ready to splat into
            ``JWTUtils(**settings.jwt_kwargs())``.

        Raises:
            ValueError: When ``JWT_SECRET_SOURCE`` is ``"database"`` and no
                real ``JWT_SECRET`` is set, so there is no key to hand out.
        """
        if (
            self.JWT_SECRET_SOURCE == "database"
            and not self.JWT_SECRET.get_secret_value()
        ):
            raise ValueError(
                "JWT_SECRET_SOURCE=database and JWT_SECRET is not set: use "
                "DeferredJWTUtils(**settings.deferred_jwt_kwargs()) and "
                "bind_jwt_secret at startup"
            )
        return {
            "secret": self.JWT_SECRET.get_secret_value(),
            "algorithm": self.JWT_ALGORITHM,
            "default_ttl": timedelta(seconds=self.JWT_ACCESS_TTL_SECONDS),
            "issuer": self.JWT_ISSUER,
        }

    def deferred_jwt_kwargs(self) -> DeferredJWTKwargs:
        """Map these settings onto :class:`DeferredJWTUtils` constructor kwargs.

        Returns:
            DeferredJWTKwargs: Keyword arguments ready to splat into
            ``DeferredJWTUtils(**settings.deferred_jwt_kwargs())``.
        """
        return {
            "algorithm": self.JWT_ALGORITHM,
            "default_ttl": timedelta(seconds=self.JWT_ACCESS_TTL_SECONDS),
            "issuer": self.JWT_ISSUER,
        }

    def production_violations(self) -> list[str]:
        """Refuse the placeholder signing secret in production.

        The placeholder is read from ``JWTSettings.model_fields`` — the
        default this mixin declares — rather than from a copied literal,
        so changing the default cannot leave the check comparing against
        a string the SDK stopped shipping.

        Returns:
            list[str]: The parent's entries plus one when ``JWT_SECRET``
            still equals the mixin's declared default and
            ``JWT_SECRET_SOURCE`` is ``"env"``.
        """
        violations: list[str] = super().production_violations()
        if (
            self.JWT_SECRET_SOURCE == "env"
            and JWTSettings.model_fields["JWT_SECRET"].default == self.JWT_SECRET
        ):
            violations.append(
                "JWT_SECRET: still the public placeholder declared by JWTSettings"
            )
        return violations


class CORSSettings(BaseAppSettings):
    """CORS middleware configuration.

    .. warning::
        The default ``CORS_ORIGINS=["*"]`` is permissive on purpose
        so local development works out of the box. **Never** ship
        this default to production — set ``CORS_ORIGINS`` to the
        explicit list of trusted frontend origins. Do not combine
        ``"*"`` with ``CORS_ALLOW_CREDENTIALS=True``: Starlette's
        ``CORSMiddleware`` then answers every request with the caller's
        own ``Origin`` plus ``Access-Control-Allow-Credentials: true``,
        so every site may make credentialed reads. With ``ENV=production``
        (:class:`EnvironmentSettings`) the settings refuse to build in
        that case, and also when credentials are allowed together with a
        ``CORS_ORIGIN_REGEX`` that accepts arbitrary origins or with the
        ``"null"`` origin. Development and test builds keep accepting the
        pair.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        CORS_ORIGINS (list[str]): Allowed origins; override in production.
            Default: ``["*"]``.
        CORS_ORIGIN_REGEX (str): Regex matched against the request
            ``Origin`` for session-varying origins (dev tunnels, preview
            deploys). Empty disables it. Default: ``""``.
        CORS_ALLOW_CREDENTIALS (bool): Allow cookies / auth headers
            cross-origin. Default: ``False``.
        CORS_ALLOW_METHODS (list[str]): HTTP verbs accepted by the preflight
            check. Default: ``["*"]``.
        CORS_ALLOW_HEADERS (list[str]): Request headers accepted by the
            preflight check. Default: ``["*"]``.
        CORS_EXPOSE_HEADERS (list[str]): Headers exposed to browser
            JavaScript. Default: ``["X-Request-ID"]``.
        CORS_MAX_AGE (int): How long the browser may cache the preflight
            response (seconds). Default: ``600``.
    """

    CORS_ORIGINS: list[str] = Field(
        default_factory=lambda: ["*"],
        title="Allowed CORS origins",
        description=(
            "Allowed origins. **Override in production.** Defaults to "
            '``["*"]`` for development only.'
        ),
        examples=[
            ["*"],
            ["https://app.example.com", "https://admin.example.com"],
        ],
    )
    CORS_ORIGIN_REGEX: str = Field(
        default="",
        title="Allowed CORS origin regex",
        description=(
            "Regex matched against the request ``Origin`` for origins that "
            "vary per session (e.g. ngrok / Cloudflare dev tunnels, preview "
            "deployments). Empty disables it. Works alongside "
            '``CORS_ORIGINS`` and, unlike ``["*"]``, is compatible with '
            "``CORS_ALLOW_CREDENTIALS=True``."
        ),
        examples=["", r"https://.*\.ngrok-free\.app", r"https://.*\.vercel\.app"],
    )
    CORS_ALLOW_CREDENTIALS: bool = Field(
        default=False,
        title="Allow credentials cross-origin",
        description=(
            "Whether the browser may attach cookies / auth headers to "
            'cross-origin requests. With ``CORS_ORIGINS=["*"]`` Starlette '
            "echoes every request ``Origin`` with credentials allowed; "
            "``ENV=production`` refuses that pair."
        ),
        examples=[False, True],
    )
    CORS_ALLOW_METHODS: list[str] = Field(
        default_factory=lambda: ["*"],
        title="Allowed HTTP methods",
        description="HTTP verbs accepted by the CORS preflight check.",
        examples=[["*"], ["GET", "POST", "PUT", "DELETE", "PATCH"]],
    )
    CORS_ALLOW_HEADERS: list[str] = Field(
        default_factory=lambda: ["*"],
        title="Allowed request headers",
        description="Headers accepted by the CORS preflight check.",
        examples=[["*"], ["Content-Type", "Authorization", "X-Request-ID"]],
    )
    CORS_EXPOSE_HEADERS: list[str] = Field(
        default_factory=lambda: ["X-Request-ID"],
        title="Headers exposed to JavaScript",
        description=(
            "Headers exposed to browser JavaScript via "
            "``Access-Control-Expose-Headers``."
        ),
        examples=[["X-Request-ID"], ["X-Request-ID", "X-RateLimit-Remaining"]],
    )
    CORS_MAX_AGE: int = Field(
        default=600,
        ge=0,
        title="Preflight cache TTL (seconds)",
        description="How long the browser may cache the CORS preflight response.",
        examples=[0, 600, 3600],
    )

    def production_violations(self) -> list[str]:
        """Refuse wildcard and credential-reflecting origins in production.

        With ``CORS_ALLOW_CREDENTIALS=True``, Starlette's ``CORSMiddleware``
        answers an accepted origin with that exact ``Origin`` plus
        ``Access-Control-Allow-Credentials: true``. Any rule that accepts
        origins nobody listed therefore hands credentialed cross-origin
        reads to arbitrary sites: ``"*"`` in ``CORS_ORIGINS``, a
        ``CORS_ORIGIN_REGEX`` that fully matches an untrusted probe
        origin (:func:`_cors_regex_probe_origins`: reserved ``.invalid``
        hosts, ``https://evil.com`` and its subdomain, and look-alikes of
        each listed origin with a suffix appended, a prefix glued or the
        top-level label swapped), and the ``"null"`` origin that sandboxed
        iframes and ``data:`` documents send. The entry names the probe
        the regex accepted. A regex that does not compile is left to the
        middleware, which raises on it.

        No end anchor (``$``) is required: Starlette's ``CORSMiddleware``
        applies the regex with ``re.Pattern.fullmatch`` (starlette 1.6.0,
        the floor ``fastapi>=0.165.0`` admits, through 1.10.0), so
        ``https://([a-z]+\\.)?example\\.com`` already rejects
        ``https://example.com.evil.net``. What lets a look-alike through
        is an open-ended tail such as ``.*``, which the probes catch with
        or without the anchor.

        Returns:
            list[str]: The parent's entries plus one per offending rule.
        """
        violations: list[str] = super().production_violations()
        if "*" in self.CORS_ORIGINS:
            violations.append(
                'CORS_ORIGINS: contains "*" (list the trusted frontend origins)'
            )
        if not self.CORS_ALLOW_CREDENTIALS:
            return violations
        if "*" in self.CORS_ORIGINS:
            violations.append(
                'CORS_ALLOW_CREDENTIALS: true with "*" in CORS_ORIGINS '
                "(every origin is echoed back with credentials)"
            )
        if "null" in self.CORS_ORIGINS:
            violations.append(
                'CORS_ALLOW_CREDENTIALS: true with "null" in CORS_ORIGINS '
                "(any sandboxed document sends that origin)"
            )
        if self.CORS_ORIGIN_REGEX:
            try:
                pattern: re.Pattern[str] = re.compile(self.CORS_ORIGIN_REGEX)
            except re.error:
                return violations
            accepted: str | None = next(
                (
                    probe
                    for probe in _cors_regex_probe_origins(self.CORS_ORIGINS)
                    if pattern.fullmatch(probe)
                ),
                None,
            )
            if accepted is not None:
                violations.append(
                    "CORS_ALLOW_CREDENTIALS: true with a CORS_ORIGIN_REGEX "
                    f"that accepts arbitrary origins such as {accepted} "
                    "(anchor it to your domains)"
                )
        return violations

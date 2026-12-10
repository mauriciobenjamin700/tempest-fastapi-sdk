"""Tests for tempest_fastapi_sdk.settings.mixins."""

import logging
import os
import subprocess
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest
from pydantic import ValidationError
from pydantic_settings import SettingsConfigDict

from tempest_fastapi_sdk.api import GoogleOAuthClient
from tempest_fastapi_sdk.core import (
    DEFAULT_LOG_BACKUP_COUNT,
    DEFAULT_LOG_MAX_BYTES,
    RedactionFilter,
    configure_logging,
)
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    CORSSettings,
    DatabaseSettings,
    EmailSettings,
    JWTSettings,
    LogSettings,
    OAuthSettings,
    OpenPixSettings,
    RabbitMQSettings,
    RedisSettings,
    ServerSettings,
    TaskIQSettings,
    TokenSettings,
    UploadSettings,
    WebPushSettings,
)


class Composed(
    ServerSettings,
    LogSettings,
    OpenPixSettings,
    DatabaseSettings,
    RedisSettings,
    RabbitMQSettings,
    JWTSettings,
    CORSSettings,
    EmailSettings,
    UploadSettings,
    TokenSettings,
    WebPushSettings,
    TaskIQSettings,
    BaseAppSettings,
):
    """Aggregate every mixin to verify they compose cleanly."""

    model_config = SettingsConfigDict(env_file=None, frozen=True)


class TestMixinDefaults:
    def test_server_settings_defaults(self) -> None:
        settings = ServerSettings()
        assert settings.SERVER_HOST == "127.0.0.1"
        assert settings.SERVER_PORT == 8000
        assert settings.SERVER_RELOAD is False
        assert settings.SERVER_DEBUG is False

    def test_log_settings_defaults(self) -> None:
        settings = LogSettings()
        assert settings.LOG_LEVEL == "INFO"
        assert settings.LOG_JSON is True

    def test_database_settings_defaults(self) -> None:
        settings = DatabaseSettings()
        assert "sqlite" in settings.DATABASE_URL
        assert settings.DATABASE_POOL_SIZE == 10

    def test_redis_settings_defaults(self) -> None:
        settings = RedisSettings()
        assert settings.REDIS_URL.startswith("redis://")
        assert settings.REDIS_DECODE_RESPONSES is True

    def test_rabbitmq_settings_defaults(self) -> None:
        settings = RabbitMQSettings()
        assert settings.RABBITMQ_URL.startswith("amqp://")

    def test_jwt_settings_defaults(self) -> None:
        settings = JWTSettings()
        assert len(settings.JWT_SECRET.get_secret_value()) >= 32
        assert settings.JWT_ALGORITHM == "HS256"

    def test_cors_settings_defaults(self) -> None:
        settings = CORSSettings()
        assert settings.CORS_ORIGINS == ["*"]
        assert settings.CORS_EXPOSE_HEADERS == ["X-Request-ID"]

    def test_email_settings_defaults(self) -> None:
        settings = EmailSettings()
        assert settings.SMTP_HOST == "localhost"
        assert settings.SMTP_PORT == 587
        assert settings.SMTP_USE_TLS is True
        assert settings.SMTP_USE_SSL is False
        assert settings.SMTP_FROM_ADDR.endswith("@example.com")
        assert settings.SMTP_USERNAME is None
        assert settings.SMTP_PASSWORD is None

    def test_email_kwargs_maps_smtp_names_to_emailutils(self) -> None:
        settings = EmailSettings(
            SMTP_HOST="smtp.example.com",
            SMTP_PORT=465,
            SMTP_FROM_ADDR="ops@example.com",
            SMTP_USERNAME="apikey",
            SMTP_PASSWORD="secret",
            SMTP_USE_TLS=False,  # STARTTLS off
            SMTP_USE_SSL=True,  # implicit TLS on
            SMTP_TIMEOUT_SECONDS=10.0,
        )
        kwargs = settings.email_kwargs()
        assert kwargs == {
            "host": "smtp.example.com",
            "port": 465,
            "from_addr": "ops@example.com",
            "username": "apikey",
            "password": "secret",
            # SMTP_USE_TLS (STARTTLS) -> use_starttls; SMTP_USE_SSL -> use_tls.
            "use_tls": True,
            "use_starttls": False,
            "require_tls": False,
            "timeout": 10.0,
        }

    def test_email_kwargs_splats_into_emailutils(self) -> None:
        # Guards the documented `EmailUtils(**settings.email_kwargs())`
        # recipe: every key must be a real constructor parameter.
        from tempest_fastapi_sdk.utils import EmailUtils

        mailer = EmailUtils(**EmailSettings().email_kwargs())
        assert mailer.host == "localhost"
        assert mailer.use_starttls is True  # mirrors SMTP_USE_TLS default

    def test_database_kwargs_splats_into_manager(self) -> None:
        from tempest_fastapi_sdk import AsyncDatabaseManager

        kwargs = DatabaseSettings().database_kwargs()
        assert set(kwargs) == {
            "db_url",
            "echo",
            "pool_size",
            "max_overflow",
            "pool_recycle",
            "sqlite_wal",
            "sqlite_busy_timeout",
            "sqlite_foreign_keys",
        }
        manager = AsyncDatabaseManager(**kwargs)  # no connection opened
        assert manager is not None

    def test_redis_kwargs_splats_into_manager(self) -> None:
        from tempest_fastapi_sdk.cache import AsyncRedisManager

        kwargs = RedisSettings().redis_kwargs()
        assert kwargs == {"url": "redis://localhost:6379/0", "decode_responses": True}
        assert AsyncRedisManager(**kwargs) is not None

    def test_jwt_kwargs_splats_into_jwtutils(self) -> None:
        from datetime import timedelta

        from tempest_fastapi_sdk.utils import JWTUtils

        kwargs = JWTSettings().jwt_kwargs()
        assert kwargs["default_ttl"] == timedelta(seconds=3600)
        assert set(kwargs) == {"secret", "algorithm", "default_ttl", "issuer"}
        assert JWTUtils(**kwargs) is not None

    def test_upload_kwargs_splats_into_uploadutils(self) -> None:
        from tempest_fastapi_sdk.utils import UploadUtils

        kwargs = UploadSettings().upload_kwargs()
        assert set(kwargs) == {
            "source",
            "max_size_bytes",
            "allowed_extensions",
            "allowed_mimetypes",
        }
        assert UploadUtils(**kwargs) is not None

    def test_webpush_kwargs_splats_into_dispatcher(self) -> None:
        from tempest_fastapi_sdk.webpush import WebPushDispatcher

        kwargs = WebPushSettings().webpush_kwargs()
        assert set(kwargs) == {"vapid_private_key", "vapid_subject", "ttl_seconds"}
        assert WebPushDispatcher(**kwargs) is not None

    def test_enabled_reflects_private_key(self) -> None:
        assert WebPushSettings().webpush_enabled is False
        assert WebPushSettings(VAPID_PRIVATE_KEY="k").webpush_enabled is True

    def test_storage_kwargs_splats_into_client(self) -> None:
        from tempest_fastapi_sdk.settings import StorageSettings
        from tempest_fastapi_sdk.storage import AsyncMinIOClient

        kwargs = StorageSettings().storage_kwargs()
        assert set(kwargs) == {
            "endpoint",
            "access_key",
            "secret_key",
            "default_bucket",
            "secure",
            "region",
            "public_endpoint",
            "public_secure",
            "accel_redirect",
            "accel_prefix",
        }
        assert AsyncMinIOClient(**kwargs) is not None

    def test_storage_accel_settings_reach_the_client(self) -> None:
        from tempest_fastapi_sdk.settings import StorageSettings
        from tempest_fastapi_sdk.storage import AsyncMinIOClient

        settings = StorageSettings(
            STORAGE_ACCEL_REDIRECT=True, STORAGE_ACCEL_PREFIX="/_media/"
        )
        client = AsyncMinIOClient(**settings.storage_kwargs())
        assert client.accel_redirect is True
        assert client.accel_prefix == "/_media/"
        assert StorageSettings().STORAGE_ACCEL_REDIRECT is False
        assert StorageSettings().STORAGE_ACCEL_PREFIX == "/_bucket/"

    def test_upload_settings_defaults(self) -> None:
        settings = UploadSettings()
        assert settings.UPLOAD_DIR == "./var/uploads"
        assert settings.UPLOAD_MAX_SIZE_BYTES == 10 * 1024 * 1024
        assert len(settings.UPLOAD_ALLOWED_EXTENSIONS) == 0
        assert len(settings.UPLOAD_ALLOWED_MIMETYPES) == 0

    def test_token_settings_defaults(self) -> None:
        settings = TokenSettings()
        assert settings.TOKEN_SECRET.get_secret_value() == ""

    def test_webpush_settings_defaults(self) -> None:
        settings = WebPushSettings()
        assert settings.VAPID_PUBLIC_KEY == ""
        assert settings.VAPID_PRIVATE_KEY.get_secret_value() == ""
        assert settings.VAPID_SUBJECT.startswith("mailto:")
        assert settings.WEBPUSH_DEFAULT_TTL_SECONDS == 86_400

    def test_taskiq_settings_defaults(self) -> None:
        settings = TaskIQSettings()
        assert settings.TASKIQ_BROKER_URL.startswith("amqp://")
        assert settings.TASKIQ_RESULT_BACKEND_URL is None


class TestComposition:
    def test_composed_settings_loads_all_fields(self) -> None:
        s = Composed()
        assert s.SERVER_HOST == "127.0.0.1"
        assert s.LOG_LEVEL == "INFO"
        assert s.DATABASE_URL.endswith("app.db")
        assert s.REDIS_URL.startswith("redis://")
        assert s.RABBITMQ_URL.startswith("amqp://")
        assert s.JWT_SECRET.get_secret_value()
        assert s.CORS_ORIGINS
        assert s.SMTP_HOST == "localhost"
        assert s.UPLOAD_DIR == "./var/uploads"
        assert s.TOKEN_SECRET.get_secret_value() == ""
        assert s.VAPID_SUBJECT.startswith("mailto:")
        assert s.TASKIQ_BROKER_URL.startswith("amqp://")

    def test_env_override(self) -> None:
        os.environ["SERVER_HOST"] = "0.0.0.0"
        os.environ["DATABASE_URL"] = "postgresql+asyncpg://x/y"
        os.environ["SMTP_HOST"] = "smtp.gmail.com"
        os.environ["TOKEN_SECRET"] = "super-secret"
        try:
            s = Composed()
            assert s.SERVER_HOST == "0.0.0.0"
            assert s.DATABASE_URL == "postgresql+asyncpg://x/y"
            assert s.SMTP_HOST == "smtp.gmail.com"
            assert s.TOKEN_SECRET.get_secret_value() == "super-secret"
        finally:
            for key in ("SERVER_HOST", "DATABASE_URL", "SMTP_HOST", "TOKEN_SECRET"):
                os.environ.pop(key, None)


class TestEnvFilePriority:
    """Regression: composing mixins must keep ``env_file=".env"``.

    Each mixin inherits :class:`BaseAppSettings`, so the canonical
    ``model_config`` (``env_file=".env"``, ``extra="ignore"``,
    ``case_sensitive=True``) survives on the composed class for any
    valid base ordering. ``BaseAppSettings`` itself must be the last
    base — since the mixins subclass it, C3 linearization rejects it
    appearing earlier (see ``test_base_before_mixin_raises_mro_error``).

    Before the fix the mixins inherited raw
    ``pydantic_settings.BaseSettings``; pydantic materialized a complete
    ``model_config`` (``env_file=None``) onto each of them, and a mixin
    listed before ``BaseAppSettings`` overwrote the whole config — so
    ``.env`` was silently ignored and ``DATABASE_URL`` fell back to the
    SQLite default.
    """

    def test_env_file_survives_mixins_before_base(self) -> None:
        """``model_config`` keeps the ``.env`` defaults with no re-declaration."""

        class Settings(ServerSettings, DatabaseSettings, BaseAppSettings):
            """Mixins ahead of ``BaseAppSettings`` — the historical trap order."""

        assert Settings.model_config.get("env_file") == ".env"
        assert Settings.model_config.get("extra") == "ignore"
        assert Settings.model_config.get("case_sensitive") is True

    def test_dotenv_loaded_when_mixins_precede_base(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A value set only in ``.env`` reaches a composed ``Settings``."""

        env = tmp_path / ".env"
        env.write_text("DATABASE_URL=postgresql+asyncpg://app:app@localhost:5432/app\n")
        monkeypatch.chdir(tmp_path)

        class Settings(ServerSettings, DatabaseSettings, BaseAppSettings):
            """Composed exactly as a real service would, ``.env`` present."""

        assert (
            Settings().DATABASE_URL == "postgresql+asyncpg://app:app@localhost:5432/app"
        )

    def test_base_before_mixin_raises_mro_error(self) -> None:
        """``BaseAppSettings`` ahead of a mixin is an invalid MRO.

        Since the mixins subclass ``BaseAppSettings``, C3 linearization
        forbids the base from preceding its subclass. Listing it before
        a mixin must fail at class-creation time, not silently compose.
        """
        with pytest.raises(TypeError, match="method resolution"):

            class Settings(BaseAppSettings, DatabaseSettings):
                """Base before the mixin — the ordering the docs forbid."""

    def test_mro_error_message_names_the_fix(self) -> None:
        """The ``TypeError`` states which base to move, and where.

        Python's own message (``Cannot create a consistent method
        resolution order (MRO) for bases ...``) never names the
        correction, and under the pydantic mypy plugin the same line
        also emits a misleading ``[metaclass]`` error.
        :class:`AppSettingsMeta` replaces it with an instruction.
        """
        with pytest.raises(TypeError) as excinfo:

            class Settings(BaseAppSettings, DatabaseSettings):
                """Base before the mixin."""

        message = str(excinfo.value)
        assert "BaseAppSettings must be the LAST base" in message
        assert "DatabaseSettings already subclasses it" in message
        assert "class Settings(DatabaseSettings, BaseAppSettings)" in message

    def test_base_between_mixins_raises(self) -> None:
        """``BaseAppSettings`` in the middle of the bases is rejected too.

        This is the shape that bit a real service: the base sat between
        mixins from the era when mixins extended raw ``BaseSettings``,
        where the ordering was only a silent ``model_config`` pitfall.
        """
        with pytest.raises(TypeError, match="BaseAppSettings must be the LAST base"):

            class Settings(DatabaseSettings, BaseAppSettings, RedisSettings):
                """Base between two mixins."""

    def test_base_last_composes_cleanly(self) -> None:
        """The documented ordering builds and keeps the canonical config."""

        class Settings(DatabaseSettings, RedisSettings, BaseAppSettings):
            """Base last — the only valid ordering."""

        assert Settings.model_config["env_file"] == ".env"
        assert Settings.model_config["case_sensitive"] is True

    def test_base_alone_is_allowed(self) -> None:
        """A ``Settings`` with no mixins still subclasses the base fine."""

        class Settings(BaseAppSettings):
            """No mixins — nothing to precede."""

        assert Settings.model_config["extra"] == "ignore"


class TestOpenPixSettings:
    """`OpenPixSettings` — the mixin OpenPix was missing.

    Every other credentialed integration ships one, so a service repeated the
    AppID field and the base-URL lookup by hand. What needs pinning here is not
    the two fields but the two decisions around them: the safe default, and the
    fact that settings must not drag the lazy integrations namespace along.
    """

    def test_the_default_environment_is_sandbox(self) -> None:
        """Pointing at production by accident charges real money."""
        settings = OpenPixSettings()

        assert settings.OPENPIX_ENVIRONMENT == "sandbox"

    def test_kwargs_carry_the_sandbox_url_and_the_raw_app_id(self) -> None:
        """The AppID goes in ``Authorization`` with no ``Bearer`` prefix.

        That is the detail the recipe needed an admonition for, and the reason
        this helper exists rather than leaving the header to the call site.
        """
        settings = OpenPixSettings(OPENPIX_APP_ID="abc123")

        assert settings.openpix_kwargs() == {
            "base_url": "https://api.woovi-sandbox.com",
            "default_headers": {"Authorization": "abc123"},
        }

    def test_production_resolves_the_production_host(self) -> None:
        """The other half of the switch."""
        settings = OpenPixSettings(
            OPENPIX_APP_ID="abc123", OPENPIX_ENVIRONMENT="production"
        )

        assert settings.openpix_kwargs()["base_url"] == "https://api.woovi.com"

    def test_an_unknown_environment_is_refused(self) -> None:
        """``"prod"`` is the plausible typo; failing at load beats at checkout."""
        with pytest.raises(ValidationError):
            OpenPixSettings(OPENPIX_ENVIRONMENT="prod")  # type: ignore[arg-type]

    def test_the_base_urls_come_from_the_enum_not_a_copy(self) -> None:
        """No second source of truth for the hosts.

        The field is a ``Literal`` so settings need not import the integrations
        namespace, which makes it tempting to paste the two URLs here. This
        fails if anyone does: the values have to keep matching the enum.
        """
        from tempest_fastapi_sdk.integrations.payment.openpix import (
            OpenPixEnvironmentEnum,
        )

        for environment in OpenPixEnvironmentEnum:
            settings = OpenPixSettings(
                OPENPIX_APP_ID="x",
                OPENPIX_ENVIRONMENT=environment.value,  # type: ignore[arg-type]
            )

            assert settings.openpix_kwargs()["base_url"] == environment.base_url

    def test_importing_the_settings_does_not_load_the_integration(self) -> None:
        """The reason the field is a ``Literal``.

        ``tempest_fastapi_sdk.integrations`` is lazy so ``import
        tempest_fastapi_sdk`` never pays for 373 generated names. A module-level
        import of ``OpenPixEnvironmentEnum`` in ``settings`` would undo that for
        every consumer, including the ones that never touch payments.
        """
        subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys\n"
                    "from tempest_fastapi_sdk.settings import OpenPixSettings\n"
                    "OpenPixSettings()\n"
                    "loaded = [m for m in sys.modules if 'integrations' in m]\n"
                    "assert loaded == [], loaded\n"
                ),
            ],
            check=True,
        )


class TestOAuthSettings:
    """`OAuthSettings` — credentials, and the URI that must not be typed twice.

    The redirect URI is the string most likely to be wrong: the provider
    compares it byte for byte and refuses **before** the consent screen, so a
    mismatch reads like a credential problem. Deriving it from the base URL,
    the router prefix and the provider key is the whole point of the mixin, so
    that derivation is what these tests pin.
    """

    def test_the_redirect_uri_is_derived_not_declared(self) -> None:
        settings = OAuthSettings(OAUTH_REDIRECT_BASE_URL="https://api.example.com")

        assert (
            settings.oauth_redirect_uri("google")
            == "https://api.example.com/auth/oauth/google/callback"
        )

    def test_a_trailing_slash_on_the_base_does_not_double_up(self) -> None:
        """A pasted base URL usually carries one; a doubled slash is a mismatch."""
        settings = OAuthSettings(OAUTH_REDIRECT_BASE_URL="https://api.example.com/")

        assert (
            settings.oauth_redirect_uri("github")
            == "https://api.example.com/auth/oauth/github/callback"
        )

    def test_a_custom_router_prefix_reaches_the_uri(self) -> None:
        """The prefix is a `make_auth_router` argument, so it can differ."""
        settings = OAuthSettings(OAUTH_REDIRECT_BASE_URL="https://api.example.com")

        assert (
            settings.oauth_redirect_uri("google", prefix="/api/auth")
            == "https://api.example.com/api/auth/oauth/google/callback"
        )

    def test_google_kwargs_are_exactly_what_the_client_takes(self) -> None:
        settings = OAuthSettings(
            OAUTH_REDIRECT_BASE_URL="https://api.example.com",
            OAUTH_GOOGLE_CLIENT_ID="the-id",
            OAUTH_GOOGLE_CLIENT_SECRET="the-secret",
        )

        assert settings.google_kwargs() == {
            "client_id": "the-id",
            "client_secret": "the-secret",
            "redirect_uri": "https://api.example.com/auth/oauth/google/callback",
            "extra_audiences": [],
        }

    def test_the_platform_client_ids_reach_the_client(self) -> None:
        """A mobile token carries the Android id, not the backend's.

        Without them in the splat, every native login would be refused
        by the token-in-hand endpoint as issued to another application.
        """
        settings = OAuthSettings(
            OAUTH_REDIRECT_BASE_URL="https://api.example.com",
            OAUTH_GOOGLE_CLIENT_ID="the-id",
            OAUTH_GOOGLE_CLIENT_SECRET="the-secret",
            OAUTH_GOOGLE_EXTRA_AUDIENCES=["android-id", "ios-id"],
        )

        client = GoogleOAuthClient(**settings.google_kwargs())

        assert client.extra_audiences == ("android-id", "ios-id")

    def test_github_kwargs_point_at_the_github_callback(self) -> None:
        settings = OAuthSettings(
            OAUTH_REDIRECT_BASE_URL="https://api.example.com",
            OAUTH_GITHUB_CLIENT_ID="the-id",
            OAUTH_GITHUB_CLIENT_SECRET="the-secret",
        )

        assert settings.github_kwargs() == {
            "client_id": "the-id",
            "client_secret": "the-secret",
            "redirect_uri": "https://api.example.com/auth/oauth/github/callback",
        }

    def test_the_kwargs_build_the_real_client(self) -> None:
        """The mapping is only worth having if the splat actually works."""
        settings = OAuthSettings(
            OAUTH_REDIRECT_BASE_URL="https://api.example.com",
            OAUTH_GOOGLE_CLIENT_ID="the-id",
            OAUTH_GOOGLE_CLIENT_SECRET="the-secret",
        )
        client = GoogleOAuthClient(**settings.google_kwargs())

        assert client.provider_name == "google"
        assert client.redirect_uri == settings.oauth_redirect_uri("google")


class TestLogRotationSettings:
    """Rotation is configurable through the environment, like every other knob.

    ``configure_logging`` has taken ``max_bytes`` / ``backup_count``
    since rotation landed, and ``LogSettings`` modelled neither — so the
    one knob that decides how much disk a long-lived host gives to logs
    was the one an operator could not set. Wiring the call by hand is
    where those two get left out: they are the newest arguments, and a
    missing one degrades to a default rather than to an error.
    """

    def test_defaults_match_the_logging_defaults(self) -> None:
        """A mixin default that drifts from the function's is a silent change."""
        settings = LogSettings()

        assert settings.LOG_MAX_BYTES == DEFAULT_LOG_MAX_BYTES
        assert settings.LOG_BACKUP_COUNT == DEFAULT_LOG_BACKUP_COUNT

    def test_zero_is_allowed_because_it_means_no_rotation(self) -> None:
        """A host with ``logrotate`` owns retention; the SDK must step aside."""
        settings = LogSettings(LOG_MAX_BYTES=0, LOG_BACKUP_COUNT=0)

        assert settings.LOG_MAX_BYTES == 0
        assert settings.LOG_BACKUP_COUNT == 0

    def test_negative_values_are_refused(self) -> None:
        """``maxBytes=-1`` is not "unlimited" to ``RotatingFileHandler``."""
        with pytest.raises(ValidationError):
            LogSettings(LOG_MAX_BYTES=-1)

    def test_kwargs_carry_every_field_configure_logging_reads(self) -> None:
        settings = LogSettings(
            LOG_LEVEL="DEBUG",
            LOG_JSON=False,
            LOG_DIR="/var/log/app",
            LOG_MAX_BYTES=5_000_000,
            LOG_BACKUP_COUNT=3,
            LOG_ROTATE_WHEN="midnight",
            LOG_ROTATE_INTERVAL=2,
            LOG_REDACT=True,
        )

        assert settings.logging_kwargs() == {
            "level": "DEBUG",
            "json_output": False,
            "log_dir": "/var/log/app",
            "max_bytes": 5_000_000,
            "backup_count": 3,
            "rotate_when": "midnight",
            "rotate_interval": 2,
            "redact": True,
        }

    def test_the_kwargs_actually_splat(self, tmp_path: Path) -> None:
        """The mapping is only worth having if the splat works.

        Asserted on the handler the call installed, not on the returned
        dictionary: a key the function does not accept would raise here
        and pass a shape comparison.
        """
        settings = LogSettings(
            LOG_DIR=str(tmp_path),
            LOG_MAX_BYTES=1_234_567,
            LOG_BACKUP_COUNT=2,
        )

        logger = configure_logging(
            logger_name="tempest.settings.rotation",
            **settings.logging_kwargs(),
        )

        rotating = [
            handler
            for handler in logger.handlers
            if isinstance(handler, RotatingFileHandler)
        ]
        assert rotating
        for handler in rotating:
            assert handler.maxBytes == 1_234_567
            assert handler.backupCount == 2

    def test_an_empty_log_dir_still_disables_file_output(
        self,
    ) -> None:
        """``LOG_DIR=""`` is the documented way to go stdout-only."""
        settings = LogSettings(LOG_DIR="")

        logger = configure_logging(
            logger_name="tempest.settings.nofiles",
            **settings.logging_kwargs(),
        )

        assert not [
            handler
            for handler in logger.handlers
            if isinstance(handler, logging.FileHandler)
        ]

    def test_log_redact_hangs_the_filter_on_every_handler(
        self,
        tmp_path: Path,
    ) -> None:
        """``LOG_REDACT=True`` reaches ``configure_logging(redact=...)``."""
        settings = LogSettings(LOG_DIR=str(tmp_path), LOG_REDACT=True)

        logger = configure_logging(
            logger_name="tempest.settings.redact",
            **settings.logging_kwargs(),
        )

        assert len(logger.handlers) == 7
        for handler in logger.handlers:
            assert any(isinstance(f, RedactionFilter) for f in handler.filters)

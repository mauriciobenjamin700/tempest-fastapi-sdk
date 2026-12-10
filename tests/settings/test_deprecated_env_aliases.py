"""Tests for consumer ``DEPRECATED_ENV_ALIASES``, converters and strict mode."""

from __future__ import annotations

import io
import json
import logging
import os
import warnings
from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar
from urllib.parse import quote

import pytest
from pydantic import Field, SecretStr
from pydantic_settings import EnvSettingsSource, SettingsConfigDict, SettingsError

from tempest_fastapi_sdk.core import configure_logging
from tempest_fastapi_sdk.core.deprecation import TempestDeprecationWarning
from tempest_fastapi_sdk.settings import (
    ENV_ALIASES_STRICT_VAR,
    BaseAppSettings,
    DeprecatedEnvAliasesSettingsSource,
    EnvAliasConverter,
    EnvironmentSettings,
    JWTSettings,
    RedisSettings,
    StorageSettings,
    reject_conflicting_env_aliases,
)
from tempest_fastapi_sdk.settings.env_aliases import sdk_declared_env_aliases


def _expire_days_to_seconds(env: Mapping[str, str]) -> str | None:
    """Convert ``ACCESS_TOKEN_EXPIRE_DAYS`` into ``JWT_ACCESS_TTL_SECONDS``.

    Args:
        env (Mapping[str, str]): Merged environment variables.

    Returns:
        str | None: Seconds as a string, or ``None`` when unset.
    """
    raw_days: str | None = env.get("ACCESS_TOKEN_EXPIRE_DAYS")
    if raw_days is None:
        return None
    return str(int(raw_days) * 86_400)


def _redis_parts_to_url(env: Mapping[str, str]) -> str | None:
    """Assemble ``REDIS_URL`` from legacy host/port/db/password variables.

    Args:
        env (Mapping[str, str]): Merged environment variables.

    Returns:
        str | None: ``redis://...`` URL with URL-escaped password, or
        ``None`` when none of the legacy variables are set.
    """
    keys: tuple[str, ...] = (
        "REDIS_HOST",
        "REDIS_PORT",
        "REDIS_DB",
        "REDIS_PASSWORD",
    )
    if not any(key in env for key in keys):
        return None
    host: str = env.get("REDIS_HOST", "localhost")
    port: str = env.get("REDIS_PORT", "6379")
    db: str = env.get("REDIS_DB", "0")
    password: str | None = env.get("REDIS_PASSWORD")
    escaped_password: str = quote(password, safe="") if password else ""
    auth: str = f":{escaped_password}@" if escaped_password else ""
    return f"redis://{auth}{host}:{port}/{db}"


class LegacyStorageSettings(StorageSettings):
    """Stand-in for an SDK mixin that declares env aliases.

    ``StorageSettings`` read the ``MINIO_*`` names as fallbacks through 0.x
    and dropped them in 1.0.0, so no SDK mixin declares an alias today. The
    machinery stays for the next rename; this class re-declares the old
    pairs (an alias overrides the ``REMOVED_ENV_VARS`` entry that refuses
    it since 1.0.0) and is moved into an SDK module below, which is how
    :func:`sdk_declared_env_aliases` tells an SDK alias from a consumer's.
    """

    DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
        "MINIO_ENDPOINT": "STORAGE_ENDPOINT",
        "MINIO_ACCESS_KEY": "STORAGE_ACCESS_KEY",
    }


LegacyStorageSettings.__module__ = "tempest_fastapi_sdk.settings.mixins._legacy"


@pytest.fixture(autouse=True)
def clean_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run every test in an isolated directory with relevant env vars cleared.

    Args:
        tmp_path (Path): Per-test working directory.
        monkeypatch (pytest.MonkeyPatch): Environment patcher.

    Returns:
        Path: The isolated working directory.
    """
    monkeypatch.chdir(tmp_path)
    prefixes: tuple[str, ...] = (
        "ACCESS_TOKEN_",
        "ALLOWED_",
        "APP_",
        "ENV",
        "JWT_",
        "LEGACY_",
        "MINIO_",
        "OLD_",
        "REDIS_",
        "SERVICE_",
        "STORAGE_",
    )
    for name in list(os.environ):
        if name.startswith(prefixes):
            monkeypatch.delenv(name, raising=False)
    return tmp_path


class TestConsumerOneToOneAliases:
    def test_reads_old_env_var_from_process_environment(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        class AppSettings(BaseAppSettings):
            """Consumer settings with 1:1 renames."""

            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "LEGACY_PORT": "SERVICE_PORT",
                "LEGACY_DEBUG": "SERVICE_DEBUG",
                "LEGACY_API_KEY": "SERVICE_API_KEY",
                "ALLOWED_HOSTS": "SERVICE_HOSTS",
            }

            SERVICE_PORT: int = 8000
            SERVICE_DEBUG: bool = False
            SERVICE_API_KEY: SecretStr = SecretStr("default")
            SERVICE_HOSTS: list[str] = Field(default_factory=list)

        monkeypatch.setenv("LEGACY_PORT", "9090")
        monkeypatch.setenv("LEGACY_DEBUG", "true")
        monkeypatch.setenv("LEGACY_API_KEY", "super-secret-key-value")
        monkeypatch.setenv(
            "ALLOWED_HOSTS",
            json.dumps(["a.example.com", "b.example.com"]),
        )

        with (
            caplog.at_level(logging.WARNING, logger="tempest_fastapi_sdk.settings"),
            pytest.warns(DeprecationWarning) as recorded,
        ):
            settings = AppSettings()

        assert settings.SERVICE_PORT == 9090
        assert settings.SERVICE_DEBUG is True
        assert settings.SERVICE_API_KEY.get_secret_value() == "super-secret-key-value"
        assert settings.SERVICE_HOSTS == ["a.example.com", "b.example.com"]

        assert len(recorded) == 4
        assert all(w.filename == __file__ for w in recorded)
        warning_text: str = "\n".join(str(w.message) for w in recorded)
        assert "LEGACY_PORT" in warning_text
        assert "SERVICE_PORT" in warning_text
        assert "super-secret-key-value" not in warning_text

        records = [
            r
            for r in caplog.records
            if getattr(r, "event", "") == "deprecated_env_alias"
        ]
        assert len(records) == 4
        pairs = {
            (getattr(r, "deprecated_env", ""), getattr(r, "canonical_env", ""))
            for r in records
        }
        assert pairs == {
            ("LEGACY_PORT", "SERVICE_PORT"),
            ("LEGACY_DEBUG", "SERVICE_DEBUG"),
            ("LEGACY_API_KEY", "SERVICE_API_KEY"),
            ("ALLOWED_HOSTS", "SERVICE_HOSTS"),
        }
        assert "super-secret-key-value" not in caplog.text

    def test_reads_old_env_var_from_dotenv(self, clean_env: Path) -> None:
        class AppSettings(BaseAppSettings):
            """Consumer settings reading legacy name from ``.env``."""

            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "LEGACY_NAME": "SERVICE_NAME",
            }
            SERVICE_NAME: str = "default"

        (clean_env / ".env").write_text("LEGACY_NAME=from-dotenv\n", encoding="utf-8")

        with pytest.warns(DeprecationWarning, match="LEGACY_NAME.*SERVICE_NAME"):
            settings = AppSettings()

        assert settings.SERVICE_NAME == "from-dotenv"

    def test_process_env_wins_over_dotenv_for_same_old_alias(
        self,
        clean_env: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class AppSettings(BaseAppSettings):
            """Consumer settings testing env precedence over ``.env``."""

            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "LEGACY_NAME": "SERVICE_NAME",
            }
            SERVICE_NAME: str = "default"

        (clean_env / ".env").write_text("LEGACY_NAME=from-dotenv\n", encoding="utf-8")
        monkeypatch.setenv("LEGACY_NAME", "from-process-env")

        with pytest.warns(DeprecationWarning):
            settings = AppSettings()

        assert settings.SERVICE_NAME == "from-process-env"

    def test_init_kwarg_wins_without_deprecation_warning(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class AppSettings(BaseAppSettings):
            """Consumer settings where init kwargs override legacy env."""

            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "LEGACY_NAME": "SERVICE_NAME",
            }
            SERVICE_NAME: str = "default"

        monkeypatch.setenv("LEGACY_NAME", "from-env")

        with warnings.catch_warnings():
            warnings.simplefilter("error")
            settings = AppSettings(SERVICE_NAME="from-init")

        assert settings.SERVICE_NAME == "from-init"

    def test_canonical_and_old_with_same_value_emit_no_warning(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class AppSettings(BaseAppSettings):
            """Consumer settings during migration window."""

            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "LEGACY_NAME": "SERVICE_NAME",
            }
            SERVICE_NAME: str = "default"

        monkeypatch.setenv("LEGACY_NAME", "same")
        monkeypatch.setenv("SERVICE_NAME", "same")

        with warnings.catch_warnings():
            warnings.simplefilter("error")
            settings = AppSettings()

        assert settings.SERVICE_NAME == "same"

    def test_conflict_across_env_and_dotenv_refuses_without_leaking_values(
        self,
        clean_env: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class AppSettings(BaseAppSettings):
            """Consumer settings catching cross-source conflict."""

            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "LEGACY_TOKEN": "SERVICE_TOKEN",
            }
            SERVICE_TOKEN: str = "default"

        (clean_env / ".env").write_text(
            "LEGACY_TOKEN=old-secret-token\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("SERVICE_TOKEN", "new-secret-token")

        with pytest.raises(SettingsError) as caught:
            AppSettings()

        message: str = str(caught.value)
        assert "SERVICE_TOKEN and LEGACY_TOKEN" in message
        assert "old-secret-token" not in message
        assert "new-secret-token" not in message

    def test_multiple_old_aliases_for_same_field_conflict_when_values_differ(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class AppSettings(BaseAppSettings):
            """Two old names targeting one canonical field."""

            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "OLD_A": "SERVICE_HOST",
                "OLD_B": "SERVICE_HOST",
            }
            SERVICE_HOST: str = "127.0.0.1"

        monkeypatch.setenv("OLD_A", "10.0.0.1")
        monkeypatch.setenv("OLD_B", "10.0.0.2")

        with pytest.raises(SettingsError) as caught:
            AppSettings()

        message: str = str(caught.value)
        assert "OLD_A" in message
        assert "OLD_B" in message
        assert "10.0.0.1" not in message
        assert "10.0.0.2" not in message

    def test_mro_merges_sdk_mixin_and_consumer_aliases(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class AppSettings(LegacyStorageSettings, BaseAppSettings):
            """Composes ``LegacyStorageSettings`` and declares its own aliases."""

            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "LEGACY_NAME": "SERVICE_NAME",
            }
            SERVICE_NAME: str = "default"

        monkeypatch.setenv("MINIO_ENDPOINT", "minio.internal:9000")
        monkeypatch.setenv("LEGACY_NAME", "billing")

        with pytest.warns(DeprecationWarning) as recorded:
            settings = AppSettings()

        assert settings.STORAGE_ENDPOINT == "minio.internal:9000"
        assert settings.SERVICE_NAME == "billing"
        assert len(recorded) == 2

    def test_environment_settings_test_mode_ignores_dotenv_aliases(
        self,
        clean_env: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class AppSettings(EnvironmentSettings, LegacyStorageSettings, BaseAppSettings):
            """Service composing ``EnvironmentSettings`` and storage aliases."""

            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "LEGACY_NAME": "SERVICE_NAME",
            }
            SERVICE_NAME: str = "default"

        (clean_env / ".env").write_text(
            "MINIO_ENDPOINT=dev-minio:9000\nLEGACY_NAME=dev-name\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("ENV", "test")

        with warnings.catch_warnings():
            warnings.simplefilter("error")
            settings = AppSettings()

        assert settings.STORAGE_ENDPOINT == "localhost:9000"
        assert settings.SERVICE_NAME == "default"

        monkeypatch.setenv("LEGACY_NAME", "test-name")
        with pytest.warns(DeprecationWarning, match="LEGACY_NAME.*SERVICE_NAME"):
            settings_from_env = AppSettings()
        assert settings_from_env.SERVICE_NAME == "test-name"

    def test_structured_json_boot_log_contains_old_and_new_names(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class AppSettings(BaseAppSettings):
            """Consumer settings verifying JSON boot log shape."""

            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "LEGACY_SECRET": "SERVICE_SECRET",
            }
            SERVICE_SECRET: str = "default"

        monkeypatch.setenv("LEGACY_SECRET", "top-secret-value")

        buffer = io.StringIO()
        root_logger = configure_logging(
            level="WARNING",
            json_output=True,
            file_output=False,
        )
        stream_handler = logging.StreamHandler(buffer)
        stream_handler.setFormatter(root_logger.handlers[0].formatter)
        settings_logger = logging.getLogger("tempest_fastapi_sdk.settings")
        settings_logger.addHandler(stream_handler)
        try:
            with pytest.warns(DeprecationWarning):
                AppSettings()
        finally:
            settings_logger.removeHandler(stream_handler)

        lines = [line for line in buffer.getvalue().splitlines() if line.strip()]
        assert len(lines) == 1
        payload: dict[str, object] = json.loads(lines[0])
        assert payload["event"] == "deprecated_env_alias"
        assert payload["deprecated_env"] == "LEGACY_SECRET"
        assert payload["canonical_env"] == "SERVICE_SECRET"
        assert "top-secret-value" not in buffer.getvalue()

    def test_env_prefix_and_case_insensitive_aliases(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class PrefixedSettings(BaseAppSettings):
            """Settings using ``env_prefix``."""

            model_config = SettingsConfigDict(env_prefix="APP_")
            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "OLD_NAME": "APP_NAME",
            }
            NAME: str = "default"

        monkeypatch.setenv("OLD_NAME", "prefixed-val")
        with pytest.warns(DeprecationWarning, match="OLD_NAME.*APP_NAME"):
            assert PrefixedSettings().NAME == "prefixed-val"

        class LooseSettings(BaseAppSettings):
            """Settings with ``case_sensitive=False``."""

            model_config = SettingsConfigDict(case_sensitive=False)
            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "OLD_NAME": "SERVICE_NAME",
            }
            SERVICE_NAME: str = "default"

        monkeypatch.setenv("old_name", "case-folded")
        with pytest.warns(DeprecationWarning):
            assert LooseSettings().SERVICE_NAME == "case-folded"

    def test_unknown_canonical_target_is_ignored_safely(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class AppSettings(BaseAppSettings):
            """Declares an alias for a field not present on this model."""

            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "LEGACY_UNUSED": "NONEXISTENT_FIELD",
            }
            SERVICE_NAME: str = "ok"

        monkeypatch.setenv("LEGACY_UNUSED", "value")
        settings = AppSettings()
        assert settings.SERVICE_NAME == "ok"


class TestDeprecatedEnvConverters:
    def test_access_token_expire_days_converts_to_jwt_access_ttl_seconds(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        class AppSettings(JWTSettings, BaseAppSettings):
            """Migrates ``ACCESS_TOKEN_EXPIRE_DAYS`` to ``JWT_ACCESS_TTL_SECONDS``."""

            DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {
                "JWT_ACCESS_TTL_SECONDS": _expire_days_to_seconds,
            }

        monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_DAYS", "7")

        with (
            caplog.at_level(logging.WARNING, logger="tempest_fastapi_sdk.settings"),
            pytest.warns(
                DeprecationWarning,
                match="ACCESS_TOKEN_EXPIRE_DAYS.*JWT_ACCESS_TTL_SECONDS",
            ) as recorded,
        ):
            settings = AppSettings()

        assert settings.JWT_ACCESS_TTL_SECONDS == 604_800
        assert recorded[0].filename == __file__

        records = [
            r
            for r in caplog.records
            if getattr(r, "event", "") == "deprecated_env_converter"
        ]
        assert len(records) == 1
        assert getattr(records[0], "deprecated_env", "") == "ACCESS_TOKEN_EXPIRE_DAYS"
        assert getattr(records[0], "canonical_env", "") == "JWT_ACCESS_TTL_SECONDS"

    def test_redis_parts_convert_to_url_with_escaped_password(
        self,
        clean_env: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        class AppSettings(RedisSettings, BaseAppSettings):
            """Migrates ``REDIS_HOST``/``PORT``/``DB``/``PASSWORD`` to ``REDIS_URL``."""

            DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {
                "REDIS_URL": _redis_parts_to_url,
            }

        secret_password: str = "p@ss/w:o?r#d%1"
        (clean_env / ".env").write_text(
            f"REDIS_HOST=dotenv-redis\n"
            f"REDIS_PORT=6380\n"
            f"REDIS_DB=2\n"
            f"REDIS_PASSWORD={secret_password}\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("REDIS_HOST", "redis.internal")

        with (
            caplog.at_level(logging.WARNING, logger="tempest_fastapi_sdk.settings"),
            pytest.warns(DeprecationWarning) as recorded,
        ):
            settings = AppSettings()

        assert (
            settings.REDIS_URL
            == "redis://:p%40ss%2Fw%3Ao%3Fr%23d%251@redis.internal:6380/2"
        )
        warning_text: str = str(recorded[0].message)
        assert "REDIS_HOST" in warning_text
        assert "REDIS_PASSWORD" in warning_text
        assert "REDIS_URL" in warning_text
        assert secret_password not in warning_text
        assert "p%40ss" not in warning_text
        assert secret_password not in caplog.text
        assert "p%40ss" not in caplog.text

    def test_converter_returning_none_keeps_default_without_warning(self) -> None:
        class AppSettings(RedisSettings, BaseAppSettings):
            """Converter returns ``None`` when legacy variables are absent."""

            DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {
                "REDIS_URL": _redis_parts_to_url,
            }

        with warnings.catch_warnings():
            warnings.simplefilter("error")
            settings = AppSettings()

        assert settings.REDIS_URL == "redis://localhost:6379/0"

    def test_converter_conflict_with_canonical_refuses_without_leaking_values(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class AppSettings(JWTSettings, RedisSettings, BaseAppSettings):
            """Detects conflict between canonical var and converter output."""

            DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {
                "JWT_ACCESS_TTL_SECONDS": _expire_days_to_seconds,
                "REDIS_URL": _redis_parts_to_url,
            }

        monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_DAYS", "7")
        monkeypatch.setenv("JWT_ACCESS_TTL_SECONDS", "3600")
        monkeypatch.setenv("REDIS_HOST", "legacy-redis")
        monkeypatch.setenv("REDIS_PASSWORD", "s3cr3t-pwd")
        monkeypatch.setenv("REDIS_URL", "redis://new-redis:6379/0")

        with pytest.raises(SettingsError) as caught:
            AppSettings()

        message: str = str(caught.value)
        assert "JWT_ACCESS_TTL_SECONDS" in message
        assert "ACCESS_TOKEN_EXPIRE_DAYS" in message
        assert "REDIS_URL" in message
        assert "s3cr3t-pwd" not in message
        assert "604800" not in message

        with pytest.raises(SettingsError):
            reject_conflicting_env_aliases(
                AppSettings,
                (EnvSettingsSource(AppSettings),),
            )

    def test_converter_matching_canonical_value_is_accepted(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class AppSettings(JWTSettings, BaseAppSettings):
            """Accepts matching canonical and converted values during rollout."""

            DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {
                "JWT_ACCESS_TTL_SECONDS": _expire_days_to_seconds,
            }

        monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_DAYS", "7")
        monkeypatch.setenv("JWT_ACCESS_TTL_SECONDS", "604800")

        with warnings.catch_warnings():
            warnings.simplefilter("error")
            settings = AppSettings()

        assert settings.JWT_ACCESS_TTL_SECONDS == 604_800

    def test_converter_exception_raises_settings_error_without_value(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class AppSettings(JWTSettings, BaseAppSettings):
            """Wraps converter failures into ``SettingsError``."""

            DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {
                "JWT_ACCESS_TTL_SECONDS": _expire_days_to_seconds,
            }

        monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_DAYS", "not-a-number-secret")

        with pytest.raises(SettingsError) as caught:
            AppSettings()

        message: str = str(caught.value)
        assert "JWT_ACCESS_TTL_SECONDS" in message
        assert "ValueError" in message
        assert "not-a-number-secret" not in message

    def test_converter_receives_read_only_mapping(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def _mutating(env: Mapping[str, str]) -> str | None:
            if "LEGACY_FLAG" not in env:
                return None
            env["MUTATED"] = "1"  # type: ignore[index]
            return "yes"

        class AppSettings(BaseAppSettings):
            """Verifies converter cannot mutate the shared env mapping."""

            DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {
                "SERVICE_FLAG": _mutating,
            }
            SERVICE_FLAG: str = "no"

        monkeypatch.setenv("LEGACY_FLAG", "1")
        with pytest.raises(SettingsError, match="TypeError"):
            AppSettings()

    def test_mro_merges_converters_across_bases(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class LegacyJWTMixin(JWTSettings):
            """Mixin declaring JWT TTL converter."""

            DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {
                "JWT_ACCESS_TTL_SECONDS": _expire_days_to_seconds,
            }

        class AppSettings(LegacyJWTMixin, RedisSettings, BaseAppSettings):
            """Child adding a Redis converter on top of parent mixin."""

            DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {
                "REDIS_URL": _redis_parts_to_url,
            }

        monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_DAYS", "2")
        monkeypatch.setenv("REDIS_HOST", "cache.internal")

        with pytest.warns(DeprecationWarning) as recorded:
            settings = AppSettings()

        assert settings.JWT_ACCESS_TTL_SECONDS == 172_800
        assert settings.REDIS_URL == "redis://cache.internal:6379/0"
        assert len(recorded) == 2

    def test_converter_works_with_case_insensitive_settings(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class LooseRedisSettings(RedisSettings):
            """Case-insensitive settings with converter."""

            model_config = SettingsConfigDict(case_sensitive=False)
            DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {
                "REDIS_URL": _redis_parts_to_url,
            }

        monkeypatch.setenv("redis_host", "cache.local")
        monkeypatch.setenv("redis_port", "6381")

        with pytest.warns(DeprecationWarning):
            settings = LooseRedisSettings()

        assert settings.REDIS_URL == "redis://cache.local:6381/0"


class TestStrictMode:
    @pytest.mark.parametrize(
        "truthy",
        ["1", "true", "TRUE", "True", "yes", "YES", "on", "ON", "t", "y", " true "],
    )
    def test_strict_mode_fails_with_migration_table(
        self,
        monkeypatch: pytest.MonkeyPatch,
        truthy: str,
    ) -> None:
        class AppSettings(
            JWTSettings, RedisSettings, LegacyStorageSettings, BaseAppSettings
        ):
            """Combined 1:1 aliases and converters under strict mode."""

            DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {
                "JWT_ACCESS_TTL_SECONDS": _expire_days_to_seconds,
                "REDIS_URL": _redis_parts_to_url,
            }

        monkeypatch.setenv(ENV_ALIASES_STRICT_VAR, truthy)
        monkeypatch.setenv("MINIO_ENDPOINT", "minio.internal:9000")
        monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_DAYS", "7")
        monkeypatch.setenv("REDIS_HOST", "redis.internal")
        monkeypatch.setenv("REDIS_PASSWORD", "super-secret-redis-pwd")

        with pytest.raises(SettingsError) as caught:
            AppSettings()

        message: str = str(caught.value)
        assert "ENV_ALIASES_STRICT" in message
        assert "MINIO_ENDPOINT -> STORAGE_ENDPOINT" in message
        assert "ACCESS_TOKEN_EXPIRE_DAYS -> JWT_ACCESS_TTL_SECONDS" in message
        assert "REDIS_HOST, REDIS_PASSWORD -> REDIS_URL" in message
        assert "super-secret-redis-pwd" not in message
        assert "minio.internal:9000" not in message

    @pytest.mark.parametrize("falsy", ["0", "false", "FALSE", "no", "off", ""])
    def test_strict_mode_falsy_allows_deprecated_aliases(
        self,
        monkeypatch: pytest.MonkeyPatch,
        falsy: str,
    ) -> None:
        monkeypatch.setenv(ENV_ALIASES_STRICT_VAR, falsy)
        monkeypatch.setenv("MINIO_ENDPOINT", "minio.internal:9000")

        with pytest.warns(DeprecationWarning):
            settings = LegacyStorageSettings()

        assert settings.STORAGE_ENDPOINT == "minio.internal:9000"

    def test_strict_mode_catches_deprecated_var_even_when_canonical_matches(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv(ENV_ALIASES_STRICT_VAR, "true")
        monkeypatch.setenv("MINIO_ENDPOINT", "s3.amazonaws.com")
        monkeypatch.setenv("STORAGE_ENDPOINT", "s3.amazonaws.com")

        with pytest.raises(
            SettingsError,
            match="MINIO_ENDPOINT -> STORAGE_ENDPOINT",
        ):
            LegacyStorageSettings()

    def test_strict_mode_passes_when_only_canonical_vars_are_set(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class AppSettings(
            JWTSettings, RedisSettings, LegacyStorageSettings, BaseAppSettings
        ):
            """Clean canonical deployment passes strict mode."""

            DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {
                "JWT_ACCESS_TTL_SECONDS": _expire_days_to_seconds,
                "REDIS_URL": _redis_parts_to_url,
            }

        monkeypatch.setenv(ENV_ALIASES_STRICT_VAR, "true")
        monkeypatch.setenv("STORAGE_ENDPOINT", "s3.amazonaws.com")
        monkeypatch.setenv("JWT_ACCESS_TTL_SECONDS", "604800")
        monkeypatch.setenv("REDIS_URL", "redis://redis.internal:6379/0")

        with warnings.catch_warnings():
            warnings.simplefilter("error")
            settings = AppSettings()

        assert settings.STORAGE_ENDPOINT == "s3.amazonaws.com"
        assert settings.JWT_ACCESS_TTL_SECONDS == 604_800
        assert settings.REDIS_URL == "redis://redis.internal:6379/0"

    def test_strict_mode_read_from_dotenv_and_overridden_by_process_env(
        self,
        clean_env: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (clean_env / ".env").write_text(
            "ENV_ALIASES_STRICT=true\nMINIO_ENDPOINT=minio:9000\n",
            encoding="utf-8",
        )
        with pytest.raises(SettingsError, match="MINIO_ENDPOINT -> STORAGE_ENDPOINT"):
            LegacyStorageSettings()

        monkeypatch.setenv(ENV_ALIASES_STRICT_VAR, "false")
        with pytest.warns(DeprecationWarning):
            settings = LegacyStorageSettings()
        assert settings.STORAGE_ENDPOINT == "minio:9000"

    def test_source_direct_get_field_value_returns_resolved_alias(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("MINIO_ENDPOINT", "minio.internal:9000")
        env_source = EnvSettingsSource(LegacyStorageSettings)
        alias_source = DeprecatedEnvAliasesSettingsSource(
            LegacyStorageSettings,
            (env_source,),
        )
        value, key, is_complex = alias_source.get_field_value(
            LegacyStorageSettings.model_fields["STORAGE_ENDPOINT"],
            "STORAGE_ENDPOINT",
        )
        assert value == "minio.internal:9000"
        assert key == "STORAGE_ENDPOINT"
        assert is_complex is False


class TestWarningCategory:
    def test_sdk_alias_warns_with_the_sdk_category_and_the_removal(
        self, clean_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class AppSettings(LegacyStorageSettings, BaseAppSettings):
            """Consumer settings inheriting the SDK's ``MINIO_*`` aliases."""

        monkeypatch.setenv("MINIO_ENDPOINT", "localhost:9000")

        with pytest.warns(TempestDeprecationWarning, match="removed in 1.0.0") as rec:
            settings = AppSettings()

        assert settings.STORAGE_ENDPOINT == "localhost:9000"
        assert "STORAGE_ENDPOINT" in str(rec[0].message)

    def test_consumer_alias_keeps_the_plain_category(self, clean_env: Path) -> None:
        class AppSettings(BaseAppSettings):
            """Consumer settings declaring its own alias."""

            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "LEGACY_NAME": "SERVICE_NAME",
            }
            SERVICE_NAME: str = "default"

        os.environ["LEGACY_NAME"] = "legacy"
        try:
            with warnings.catch_warnings(record=True) as rec:
                warnings.simplefilter("always")
                AppSettings()
        finally:
            del os.environ["LEGACY_NAME"]

        categories = [item.category for item in rec]
        assert DeprecationWarning in categories
        assert TempestDeprecationWarning not in categories

    def test_consumer_redeclaring_an_sdk_alias_takes_it_over(self) -> None:
        class AppSettings(LegacyStorageSettings, BaseAppSettings):
            """Consumer settings redeclaring an SDK alias as its own."""

            DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
                "MINIO_ENDPOINT": "STORAGE_ENDPOINT",
            }

        owned = sdk_declared_env_aliases(AppSettings)
        assert "MINIO_ENDPOINT" not in owned
        assert "MINIO_ACCESS_KEY" in owned


class TestRemovedEnvVars:
    def test_storage_settings_refuses_a_minio_name(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """1.0.0 dropped the ``MINIO_*`` fallbacks; setting one refuses the boot."""
        monkeypatch.setenv("MINIO_ENDPOINT", "minio.internal:9000")
        monkeypatch.setenv("MINIO_SECRET_KEY", "old-secret-value")

        with pytest.raises(SettingsError) as caught:
            StorageSettings()

        message = str(caught.value)
        assert "MINIO_ENDPOINT -> STORAGE_ENDPOINT" in message
        assert "MINIO_SECRET_KEY -> STORAGE_SECRET_KEY" in message
        assert "minio.internal" not in message
        assert "old-secret-value" not in message
        assert sdk_declared_env_aliases(StorageSettings) == frozenset()

    def test_a_removed_name_in_the_dotenv_file_is_refused(
        self, clean_env: Path
    ) -> None:
        (clean_env / ".env").write_text("MINIO_REGION=sa-east-1\n", encoding="utf-8")

        with pytest.raises(SettingsError, match="MINIO_REGION -> STORAGE_REGION"):
            StorageSettings()

    def test_a_consumer_declares_its_own(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class AppSettings(BaseAppSettings):
            """Consumer settings that stopped reading ``LEGACY_NAME``."""

            REMOVED_ENV_VARS: ClassVar[Mapping[str, str]] = {
                "LEGACY_NAME": "SERVICE_NAME",
            }
            SERVICE_NAME: str = "default"

        assert AppSettings().SERVICE_NAME == "default"
        monkeypatch.setenv("LEGACY_NAME", "billing")
        with pytest.raises(SettingsError, match="LEGACY_NAME -> SERVICE_NAME"):
            AppSettings()

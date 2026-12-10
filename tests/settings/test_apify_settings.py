"""Tests for :class:`tempest_fastapi_sdk.settings.ApifySettings`."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tempest_fastapi_sdk.exceptions import ApifyRequestException
from tempest_fastapi_sdk.integrations.scraping.apify import (
    APIFY_BASE_URL,
    apify_http_client,
)
from tempest_fastapi_sdk.settings import (
    ApifyHttpKwargs,
    ApifySettings,
    BaseAppSettings,
    EnvironmentSettings,
    RevenueCatSettings,
)


class _AppSettings(EnvironmentSettings, ApifySettings, BaseAppSettings):
    """Test settings combining environment checks and Apify settings."""


class _MultiIntegrationSettings(
    EnvironmentSettings,
    ApifySettings,
    RevenueCatSettings,
    BaseAppSettings,
):
    """Test settings combining multiple integration mixins."""


class TestApifySettings:
    """Validate defaults, env loading, kwargs splat and production guards."""

    def test_defaults_and_top_level_exports(self) -> None:
        settings = ApifySettings(_env_file=None)  # type: ignore[call-arg]

        assert settings.APIFY_ENABLED is True
        assert settings.APIFY_API_TOKEN.get_secret_value() == ""
        assert settings.APIFY_BASE_URL == APIFY_BASE_URL
        assert settings.APIFY_TIMEOUT == 120.0
        assert settings.disabled_integrations() == []
        assert ApifyRequestException.code == "APIFY_REQUEST_FAILED"
        assert ApifyHttpKwargs.__required_keys__ == frozenset(
            {"api_token", "base_url", "timeout"}
        )

    def test_reads_environment_variables(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("APIFY_ENABLED", "false")
        monkeypatch.setenv("APIFY_API_TOKEN", "apify_api_env_secret")
        monkeypatch.setenv("APIFY_BASE_URL", "https://proxy.example.com/v2")
        monkeypatch.setenv("APIFY_TIMEOUT", "45.5")

        settings = ApifySettings(_env_file=None)  # type: ignore[call-arg]

        assert settings.APIFY_ENABLED is False
        assert settings.APIFY_API_TOKEN.get_secret_value() == "apify_api_env_secret"
        assert settings.APIFY_BASE_URL == "https://proxy.example.com/v2"
        assert settings.APIFY_TIMEOUT == 45.5
        assert settings.disabled_integrations() == ["apify"]

    def test_rejects_non_positive_timeout(self) -> None:
        with pytest.raises(ValidationError):
            ApifySettings(APIFY_TIMEOUT=0.0, _env_file=None)  # type: ignore[call-arg]

    def test_apify_http_kwargs_splats_into_factory(self) -> None:
        settings = ApifySettings(
            APIFY_API_TOKEN="apify_api_token_123",
            APIFY_BASE_URL="https://api.apify.com/v2",
            APIFY_TIMEOUT=90.0,
            _env_file=None,  # type: ignore[call-arg]
        )

        kwargs: ApifyHttpKwargs = settings.apify_http_kwargs()
        assert kwargs == {
            "api_token": "apify_api_token_123",
            "base_url": "https://api.apify.com/v2",
            "timeout": 90.0,
        }

        http = apify_http_client(**kwargs)
        assert http.base_url == "https://api.apify.com/v2"
        assert http.timeout == 90.0

    def test_production_refuses_empty_token_when_enabled(self) -> None:
        with pytest.raises(ValidationError) as exc_info:
            _AppSettings(
                ENV="production",
                APIFY_ENABLED=True,
                APIFY_API_TOKEN="",
                _env_file=None,  # type: ignore[call-arg]
            )

        assert "APIFY_API_TOKEN" in str(exc_info.value)

    def test_production_allows_empty_token_when_disabled(self) -> None:
        settings = _AppSettings(
            ENV="production",
            APIFY_ENABLED=False,
            APIFY_API_TOKEN="",
            _env_file=None,  # type: ignore[call-arg]
        )

        assert settings.production_violations() == []
        assert settings.disabled_integrations() == ["apify"]

    def test_production_accepts_configured_token(self) -> None:
        settings = _AppSettings(
            ENV="production",
            APIFY_ENABLED=True,
            APIFY_API_TOKEN="apify_api_live_token",
            _env_file=None,  # type: ignore[call-arg]
        )

        assert settings.production_violations() == []
        assert settings.disabled_integrations() == []

    def test_cooperative_disabled_integrations_and_violations(self) -> None:
        settings = _MultiIntegrationSettings(
            ENV="development",
            APIFY_ENABLED=False,
            REVENUECAT_ENABLED=False,
            _env_file=None,  # type: ignore[call-arg]
        )

        assert set(settings.disabled_integrations()) == {"apify", "revenuecat"}
        assert settings.production_violations() == []

        enabled_dev = _MultiIntegrationSettings(
            ENV="development",
            APIFY_ENABLED=True,
            REVENUECAT_ENABLED=True,
            _env_file=None,  # type: ignore[call-arg]
        )
        violations = enabled_dev.production_violations()
        assert any("APIFY_API_TOKEN" in item for item in violations)
        assert any("REVENUECAT_WEBHOOK_SECRET" in item for item in violations)

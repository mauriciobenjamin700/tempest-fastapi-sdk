"""Unit tests for LinkedInSettings, kwargs mappers and production guards."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tempest_fastapi_sdk.integrations.social.linkedin import (
    LINKEDIN_API_VERSION,
    LinkedInOAuthClient,
    linkedin_http_client,
)
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvironmentSettings,
    LinkedInSettings,
)


class _AppSettings(EnvironmentSettings, LinkedInSettings, BaseAppSettings):
    """Composed settings fixture combining environment guard and LinkedIn."""


def test_linkedin_settings_defaults() -> None:
    """Default values stay safe for development and match integration constants."""
    settings = LinkedInSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.LINKEDIN_ENABLED is True
    assert settings.LINKEDIN_CLIENT_ID == ""
    assert settings.LINKEDIN_CLIENT_SECRET.get_secret_value() == ""
    assert settings.LINKEDIN_API_VERSION == LINKEDIN_API_VERSION
    assert settings.LINKEDIN_TIMEOUT == 30.0
    assert settings.disabled_integrations() == []


@pytest.mark.parametrize(
    "bad_version",
    ["", "2025", "2025-05", "202500", "202513", "abcdef", "20250501"],
)
def test_linkedin_api_version_validation_rejects_invalid_values(
    bad_version: str,
) -> None:
    """``LINKEDIN_API_VERSION`` requires a valid ``YYYYMM`` string."""
    with pytest.raises(ValidationError):
        LinkedInSettings(
            _env_file=None,  # type: ignore[call-arg]
            LINKEDIN_API_VERSION=bad_version,
        )


@pytest.mark.parametrize("bad_timeout", [0.0, -5.0])
def test_linkedin_timeout_rejects_non_positive_values(bad_timeout: float) -> None:
    """``LINKEDIN_TIMEOUT`` must be strictly positive."""
    with pytest.raises(ValidationError):
        LinkedInSettings(
            _env_file=None,  # type: ignore[call-arg]
            LINKEDIN_TIMEOUT=bad_timeout,
        )


def test_production_violations_require_oauth_credentials_when_enabled() -> None:
    """Production boot refuses empty LinkedIn OAuth credentials while enabled."""
    settings = LinkedInSettings(_env_file=None)  # type: ignore[call-arg]

    violations = settings.production_violations()
    assert len(violations) == 2
    assert any("LINKEDIN_CLIENT_ID" in item for item in violations)
    assert any("LINKEDIN_CLIENT_SECRET" in item for item in violations)

    with pytest.raises(ValidationError, match="LINKEDIN_CLIENT_ID"):
        _AppSettings(_env_file=None, ENV="production")  # type: ignore[call-arg]


def test_production_passes_when_credentials_are_set() -> None:
    """Configured client id and secret satisfy the production guard."""
    settings = _AppSettings(
        _env_file=None,  # type: ignore[call-arg]
        ENV="production",
        LINKEDIN_CLIENT_ID="li-client-id",
        LINKEDIN_CLIENT_SECRET="li-client-secret",
        LINKEDIN_API_VERSION="202506",
    )

    assert settings.production_violations() == []
    assert settings.disabled_integrations() == []
    assert settings.LINKEDIN_API_VERSION == "202506"


def test_kill_switch_disables_production_guard_and_reports_disabled_integration() -> (
    None
):
    """``LINKEDIN_ENABLED=False`` skips production checks and marks disabled."""
    settings = _AppSettings(
        _env_file=None,  # type: ignore[call-arg]
        ENV="production",
        LINKEDIN_ENABLED=False,
    )

    assert settings.production_violations() == []
    assert settings.disabled_integrations() == ["linkedin"]


def test_linkedin_kwargs_mappers_wire_oauth_and_http_clients() -> None:
    """Both ``*_kwargs`` mappers splat directly into their SDK targets."""
    settings = LinkedInSettings(
        _env_file=None,  # type: ignore[call-arg]
        LINKEDIN_CLIENT_ID="cid",
        LINKEDIN_CLIENT_SECRET="csecret",
        LINKEDIN_API_VERSION="202506",
        LINKEDIN_TIMEOUT=15.0,
        LINKEDIN_ENABLED=True,
    )

    oauth_kwargs = settings.linkedin_oauth_kwargs()
    assert oauth_kwargs == {
        "client_id": "cid",
        "client_secret": "csecret",
        "timeout": 15.0,
        "enabled": True,
    }
    oauth_client = LinkedInOAuthClient(**oauth_kwargs)
    assert isinstance(oauth_client, LinkedInOAuthClient)

    http_kwargs = settings.linkedin_http_kwargs("user-access-token")
    assert http_kwargs == {
        "access_token": "user-access-token",
        "api_version": "202506",
        "timeout": 15.0,
    }
    http_client = linkedin_http_client(**http_kwargs)
    assert http_client.timeout == 15.0

"""Unit tests for InstagramSettings, kwargs mappers and production guards."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tempest_fastapi_sdk.integrations.social.instagram import (
    INSTAGRAM_GRAPH_VERSION,
    InstagramOAuthClient,
    instagram_http_client,
)
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvironmentSettings,
    InstagramSettings,
)


class _AppSettings(EnvironmentSettings, InstagramSettings, BaseAppSettings):
    """Settings with the production guard and Instagram."""


def test_defaults_match_the_package() -> None:
    """The version default is the one the client uses."""
    settings = InstagramSettings(_env_file=None)  # type: ignore[call-arg]
    assert settings.INSTAGRAM_GRAPH_VERSION == INSTAGRAM_GRAPH_VERSION
    assert settings.INSTAGRAM_ENABLED is True
    assert settings.disabled_integrations() == []


@pytest.mark.parametrize("version", ["", "27.0", "v27", "v27.0/me", "v\uff12\uff17.0"])
def test_refuses_a_malformed_version(version: str) -> None:
    """The version enters the URL path, so its format is checked at boot."""
    with pytest.raises(ValidationError, match="INSTAGRAM_GRAPH_VERSION"):
        InstagramSettings(
            _env_file=None,  # type: ignore[call-arg]
            INSTAGRAM_GRAPH_VERSION=version,
        )


def test_production_needs_the_credentials() -> None:
    """Both credentials are named, and the kill-switch lifts the guard."""
    with pytest.raises(ValidationError) as caught:
        _AppSettings(_env_file=None, ENV="production")  # type: ignore[call-arg]
    assert "INSTAGRAM_CLIENT_ID" in str(caught.value)
    assert "INSTAGRAM_CLIENT_SECRET" in str(caught.value)
    settings = _AppSettings(
        _env_file=None,  # type: ignore[call-arg]
        ENV="production",
        INSTAGRAM_ENABLED=False,
    )
    assert settings.disabled_integrations() == ["instagram"]


async def test_kwargs_build_both_clients() -> None:
    """The mappers feed the constructors as they are."""
    settings = InstagramSettings(
        _env_file=None,  # type: ignore[call-arg]
        INSTAGRAM_CLIENT_ID="id",
        INSTAGRAM_CLIENT_SECRET="secret",
    )
    async with InstagramOAuthClient(**settings.instagram_oauth_kwargs()) as oauth:
        url: str = oauth.authorization_url(
            redirect_uri="https://a.example/c", state="s"
        )
    assert "client_id=id" in url
    await instagram_http_client(**settings.instagram_http_kwargs("token")).aclose()

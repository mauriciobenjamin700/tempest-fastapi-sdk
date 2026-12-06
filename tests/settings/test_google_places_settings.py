"""Unit tests for :class:`~tempest_fastapi_sdk.settings.GooglePlacesSettings`."""

from __future__ import annotations

import math

import httpx
import pytest
from pydantic import ValidationError

from tempest_fastapi_sdk import (
    GooglePlacesHTTPKwargs,
    GooglePlacesSettings,
)
from tempest_fastapi_sdk.integrations.places.google_places import (
    DEFAULT_GOOGLE_PLACES_BASE_URL,
    GOOGLE_PLACES_API_KEY_HEADER,
    google_places_http_client,
)
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvironmentSettings,
)


class _ComposedProdSettings(GooglePlacesSettings, EnvironmentSettings, BaseAppSettings):
    """Test settings combining Google Places with the production guard."""


def test_defaults_and_kwargs_shape() -> None:
    """Defaults match the public Google Places endpoint and produce typed kwargs."""
    settings = GooglePlacesSettings(_env_file=None)
    assert settings.GOOGLE_PLACES_ENABLED is True
    assert settings.GOOGLE_PLACES_API_KEY.get_secret_value() == ""
    assert settings.GOOGLE_PLACES_BASE_URL == DEFAULT_GOOGLE_PLACES_BASE_URL
    assert settings.GOOGLE_PLACES_TIMEOUT == 10.0
    assert settings.disabled_integrations() == []

    kwargs: GooglePlacesHTTPKwargs = settings.google_places_http_kwargs()
    assert kwargs == {
        "api_key": "",
        "base_url": DEFAULT_GOOGLE_PLACES_BASE_URL,
        "timeout": 10.0,
    }


def test_reads_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    """Environment variables populate every GooglePlacesSettings field."""
    monkeypatch.setenv("GOOGLE_PLACES_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_PLACES_API_KEY", "AIzaTestKey123")
    monkeypatch.setenv("GOOGLE_PLACES_BASE_URL", "https://places.proxy.example.com")
    monkeypatch.setenv("GOOGLE_PLACES_TIMEOUT", "25.5")

    settings = GooglePlacesSettings(_env_file=None)
    assert settings.GOOGLE_PLACES_ENABLED is True
    assert settings.GOOGLE_PLACES_API_KEY.get_secret_value() == "AIzaTestKey123"
    assert settings.GOOGLE_PLACES_BASE_URL == "https://places.proxy.example.com"
    assert settings.GOOGLE_PLACES_TIMEOUT == 25.5


def test_disabled_flag_lists_integration_and_skips_production_violations() -> None:
    """``GOOGLE_PLACES_ENABLED=False`` skips prod checks and reports itself."""
    settings = _ComposedProdSettings(
        _env_file=None,
        ENV="production",
        GOOGLE_PLACES_ENABLED=False,
        GOOGLE_PLACES_API_KEY="",
    )
    assert settings.disabled_integrations() == ["google_places"]
    assert settings.production_violations() == []


def test_production_refuses_empty_api_key_when_enabled() -> None:
    """``ENV=production`` with ``GOOGLE_PLACES_ENABLED=True`` rejects empty API key."""
    with pytest.raises(ValidationError, match="GOOGLE_PLACES_API_KEY"):
        _ComposedProdSettings(
            _env_file=None,
            ENV="production",
            GOOGLE_PLACES_ENABLED=True,
            GOOGLE_PLACES_API_KEY="",
        )


def test_production_refuses_empty_base_url_when_enabled() -> None:
    """``ENV=production`` with ``GOOGLE_PLACES_ENABLED=True`` rejects empty base URL."""
    with pytest.raises(ValidationError, match="GOOGLE_PLACES_BASE_URL"):
        _ComposedProdSettings(
            _env_file=None,
            ENV="production",
            GOOGLE_PLACES_ENABLED=True,
            GOOGLE_PLACES_API_KEY="AIzaValidKey",
            GOOGLE_PLACES_BASE_URL="",
        )


def test_production_accepts_configured_api_key() -> None:
    """``ENV=production`` succeeds when ``GOOGLE_PLACES_API_KEY`` is configured."""
    settings = _ComposedProdSettings(
        _env_file=None,
        ENV="production",
        GOOGLE_PLACES_ENABLED=True,
        GOOGLE_PLACES_API_KEY="AIzaValidKey",
    )
    assert settings.production_violations() == []
    assert settings.disabled_integrations() == []


@pytest.mark.parametrize("bad_timeout", [0.0, -1.0, math.nan, math.inf])
def test_invalid_timeout_rejected(bad_timeout: float) -> None:
    """Non-positive or non-finite timeouts are rejected by Pydantic validation."""
    with pytest.raises(ValidationError):
        GooglePlacesSettings(_env_file=None, GOOGLE_PLACES_TIMEOUT=bad_timeout)


@pytest.mark.asyncio
async def test_kwargs_splat_builds_working_http_client() -> None:
    """Splatting ``google_places_http_kwargs()`` wires the auth header."""
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"places": []})

    settings = GooglePlacesSettings(
        _env_file=None,
        GOOGLE_PLACES_API_KEY="AIzaSplatKey",
        GOOGLE_PLACES_BASE_URL="https://places.test.local",
        GOOGLE_PLACES_TIMEOUT=15.0,
    )
    async with google_places_http_client(
        **settings.google_places_http_kwargs(),
        transport=httpx.MockTransport(handler),
    ) as client:
        response: httpx.Response = await client.get("/v1/places/ChIJ123")

    assert response.status_code == 200
    assert len(captured) == 1
    assert captured[0].headers[GOOGLE_PLACES_API_KEY_HEADER] == "AIzaSplatKey"
    assert str(captured[0].url) == "https://places.test.local/v1/places/ChIJ123"

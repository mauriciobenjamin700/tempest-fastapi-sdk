"""Tests for ``GmapsScraperSettings`` and ``GmapsScraperHTTPKwargs``."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from tempest_fastapi_sdk.integrations.places.gmaps_scraper import (
    gmaps_scraper_http_client,
)
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvironmentSettings,
    GmapsScraperHTTPKwargs,
    GmapsScraperSettings,
)
from tempest_fastapi_sdk.utils.http_client import HTTPClient


class ComposedGmapsSettings(
    EnvironmentSettings,
    GmapsScraperSettings,
    BaseAppSettings,
):
    """Settings composing ``EnvironmentSettings`` and ``GmapsScraperSettings``."""


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests isolated from ``.env`` and ambient ``GMAPS_SCRAPER_*`` vars."""
    monkeypatch.chdir(tmp_path)
    for name in list(os.environ):
        if name.startswith("GMAPS_SCRAPER_") or name == "ENV":
            monkeypatch.delenv(name)


class TestDefaultsAndValidation:
    """Defaults are opt-in and numeric bounds are enforced at construction."""

    def test_defaults_are_opt_in(self) -> None:
        settings = GmapsScraperSettings(_env_file=None)
        assert settings.GMAPS_SCRAPER_ENABLED is False
        assert settings.GMAPS_SCRAPER_URL == ""
        assert settings.GMAPS_SCRAPER_TIMEOUT == 30.0
        assert settings.GMAPS_SCRAPER_POLL_SECONDS == 2.0
        assert settings.GMAPS_SCRAPER_WAIT_SECONDS == 600.0
        assert settings.GMAPS_SCRAPER_MAX_TIME_SECONDS == 180
        assert settings.disabled_integrations() == ["gmaps_scraper"]
        assert settings.production_violations() == []

    @pytest.mark.parametrize(
        "overrides",
        [
            {"GMAPS_SCRAPER_MAX_TIME_SECONDS": 179},
            {"GMAPS_SCRAPER_MAX_TIME_SECONDS": 0},
            {"GMAPS_SCRAPER_TIMEOUT": 0.0},
            {"GMAPS_SCRAPER_TIMEOUT": -1.0},
            {"GMAPS_SCRAPER_TIMEOUT": float("inf")},
            {"GMAPS_SCRAPER_POLL_SECONDS": 0.0},
            {"GMAPS_SCRAPER_POLL_SECONDS": -0.5},
            {"GMAPS_SCRAPER_WAIT_SECONDS": 0.0},
            {"GMAPS_SCRAPER_WAIT_SECONDS": -10.0},
        ],
    )
    def test_invalid_numeric_fields_raise_validation_error(
        self, overrides: dict[str, object]
    ) -> None:
        with pytest.raises(ValidationError):
            GmapsScraperSettings(_env_file=None, **overrides)  # type: ignore[arg-type]


class TestProductionGuard:
    """Production refuses ``GMAPS_SCRAPER_ENABLED=True`` without a sidecar URL."""

    def test_disabled_boots_in_production_with_empty_url(self) -> None:
        settings = ComposedGmapsSettings(_env_file=None, ENV="production")
        assert settings.production_violations() == []
        assert settings.disabled_integrations() == ["gmaps_scraper"]

    def test_enabled_without_url_fails_production_boot(self) -> None:
        with pytest.raises(ValidationError, match="GMAPS_SCRAPER_URL"):
            ComposedGmapsSettings(
                _env_file=None,
                ENV="production",
                GMAPS_SCRAPER_ENABLED=True,
                GMAPS_SCRAPER_URL="",
            )

    def test_enabled_with_url_boots_cleanly_in_production(self) -> None:
        settings = ComposedGmapsSettings(
            _env_file=None,
            ENV="production",
            GMAPS_SCRAPER_ENABLED=True,
            GMAPS_SCRAPER_URL="http://gmaps-scraper:8080",
        )
        assert settings.production_violations() == []
        assert settings.disabled_integrations() == []


class TestHttpKwargs:
    """``gmaps_scraper_http_kwargs`` splats cleanly into both HTTP factories."""

    async def test_kwargs_splat_into_http_factories(self) -> None:
        settings = GmapsScraperSettings(
            _env_file=None,
            GMAPS_SCRAPER_ENABLED=True,
            GMAPS_SCRAPER_URL="http://gmaps-scraper:8080",
            GMAPS_SCRAPER_TIMEOUT=45.0,
        )
        kwargs: GmapsScraperHTTPKwargs = settings.gmaps_scraper_http_kwargs()
        assert kwargs == {
            "base_url": "http://gmaps-scraper:8080",
            "timeout": 45.0,
        }

        client_via_helper = gmaps_scraper_http_client(**kwargs)
        client_via_raw = HTTPClient(**kwargs)
        try:
            assert client_via_helper.base_url == "http://gmaps-scraper:8080"
            assert client_via_helper.timeout == 45.0
            assert client_via_raw.base_url == "http://gmaps-scraper:8080"
            assert client_via_raw.timeout == 45.0
        finally:
            await client_via_helper.aclose()
            await client_via_raw.aclose()

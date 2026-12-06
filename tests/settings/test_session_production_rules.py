"""``SessionSettings`` refuses an exposed session cookie (#990)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvironmentSettings,
    SessionSettings,
)


class _Settings(EnvironmentSettings, SessionSettings, BaseAppSettings):
    """A service composing the environment and session mixins."""


class TestProductionViolations:
    """``Secure`` and ``HttpOnly`` off are production violations."""

    def test_defaults_contribute_nothing(self) -> None:
        assert SessionSettings().production_violations() == []

    def test_secure_off_is_a_violation(self) -> None:
        violations = SessionSettings(
            SESSION_COOKIE_SECURE=False
        ).production_violations()
        assert [v.split(":", 1)[0] for v in violations] == ["SESSION_COOKIE_SECURE"]

    def test_httponly_off_is_a_violation(self) -> None:
        violations = SessionSettings(
            SESSION_COOKIE_HTTPONLY=False
        ).production_violations()
        assert [v.split(":", 1)[0] for v in violations] == ["SESSION_COOKIE_HTTPONLY"]

    def test_the_issue_repro_refuses_to_boot_in_production(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ENV", "production")
        monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
        monkeypatch.setenv("SESSION_COOKIE_HTTPONLY", "false")
        with pytest.raises(ValidationError) as info:
            _Settings()
        message = str(info.value)
        assert "SESSION_COOKIE_SECURE" in message
        assert "SESSION_COOKIE_HTTPONLY" in message

    def test_development_still_boots_without_secure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ENV", "development")
        monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
        assert _Settings().SESSION_COOKIE_SECURE is False


class TestSameSiteNoneNeedsSecure:
    """``SameSite=none`` without ``Secure`` fails in every environment."""

    @pytest.mark.parametrize("env", ["development", "test", "production"])
    def test_refused_in_every_environment(
        self, monkeypatch: pytest.MonkeyPatch, env: str
    ) -> None:
        monkeypatch.setenv("ENV", env)
        monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
        monkeypatch.setenv("SESSION_COOKIE_SAMESITE", "none")
        with pytest.raises(ValidationError, match="requires SESSION_COOKIE_SECURE"):
            _Settings()

    def test_none_with_secure_loads(self) -> None:
        settings = SessionSettings(
            SESSION_COOKIE_SAMESITE="none", SESSION_COOKIE_SECURE=True
        )
        assert settings.SESSION_COOKIE_SAMESITE == "none"

    @pytest.mark.parametrize("samesite", ["lax", "strict"])
    def test_other_policies_load_without_secure(self, samesite: str) -> None:
        settings = SessionSettings(
            SESSION_COOKIE_SAMESITE=samesite, SESSION_COOKIE_SECURE=False
        )
        assert settings.SESSION_COOKIE_SECURE is False

"""``JWT_SECRET_SOURCE``: where the signing key comes from."""

from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from tempest_fastapi_sdk.admin.session import SignedCookieSessionStore
from tempest_fastapi_sdk.checks.builtins import check_secrets
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvironmentSettings,
    JWTSettings,
)

PLACEHOLDER: str = "change-me-change-me-change-me-32"
REAL: str = "a-real-key-with-more-than-32-characters"


class Settings(EnvironmentSettings, JWTSettings, BaseAppSettings):
    """A service with the production guard and the JWT mixin."""


def test_default_is_env_and_keeps_the_placeholder_in_development() -> None:
    settings = Settings(ENV="development")
    assert settings.JWT_SECRET_SOURCE == "env"
    assert settings.JWT_SECRET.get_secret_value() == PLACEHOLDER
    assert settings.jwt_kwargs()["secret"] == PLACEHOLDER


def test_env_in_production_still_refuses_the_placeholder() -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(ENV="production")


def test_database_in_production_accepts_the_placeholder() -> None:
    assert Settings(ENV="production", JWT_SECRET_SOURCE="database").ENV == "production"


@pytest.mark.parametrize("value", [PLACEHOLDER, "change-me-" * 5])
def test_database_erases_the_placeholder(value: str) -> None:
    settings = Settings(
        ENV="production", JWT_SECRET_SOURCE="database", JWT_SECRET=SecretStr(value)
    )
    assert settings.JWT_SECRET.get_secret_value() == ""


def test_database_erases_a_default_declared_by_the_project() -> None:
    class Custom(JWTSettings, BaseAppSettings):
        JWT_SECRET: SecretStr = SecretStr("dev-only-key-committed-to-the-repository")

    settings = Custom(JWT_SECRET_SOURCE="database")
    assert settings.JWT_SECRET.get_secret_value() == ""


def test_database_keeps_a_real_key() -> None:
    settings = Settings(
        ENV="production", JWT_SECRET_SOURCE="database", JWT_SECRET=SecretStr(REAL)
    )
    assert settings.JWT_SECRET.get_secret_value() == REAL
    assert settings.jwt_kwargs()["secret"] == REAL


def test_jwt_kwargs_refuses_while_the_key_is_in_the_database() -> None:
    settings = JWTSettings(JWT_SECRET_SOURCE="database")
    with pytest.raises(ValueError, match="deferred_jwt_kwargs"):
        settings.jwt_kwargs()


def test_deferred_jwt_kwargs_has_no_secret() -> None:
    settings = JWTSettings(JWT_SECRET_SOURCE="database", JWT_ISSUER="orders")
    kwargs = settings.deferred_jwt_kwargs()
    assert set(kwargs) == {"algorithm", "default_ttl", "issuer"}
    assert kwargs["issuer"] == "orders"


def test_unknown_source_is_refused() -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET_SOURCE"):
        JWTSettings.model_validate({"JWT_SECRET_SOURCE": "vault"})


def test_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JWT_SECRET_SOURCE", "database")
    assert JWTSettings().JWT_SECRET_SOURCE == "database"


def test_check_does_not_call_the_erased_key_a_disabled_verification() -> None:
    assert check_secrets(JWTSettings(JWT_SECRET_SOURCE="database")) == []
    assert [message.id for message in check_secrets(JWTSettings())] == ["security.W004"]


def test_the_admin_cannot_be_signed_with_the_erased_key() -> None:
    settings = JWTSettings(JWT_SECRET_SOURCE="database")
    with pytest.raises(ValueError, match="at least 32 bytes"):
        SignedCookieSessionStore(settings.JWT_SECRET.get_secret_value())

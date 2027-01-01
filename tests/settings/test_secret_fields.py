"""Settings secrets stay masked and the mappers hand out the clear text (#993)."""

from __future__ import annotations

import base64

import pytest
from pydantic import BaseModel, ValidationError

from tempest_fastapi_sdk.settings import (
    ApifySettings,
    EmailSettings,
    GenAISettings,
    GoogleDriveSettings,
    GooglePlacesSettings,
    HostedGenAISettings,
    InstagramSettings,
    JWTSettings,
    LinkedInSettings,
    MercadoPagoSettings,
    OAuthSettings,
    OpenPixSettings,
    PushSettings,
    RevenueCatSettings,
    StorageSettings,
    TokenSettings,
    ZapSettings,
)

CANARY: str = "leak-canary-7f3a9c"
"""A value that must never appear in ``repr`` or ``model_dump``."""

ENCRYPTION_KEY: str = base64.b64encode(b"k" * 32).decode()
"""A valid ``STORAGE_LOCAL_ENCRYPTION_KEYS`` value."""

FULLWIDTH_VERSION: str = "".join(chr(0xFF10 + int(d)) for d in "202505")
"""``202505`` written with full-width digits, which ``\\d`` matches."""

CASES: list[tuple[type[BaseModel], str, object, str]] = [
    (EmailSettings, "SMTP_PASSWORD", CANARY, CANARY),
    (ZapSettings, "ZAP_API_KEY", CANARY, CANARY),
    (ZapSettings, "ZAP_WEBHOOK_SECRET", CANARY, CANARY),
    (ApifySettings, "APIFY_API_TOKEN", CANARY, CANARY),
    (GoogleDriveSettings, "GOOGLE_DRIVE_CREDENTIALS_JSON", CANARY, CANARY),
    (GoogleDriveSettings, "GOOGLE_DRIVE_OAUTH_CLIENT_SECRET", CANARY, CANARY),
    (GoogleDriveSettings, "GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN", CANARY, CANARY),
    (InstagramSettings, "INSTAGRAM_CLIENT_SECRET", CANARY, CANARY),
    (LinkedInSettings, "LINKEDIN_CLIENT_SECRET", CANARY, CANARY),
    (GooglePlacesSettings, "GOOGLE_PLACES_API_KEY", CANARY, CANARY),
    (JWTSettings, "JWT_SECRET", CANARY * 2, CANARY),
    (TokenSettings, "TOKEN_SECRET", CANARY, CANARY),
    (PushSettings, "VAPID_PRIVATE_KEY", CANARY, CANARY),
    (PushSettings, "FIREBASE_CREDENTIALS_JSON", CANARY, CANARY),
    (StorageSettings, "STORAGE_SECRET_KEY", CANARY, CANARY),
    (StorageSettings, "STORAGE_LOCAL_SIGNING_SECRET", CANARY, CANARY),
    (
        StorageSettings,
        "STORAGE_LOCAL_ENCRYPTION_KEYS",
        {"k1": ENCRYPTION_KEY},
        ENCRYPTION_KEY,
    ),
    (GenAISettings, "GENAI_HF_TOKEN", CANARY, CANARY),
    (HostedGenAISettings, "GENAI_API_KEY", CANARY, CANARY),
    (HostedGenAISettings, "ANTHROPIC_API_KEY", CANARY, CANARY),
    (HostedGenAISettings, "OPENAI_API_KEY", CANARY, CANARY),
    (HostedGenAISettings, "DEEPSEEK_API_KEY", CANARY, CANARY),
    (HostedGenAISettings, "GOOGLE_API_KEY", CANARY, CANARY),
    (OpenPixSettings, "OPENPIX_APP_ID", CANARY, CANARY),
    (MercadoPagoSettings, "MERCADOPAGO_ACCESS_TOKEN", CANARY, CANARY),
    (MercadoPagoSettings, "MERCADOPAGO_WEBHOOK_SECRET", CANARY, CANARY),
    (RevenueCatSettings, "REVENUECAT_WEBHOOK_SECRET", CANARY, CANARY),
    (RevenueCatSettings, "REVENUECAT_WEBHOOK_SIGNING_SECRET", CANARY, CANARY),
    (RevenueCatSettings, "REVENUECAT_API_KEY", CANARY, CANARY),
    (OAuthSettings, "OAUTH_GOOGLE_CLIENT_SECRET", CANARY, CANARY),
    (OAuthSettings, "OAUTH_GITHUB_CLIENT_SECRET", CANARY, CANARY),
]
"""``(mixin, field, value, text that must stay hidden)`` per secret."""


@pytest.mark.parametrize(
    ("cls", "field", "value", "hidden"),
    CASES,
    ids=[case[1] for case in CASES],
)
def test_secret_is_masked_in_repr_and_dump(
    cls: type[BaseModel], field: str, value: object, hidden: str
) -> None:
    settings = cls(**{field: value})
    assert hidden not in repr(settings)
    assert hidden not in str(settings.model_dump())
    assert hidden not in settings.model_dump_json()


def test_the_issue_repro_no_longer_leaks() -> None:
    assert "supersecret" not in repr(StorageSettings(STORAGE_SECRET_KEY="supersecret"))


class TestMappersUnwrap:
    """The ``*_kwargs()`` mappers hand the clear text to the clients."""

    def test_email(self) -> None:
        assert EmailSettings(SMTP_PASSWORD=CANARY).email_kwargs()["password"] == CANARY
        assert EmailSettings().email_kwargs()["password"] is None

    def test_storage(self) -> None:
        settings = StorageSettings(STORAGE_SECRET_KEY=CANARY)
        assert settings.storage_kwargs()["secret_key"] == CANARY

    def test_local_storage(self) -> None:
        settings = StorageSettings(
            STORAGE_LOCAL_SIGNING_SECRET=CANARY,
            STORAGE_LOCAL_ENCRYPTION_KEYS={"k1": ENCRYPTION_KEY},
        )
        kwargs = settings.local_storage_kwargs()
        assert kwargs["signing_secret"] == CANARY
        assert kwargs.get("encryption_keys") == {"k1": b"k" * 32}

    def test_jwt(self) -> None:
        settings = JWTSettings(JWT_SECRET=CANARY * 2)
        assert settings.jwt_kwargs()["secret"] == CANARY * 2

    def test_hosted_genai(self) -> None:
        settings = HostedGenAISettings(
            GENAI_PROVIDER="openai", OPENAI_API_KEY=CANARY, OPENAI_MODEL="gpt-4o"
        )
        assert settings.openai_kwargs()["api_key"] == CANARY
        assert settings.genai_effective_api_key() == CANARY

    def test_openpix_header(self) -> None:
        kwargs = OpenPixSettings(OPENPIX_APP_ID=CANARY).openpix_kwargs()
        assert kwargs["default_headers"] == {"Authorization": CANARY}

    def test_mercado_pago_header(self) -> None:
        kwargs = MercadoPagoSettings(
            MERCADOPAGO_ACCESS_TOKEN=CANARY
        ).mercado_pago_kwargs()
        assert kwargs["default_headers"] == {"Authorization": f"Bearer {CANARY}"}

    def test_zap(self) -> None:
        settings = ZapSettings(ZAP_API_KEY=CANARY, ZAP_WEBHOOK_SECRET=CANARY)
        assert settings.zap_http_kwargs()["api_key"] == CANARY
        assert settings.zap_webhook_secret == CANARY

    def test_oauth(self) -> None:
        settings = OAuthSettings(OAUTH_GOOGLE_CLIENT_SECRET=CANARY)
        assert settings.google_kwargs()["client_secret"] == CANARY

    def test_empty_secret_still_reads_as_unset(self) -> None:
        assert ZapSettings().zap_webhook_secret is None
        assert MercadoPagoSettings().mercado_pago_kwargs()["default_headers"] == {}


class TestMinorRules:
    """The smaller points of #993."""

    def test_linkedin_version_refuses_unicode_digits(self) -> None:
        """``httpx`` refuses the header with ``UnicodeEncodeError`` at request time."""
        with pytest.raises(ValidationError, match="YYYYMM"):
            LinkedInSettings(LINKEDIN_API_VERSION=FULLWIDTH_VERSION)

    def test_linkedin_version_accepts_ascii(self) -> None:
        settings = LinkedInSettings(LINKEDIN_API_VERSION="202506")
        assert settings.LINKEDIN_API_VERSION == "202506"

    @pytest.mark.parametrize("endpoint", ["bucket:9000:1", "a:b:c"])
    def test_malformed_endpoint_is_not_private(self, endpoint: str) -> None:
        assert StorageSettings.is_private_endpoint(endpoint) is False

    def test_bare_ipv6_endpoint_is_still_read(self) -> None:
        assert StorageSettings.is_private_endpoint("fd00::1") is True

    def test_empty_mercado_pago_base_url_matches_what_the_client_uses(self) -> None:
        settings = MercadoPagoSettings(MERCADOPAGO_BASE_URL="")
        assert settings.mercado_pago_kwargs()["base_url"] == (
            "https://api.mercadopago.com"
        )
        assert settings.production_violations() == []

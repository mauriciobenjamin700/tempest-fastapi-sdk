"""``ZapSettings``, ``ZapHttpKwargs``, production checks and kill-switch."""

from __future__ import annotations

import inspect
import os
from pathlib import Path
from typing import get_type_hints

import httpx
import pytest
from pydantic import ValidationError

from tempest_fastapi_sdk import BaseAppSettings, EnvironmentSettings, ZapSettings
from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZAP_API_KEY_HEADER,
    SendTextRequest,
    ZapClient,
    zap_http_client,
)
from tempest_fastapi_sdk.settings import ZapHttpKwargs


class ComposedZapSettings(EnvironmentSettings, ZapSettings, BaseAppSettings):
    """Service settings combining environment guards with ``ZapSettings``."""


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run each test away from any ``.env`` and inherited ``ZAP_*`` variables.

    Args:
        tmp_path (Path): Empty working directory.
        monkeypatch (pytest.MonkeyPatch): Environment patcher.
    """
    monkeypatch.chdir(tmp_path)
    for name in list(os.environ):
        if name.startswith("ZAP_") or name == "ENV":
            monkeypatch.delenv(name)


def test_typeddict_keys_match_zap_http_client_signature() -> None:
    """Every ``ZapHttpKwargs`` key matches a parameter on ``zap_http_client``."""
    keys: set[str] = set(get_type_hints(ZapHttpKwargs))
    params = set(inspect.signature(zap_http_client).parameters)
    assert keys == {"base_url", "api_key", "timeout"}
    assert keys <= params


def test_defaults_and_webhook_secret_property() -> None:
    """Defaults match the documented contract and empty secret becomes ``None``."""
    settings: ZapSettings = ZapSettings(_env_file=None)
    assert settings.ZAP_ENABLED is True
    assert settings.ZAP_BASE_URL == ""
    assert settings.ZAP_API_KEY.get_secret_value() == ""
    assert settings.ZAP_WEBHOOK_SECRET.get_secret_value() == ""
    assert settings.ZAP_TIMEOUT == 10.0
    assert settings.zap_webhook_secret is None
    assert settings.disabled_integrations() == []


def test_reads_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    """Environment variables populate every field and ``zap_http_kwargs``."""
    monkeypatch.setenv("ZAP_ENABLED", "true")
    monkeypatch.setenv("ZAP_BASE_URL", "https://zap.internal.example.com")
    monkeypatch.setenv("ZAP_API_KEY", "zap_live_secret")
    monkeypatch.setenv("ZAP_WEBHOOK_SECRET", "whsec_123")
    monkeypatch.setenv("ZAP_TIMEOUT", "25.5")

    settings: ZapSettings = ZapSettings(_env_file=None)
    assert settings.ZAP_ENABLED is True
    assert settings.ZAP_BASE_URL == "https://zap.internal.example.com"
    assert settings.ZAP_API_KEY.get_secret_value() == "zap_live_secret"
    assert settings.ZAP_WEBHOOK_SECRET.get_secret_value() == "whsec_123"
    assert settings.ZAP_TIMEOUT == 25.5
    assert settings.zap_webhook_secret == "whsec_123"
    assert settings.zap_http_kwargs() == {
        "base_url": "https://zap.internal.example.com",
        "api_key": "zap_live_secret",
        "timeout": 25.5,
    }


@pytest.mark.parametrize("bad_timeout", ["0", "-5", "nan", "inf"])
def test_non_positive_or_non_finite_timeout_is_rejected(
    monkeypatch: pytest.MonkeyPatch, bad_timeout: str
) -> None:
    """``ZAP_TIMEOUT`` must be positive and finite."""
    monkeypatch.setenv("ZAP_TIMEOUT", bad_timeout)
    with pytest.raises(ValidationError):
        ZapSettings(_env_file=None)


def test_production_violations_when_enabled_and_missing_credentials() -> None:
    """In production with ``ZAP_ENABLED=True``, missing URL or key fails boot."""
    with pytest.raises(ValidationError) as error:
        ComposedZapSettings(_env_file=None, ENV="production")
    message: str = str(error.value)
    assert "ZAP_BASE_URL" in message
    assert "ZAP_API_KEY" in message


def test_production_violations_reports_only_the_missing_field() -> None:
    """Filling only one credential reports only the other."""
    with pytest.raises(ValidationError) as missing_key:
        ComposedZapSettings(
            _env_file=None,
            ENV="production",
            ZAP_BASE_URL="https://zap.internal.example.com",
        )
    assert "ZAP_BASE_URL" not in str(missing_key.value)
    assert "ZAP_API_KEY" in str(missing_key.value)

    with pytest.raises(ValidationError) as missing_url:
        ComposedZapSettings(
            _env_file=None,
            ENV="production",
            ZAP_API_KEY="zap_live_secret",
        )
    assert "ZAP_BASE_URL" in str(missing_url.value)
    assert "ZAP_API_KEY" not in str(missing_url.value)


def test_production_succeeds_with_url_and_key() -> None:
    """Production boots cleanly when ``ZAP_BASE_URL`` and ``ZAP_API_KEY`` are set."""
    settings: ComposedZapSettings = ComposedZapSettings(
        _env_file=None,
        ENV="production",
        ZAP_BASE_URL="https://zap.internal.example.com",
        ZAP_API_KEY="zap_live_secret",
    )
    assert settings.production_violations() == []
    assert settings.disabled_integrations() == []


def test_disabled_skips_production_violations_and_lists_zap() -> None:
    """``ZAP_ENABLED=False`` skips production checks and reports ``"zap"``."""
    settings: ComposedZapSettings = ComposedZapSettings(
        _env_file=None,
        ENV="production",
        ZAP_ENABLED=False,
    )
    assert settings.production_violations() == []
    assert settings.disabled_integrations() == ["zap"]


async def test_zap_http_kwargs_splat_into_zap_http_client() -> None:
    """``zap_http_client(**settings.zap_http_kwargs())`` wires host, key and timeout."""
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Capture outgoing requests and answer with a 202 envelope.

        Args:
            request (httpx.Request): The outgoing HTTP request.

        Returns:
            httpx.Response: Synthetic ``202`` response for ``send_text``.
        """
        seen_requests.append(request)
        return httpx.Response(
            202,
            json={"id": "msg-1", "status": "queued", "deduped": False},
        )

    settings: ZapSettings = ZapSettings(
        _env_file=None,
        ZAP_BASE_URL="http://127.0.0.1:3000",
        ZAP_API_KEY="zap_test_key",
        ZAP_TIMEOUT=15.0,
    )

    async with zap_http_client(
        **settings.zap_http_kwargs(),
        transport=httpx.MockTransport(handler),
    ) as http:
        assert http.timeout == 15.0
        client: ZapClient = ZapClient(http)
        accepted = await client.send_text(
            body=SendTextRequest(to="5511999999999", text="oi"),
        )

    assert accepted.id == "msg-1"
    assert len(seen_requests) == 1
    assert str(seen_requests[0].url).startswith("http://127.0.0.1:3000/")
    assert seen_requests[0].headers[ZAP_API_KEY_HEADER] == "zap_test_key"

"""Tests for :class:`tempest_fastapi_sdk.settings.SentrySettings`."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tempest_fastapi_sdk.settings import BaseAppSettings, SentrySettings


class _Settings(SentrySettings, BaseAppSettings):
    """A service ``Settings`` composing the mixin."""


def test_defaults_leave_sentry_off() -> None:
    """Without environment, the DSN is empty and both rates are unset."""
    settings = _Settings(_env_file=None)

    assert settings.SENTRY_DSN == ""
    assert settings.SENTRY_ENVIRONMENT == ""
    assert settings.SENTRY_TRACES_SAMPLE_RATE is None
    assert settings.SENTRY_PROFILES_SAMPLE_RATE is None
    assert settings.sentry_configured is False


def test_reads_every_field_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each field is set by the environment variable of the same name."""
    monkeypatch.setenv("SENTRY_DSN", "https://public@o0.ingest.sentry.io/0")
    monkeypatch.setenv("SENTRY_ENVIRONMENT", "staging")
    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "0.1")
    monkeypatch.setenv("SENTRY_PROFILES_SAMPLE_RATE", "0.05")

    settings = _Settings(_env_file=None)

    assert settings.SENTRY_DSN == "https://public@o0.ingest.sentry.io/0"
    assert settings.SENTRY_ENVIRONMENT == "staging"
    assert settings.SENTRY_TRACES_SAMPLE_RATE == 0.1
    assert settings.SENTRY_PROFILES_SAMPLE_RATE == 0.05
    assert settings.sentry_configured is True


def test_blank_dsn_counts_as_unset() -> None:
    """Whitespace around the DSN is stripped, so a blank value stays off."""
    assert _Settings(_env_file=None, SENTRY_DSN="   ").sentry_configured is False


@pytest.mark.parametrize(
    "field", ["SENTRY_TRACES_SAMPLE_RATE", "SENTRY_PROFILES_SAMPLE_RATE"]
)
@pytest.mark.parametrize("rate", [-0.01, 1.01])
def test_rates_outside_zero_one_are_refused(field: str, rate: float) -> None:
    """A rate below 0 or above 1 fails validation instead of reaching Sentry."""
    with pytest.raises(ValidationError, match=field):
        _Settings.model_validate({field: rate})


@pytest.mark.parametrize("rate", [0.0, 1.0])
def test_rate_bounds_are_inclusive(rate: float) -> None:
    """``0.0`` and ``1.0`` are both accepted."""
    settings = _Settings(
        _env_file=None,
        SENTRY_TRACES_SAMPLE_RATE=rate,
        SENTRY_PROFILES_SAMPLE_RATE=rate,
    )

    assert rate == settings.SENTRY_TRACES_SAMPLE_RATE
    assert rate == settings.SENTRY_PROFILES_SAMPLE_RATE

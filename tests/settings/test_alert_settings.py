"""Tests for :class:`tempest_fastapi_sdk.settings.AlertSettings`."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from pydantic_settings import SettingsError

from tempest_fastapi_sdk.alerts import (
    AlertNotifier,
    AlertSchema,
    AlertSourceEnum,
    EmailAlertChannel,
    static_recipients,
)
from tempest_fastapi_sdk.app_errors import AppErrorSeverityEnum
from tempest_fastapi_sdk.settings import AlertKwargs, AlertSettings
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils


class TestAlertSettings:
    """Defaults, env parsing and the splats."""

    def test_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Off, nobody, 15 minutes, 20 per window, fatal only."""
        for name in ("ALERT_ENABLED", "ALERT_EMAILS", "ALERT_APP_MIN_SEVERITY"):
            monkeypatch.delenv(name, raising=False)
        settings = AlertSettings(_env_file=None)

        assert settings.ALERT_ENABLED is False
        assert settings.ALERT_EMAILS == []
        assert settings.ALERT_WINDOW_SECONDS == 900
        assert settings.ALERT_MAX_PER_WINDOW == 20
        assert settings.ALERT_SUBJECT_PREFIX == "[ALERT]"
        assert settings.ALERT_APP_MIN_SEVERITY == AppErrorSeverityEnum.FATAL
        assert settings.disabled_integrations() == ["alerts"]

    def test_env_reads_a_json_list(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``ALERT_EMAILS`` is a JSON list, like ``CORS_ORIGINS``."""
        monkeypatch.setenv("ALERT_ENABLED", "true")
        monkeypatch.setenv("ALERT_EMAILS", '["ops@example.test", "ana@example.test"]')
        monkeypatch.setenv("ALERT_APP_MIN_SEVERITY", "error")

        settings = AlertSettings(_env_file=None)

        assert settings.ALERT_EMAILS == ["ops@example.test", "ana@example.test"]
        assert settings.ALERT_APP_MIN_SEVERITY == AppErrorSeverityEnum.ERROR
        assert settings.disabled_integrations() == []

    def test_comma_separated_list_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A comma list fails at boot instead of becoming one bad address."""
        monkeypatch.setenv("ALERT_EMAILS", "ops@example.test,ana@example.test")

        with pytest.raises(SettingsError, match="ALERT_EMAILS"):
            AlertSettings(_env_file=None)

    @pytest.mark.parametrize(
        ("name", "value"),
        [("ALERT_WINDOW_SECONDS", "0"), ("ALERT_MAX_PER_WINDOW", "0")],
    )
    def test_zero_limits_are_refused(
        self, monkeypatch: pytest.MonkeyPatch, name: str, value: str
    ) -> None:
        """The notifier would refuse them too; settings fail first."""
        monkeypatch.setenv(name, value)

        with pytest.raises(ValidationError, match=name):
            AlertSettings(_env_file=None)

    async def test_kwargs_build_a_working_notifier(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The documented wiring delivers with the configured prefix."""
        monkeypatch.setenv("ALERT_ENABLED", "true")
        monkeypatch.setenv("ALERT_EMAILS", '["ops@example.test"]')
        monkeypatch.setenv("ALERT_SUBJECT_PREFIX", "[ALERTA]")
        settings = AlertSettings(_env_file=None)
        mailer = FakeEmailUtils()
        kwargs: AlertKwargs = settings.alert_kwargs()

        notifier = AlertNotifier(
            EmailAlertChannel(mailer, **settings.email_alert_kwargs()),
            static_recipients(settings.ALERT_EMAILS),
            **kwargs,
        )
        await notifier.notify(
            AlertSchema(
                source=AlertSourceEnum.API_SERVER_ERROR,
                fingerprint="fp",
                title="500 GET /x: RuntimeError",
                summary="boom",
            )
        )

        assert mailer.outbox[0].subject == "[ALERTA] 500 GET /x: RuntimeError"

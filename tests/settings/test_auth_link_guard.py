"""Production refuses e-mailed auth links a real user could not open.

Measured end to end before this guard: with ``ENV=production`` the
activation e-mail went out carrying ``http://localhost:3000/activate?token=...``
— the ``AuthSettings`` default — because nothing checked the templates.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from tempest_fastapi_sdk.settings import (
    AuthSettings,
    BaseAppSettings,
    EmailSettings,
    EnvironmentSettings,
)
from tempest_fastapi_sdk.settings.mixins import AUTH_EMAIL_LINK_FIELDS

GOOD: dict[str, str] = {
    "AUTH_ACTIVATION_URL_TEMPLATE": "https://app.acme.com.br/activate?token={token}",
    "AUTH_PASSWORD_RESET_URL_TEMPLATE": "https://app.acme.com.br/reset/{token}",
    "AUTH_EMAIL_CHANGE_URL_TEMPLATE": "https://app.acme.com.br/confirm-email/{token}",
    "AUTH_EMAIL_VERIFICATION_URL_TEMPLATE": "https://api.acme.com.br/auth/email-verify/{token}",
}
"""One acceptable value per e-mail link field."""


class Composed(EnvironmentSettings, AuthSettings, EmailSettings, BaseAppSettings):
    """Auth with e-mail composed, as a service sending links has it."""


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run away from any ``.env`` and inherited ``AUTH_``/``SMTP_`` variables.

    Args:
        tmp_path (Path): Empty working directory.
        monkeypatch (pytest.MonkeyPatch): Environment patcher.
    """
    monkeypatch.chdir(tmp_path)
    for name in list(os.environ):
        if name.startswith(("AUTH_", "SMTP_", "EMAIL_")) or name == "ENV":
            monkeypatch.delenv(name)


def link_violations(**values: str) -> list[str]:
    """Return the fields ``AuthSettings`` refuses, starting from good links.

    Args:
        **values (str): Template overrides.

    Returns:
        list[str]: The refused field names.
    """
    settings = AuthSettings(**{**GOOD, **values})  # type: ignore[arg-type]
    return [v.split(":")[0] for v in settings.production_violations()]


def test_the_field_list_is_every_mailed_template() -> None:
    """Every ``*_URL_TEMPLATE`` field of ``AuthSettings`` is checked."""
    declared = {f for f in AuthSettings.model_fields if f.endswith("_URL_TEMPLATE")}
    assert declared == set(AUTH_EMAIL_LINK_FIELDS) == set(GOOD)


def test_good_links_pass() -> None:
    assert link_violations() == []


def test_the_defaults_are_refused_once_per_field() -> None:
    assert sorted(
        v.split(":")[0] for v in AuthSettings().production_violations()
    ) == sorted(AUTH_EMAIL_LINK_FIELDS)


@pytest.mark.parametrize("field", AUTH_EMAIL_LINK_FIELDS)
@pytest.mark.parametrize(
    "template",
    [
        "https://localhost:3000/x?token={token}",
        "https://127.0.0.1/x/{token}",
        "https://[::1]:8000/x/{token}",
        "https://0.0.0.0/x/{token}",
        "https://app.example.com/x/{token}",
        "https://app.localhost/x/{token}",
        "https://acme.test/x/{token}",
        "/activate?token={token}",
        "http://app.acme.com.br/x?token={token}",
    ],
)
def test_each_field_refuses_local_reserved_or_plain_http(
    field: str, template: str
) -> None:
    assert link_violations(**{field: template}) == [field]


def test_message_names_the_field_never_the_value() -> None:
    settings = AuthSettings(
        **{
            **GOOD,
            "AUTH_ACTIVATION_URL_TEMPLATE": "http://secret-host.acme.com/{token}",
        }  # type: ignore[arg-type]
    )
    (message,) = settings.production_violations()
    assert message.startswith("AUTH_ACTIVATION_URL_TEMPLATE:")
    assert "secret-host" not in message


def test_production_boot_is_refused_with_default_links() -> None:
    with pytest.raises(ValidationError) as error:
        Composed(  # type: ignore[call-arg]
            _env_file=None,
            ENV="production",
            SMTP_HOST="smtp.gmail.com",
            SMTP_USERNAME="app@gmail.com",
            SMTP_FROM_ADDR="app@gmail.com",
        )
    assert "AUTH_ACTIVATION_URL_TEMPLATE" in str(error.value)
    assert "localhost:3000" not in str(error.value)


def test_email_off_skips_the_link_rule() -> None:
    """With e-mail switched off the link never leaves the process."""
    settings = Composed(_env_file=None, ENV="production", EMAIL_ENABLED=False)  # type: ignore[call-arg]
    assert settings.production_violations() == []


def test_production_boot_passes_with_real_links() -> None:
    settings = Composed(  # type: ignore[call-arg]
        _env_file=None,
        ENV="production",
        SMTP_HOST="smtp.gmail.com",
        SMTP_USERNAME="app@gmail.com",
        SMTP_FROM_ADDR="app@gmail.com",
        EMAIL_REQUIRE_TLS=True,
        **GOOD,
    )
    assert settings.production_violations() == []


def test_return_token_in_response_is_refused() -> None:
    """The dev flag that puts the link in the response is a violation."""
    settings = AuthSettings(**GOOD, AUTH_RETURN_TOKEN_IN_RESPONSE=True)  # type: ignore[arg-type]
    assert [v.split(":")[0] for v in settings.production_violations()] == [
        "AUTH_RETURN_TOKEN_IN_RESPONSE"
    ]


def test_return_token_in_response_is_refused_with_email_off() -> None:
    """``EMAIL_ENABLED=false`` skips the link rule, never the flag rule."""
    settings = Composed(  # type: ignore[call-arg]
        _env_file=None,
        ENV="development",
        EMAIL_ENABLED=False,
        AUTH_RETURN_TOKEN_IN_RESPONSE=True,
    )
    assert [v.split(":")[0] for v in settings.production_violations()] == [
        "AUTH_RETURN_TOKEN_IN_RESPONSE"
    ]


def test_production_boot_is_refused_with_return_token_in_response() -> None:
    with pytest.raises(ValidationError) as error:
        Composed(  # type: ignore[call-arg]
            _env_file=None,
            ENV="production",
            SMTP_HOST="smtp.gmail.com",
            SMTP_USERNAME="app@gmail.com",
            SMTP_FROM_ADDR="app@gmail.com",
            AUTH_RETURN_TOKEN_IN_RESPONSE=True,
            **GOOD,
        )
    assert "AUTH_RETURN_TOKEN_IN_RESPONSE" in str(error.value)


def test_auto_activate_is_refused() -> None:
    """Activating every signup without the e-mailed link is a violation."""
    settings = AuthSettings(**GOOD, AUTH_AUTO_ACTIVATE=True)  # type: ignore[arg-type]
    assert [v.split(":")[0] for v in settings.production_violations()] == [
        "AUTH_AUTO_ACTIVATE"
    ]


def test_auto_activate_is_refused_with_email_off() -> None:
    """``EMAIL_ENABLED=false`` skips the link rule, never the flag rule."""
    settings = Composed(  # type: ignore[call-arg]
        _env_file=None,
        ENV="development",
        EMAIL_ENABLED=False,
        AUTH_AUTO_ACTIVATE=True,
    )
    assert [v.split(":")[0] for v in settings.production_violations()] == [
        "AUTH_AUTO_ACTIVATE"
    ]


def test_production_boot_is_refused_with_auto_activate() -> None:
    with pytest.raises(ValidationError) as error:
        Composed(  # type: ignore[call-arg]
            _env_file=None,
            ENV="production",
            SMTP_HOST="smtp.gmail.com",
            SMTP_USERNAME="app@gmail.com",
            SMTP_FROM_ADDR="app@gmail.com",
            AUTH_AUTO_ACTIVATE=True,
            **GOOD,
        )
    assert "AUTH_AUTO_ACTIVATE" in str(error.value)


def test_development_boot_keeps_auto_activate() -> None:
    """Outside production the flag still builds: it is a dev / CI switch."""
    settings = Composed(  # type: ignore[call-arg]
        _env_file=None,
        ENV="development",
        AUTH_AUTO_ACTIVATE=True,
        **GOOD,
    )
    assert settings.AUTH_AUTO_ACTIVATE is True


@pytest.mark.parametrize(
    "template",
    [
        "https://127.1/x/{token}",
        "https://2130706433/x/{token}",
        "https://0177.0.0.1/x/{token}",
        "https://0x7f.1/x/{token}",
        "https://127.1./x/{token}",
        "https://0/x/{token}",
    ],
)
def test_ipv4_shorthand_for_loopback_is_refused(template: str) -> None:
    """Chromium 156 resolves each of these hosts to a loopback/unspecified IP (#991)."""
    assert link_violations(AUTH_ACTIVATION_URL_TEMPLATE=template) == [
        "AUTH_ACTIVATION_URL_TEMPLATE"
    ]


@pytest.mark.parametrize(
    "template",
    [
        "https://017.0.0.1/x/{token}",
        "https://8.8.8.8/x/{token}",
        "https://abc.def/x/{token}",
    ],
)
def test_public_hosts_that_look_numeric_pass(template: str) -> None:
    """``017.0.0.1`` is octal ``15.0.0.1`` in Chromium and ``inet_aton`` alike."""
    assert link_violations(AUTH_ACTIVATION_URL_TEMPLATE=template) == []


def test_malformed_template_is_a_violation_not_an_exception() -> None:
    """``urlsplit`` raises on ``https://[::1``; the other entries still show (#991)."""
    settings = AuthSettings(
        **{
            **GOOD,
            "AUTH_ACTIVATION_URL_TEMPLATE": "https://[::1",
            "AUTH_PASSWORD_RESET_URL_TEMPLATE": "http://localhost/{token}",
        }  # type: ignore[arg-type]
    )
    violations = settings.production_violations()
    assert violations == [
        "AUTH_ACTIVATION_URL_TEMPLATE: e-mailed link is not a parseable URL",
        "AUTH_PASSWORD_RESET_URL_TEMPLATE: e-mailed link points at a local or "
        "reserved host",
    ]

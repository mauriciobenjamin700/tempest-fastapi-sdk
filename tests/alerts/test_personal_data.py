"""Personal data in alerts: omission and default redaction (#1170)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.alerts import (
    AlertingDeadLetterSink,
    AlertNotifier,
    AlertSourceEnum,
    EmailAlertChannel,
    app_error_alert,
    dead_letter_alert,
    make_server_error_alert,
    static_recipients,
)
from tempest_fastapi_sdk.api.middlewares import RequestIDMiddleware
from tempest_fastapi_sdk.app_errors import AppErrorResponseSchema
from tempest_fastapi_sdk.core import RedactionPolicy
from tempest_fastapi_sdk.tasks import DeadLetter
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils

CPF: str = "529.982.247-25"
PHONE: str = "+5586999998888"


def _notifier(mailer: FakeEmailUtils) -> AlertNotifier:
    """Build a notifier e-mailing ``mailer``.

    Args:
        mailer (FakeEmailUtils): Collects the alerts.

    Returns:
        AlertNotifier: The notifier.
    """
    return AlertNotifier(
        EmailAlertChannel(mailer), static_recipients(["ops@example.test"])
    )


def _sent(mailer: FakeEmailUtils) -> str:
    """Return subject, text and HTML of the single e-mail sent.

    Args:
        mailer (FakeEmailUtils): The fake.

    Returns:
        str: The three joined.
    """
    [email] = mailer.outbox
    return f"{email.subject}\n{email.body}\n{email.html}"


async def _fail_once(mailer: FakeEmailUtils, *, include_message: bool) -> str:
    """Answer one 500 carrying a CPF and return the e-mail.

    Args:
        mailer (FakeEmailUtils): Collects the alert.
        include_message (bool): Passed to :func:`make_server_error_alert`.

    Returns:
        str: The e-mail's text.
    """
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    register_exception_handlers(
        app,
        on_server_error=make_server_error_alert(
            _notifier(mailer), include_message=include_message
        ),
    )

    @app.get("/refunds")
    async def refund() -> dict[str, str]:
        """Fail quoting personal data.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError(f"refund of {CPF} ({PHONE}) refused for Maria")

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.get("/refunds")
    return _sent(mailer)


async def test_server_error_without_message() -> None:
    """``include_message=False`` keeps CPF, name and message out."""
    text = await _fail_once(FakeEmailUtils(), include_message=False)
    assert CPF not in text
    assert "Maria" not in text
    assert "refused" not in text
    assert "RuntimeError" in text
    assert "/refunds" in text
    assert "request_id" in text
    assert "in refund" in text
    assert "read it in the log" in text


async def test_server_error_redacts_by_default() -> None:
    """With the message kept, CPF and phone are still hidden."""
    text = await _fail_once(FakeEmailUtils(), include_message=True)
    assert CPF not in text
    assert PHONE not in text
    assert "refused" in text


def _dead_letter() -> DeadLetter:
    """Build a dead letter quoting a CPF.

    Returns:
        DeadLetter: The record.
    """
    return DeadLetter(
        task_name="refund",
        task_id="1",
        exception=RuntimeError(f"refund of {CPF} refused"),
        retries=3,
        kwargs={},
    )


async def test_dead_letter_sink_without_message() -> None:
    """The sink forwards ``include_message`` to the builder."""
    mailer = FakeEmailUtils()
    sink = AlertingDeadLetterSink(_notifier(mailer), include_message=False)
    await sink(_dead_letter())
    text = _sent(mailer)
    assert CPF not in text
    assert "refused" not in text
    assert "refund" in text


def test_builders_redact_by_default_and_accept_a_plain_policy() -> None:
    """An explicit ``policy`` replaces the Brazilian default."""
    assert CPF not in dead_letter_alert(_dead_letter()).summary
    plain = dead_letter_alert(_dead_letter(), policy=RedactionPolicy())
    assert CPF in plain.summary


@pytest.mark.parametrize("include_message", [True, False])
def test_app_error_alert(include_message: bool) -> None:
    """A client crash report's message follows the same two rules."""
    report = AppErrorResponseSchema.model_validate(
        {
            "id": "00000000-0000-0000-0000-000000000001",
            "code": "CRASH",
            "message": f"failed for {CPF}",
            "platform": "android",
            "severity": "fatal",
            "app_version": "1.0.0",
            "is_active": True,
            "created_at": "2026-12-23T00:00:00Z",
            "updated_at": "2026-12-23T00:00:00Z",
        }
    )
    alert = app_error_alert(report, include_message=include_message)
    assert CPF not in f"{alert.title} {alert.summary} {alert.details}"
    assert ("failed for" in alert.summary) is include_message
    assert alert.source == AlertSourceEnum.APP_ERROR

"""The alert e-mail subject is one header-safe line (#992).

``EmailAlertChannel.subject`` used to replace only ``\\n``. A title holding
``\\r`` — the ``code`` of an app crash report comes from a public endpoint —
reached ``EmailMessage``, which refuses the ``Subject`` header with
``ValueError``, and the alert was never e-mailed.
"""

from __future__ import annotations

from email.message import EmailMessage

import pytest

from tempest_fastapi_sdk.alerts import (
    AlertNotifier,
    AlertSchema,
    AlertSourceEnum,
    EmailAlertChannel,
    static_recipients,
)
from tempest_fastapi_sdk.utils import EmailUtils
from tempest_fastapi_sdk.utils import email as email_module

HOSTILE_TITLE: str = "App error on ios 1.0: E\r\nBcc: x@evil.test"
"""A title whose ``code`` carries a CR LF and a header after it."""


class CapturedMessages:
    """Stand in for ``aiosmtplib.send``, keeping every message it is handed."""

    def __init__(self) -> None:
        """Start with no message."""
        self.messages: list[EmailMessage] = []

    async def __call__(self, message: EmailMessage, **kwargs: object) -> None:
        """Keep ``message`` instead of sending it.

        Args:
            message (EmailMessage): The assembled message.
            **kwargs (object): Transport options, ignored.
        """
        self.messages.append(message)


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> CapturedMessages:
    """Patch the SMTP transport of the real ``EmailUtils``.

    Args:
        monkeypatch (pytest.MonkeyPatch): Pytest's patcher.

    Returns:
        CapturedMessages: What the mailer handed to the transport.
    """
    fake = CapturedMessages()
    monkeypatch.setattr(email_module._aiosmtplib, "send", fake)
    return fake


def _alert(title: str, environment: str | None = None) -> AlertSchema:
    """Build an alert with ``title``.

    Args:
        title (str): The alert title.
        environment (str | None): The environment label.

    Returns:
        AlertSchema: The alert.
    """
    return AlertSchema(
        source=AlertSourceEnum.APP_ERROR,
        fingerprint="fp-992",
        title=title,
        summary="boom",
        environment=environment,
    )


class TestSubject:
    """Every whitespace run collapses to one space."""

    @pytest.mark.parametrize(
        ("prefix", "title", "environment", "expected"),
        [
            (
                "[ALERT]",
                HOSTILE_TITLE,
                None,
                "[ALERT] App error on ios 1.0: E Bcc: x@evil.test",
            ),
            ("[ALERTA]\n", "boom", None, "[ALERTA] boom"),
            ("[ALERT]", "a\tb\x0bc\x0cd\re", "prod\r\n", "[ALERT] [prod] a b c d e"),
            ("", "  boom  ", None, "boom"),
        ],
    )
    def test_subject_is_a_single_line(
        self, prefix: str, title: str, environment: str | None, expected: str
    ) -> None:
        channel = EmailAlertChannel(
            EmailUtils(host="smtp.test", port=25, from_addr="bot@example.test"),
            subject_prefix=prefix,
        )

        assert channel.subject(_alert(title, environment)) == expected


class TestDelivery:
    """The real mailer accepts the subject, so the alert goes out."""

    async def test_a_hostile_title_is_still_emailed(
        self, captured: CapturedMessages
    ) -> None:
        notifier = AlertNotifier(
            EmailAlertChannel(
                EmailUtils(host="smtp.test", port=25, from_addr="bot@example.test"),
                subject_prefix="[ALERTA]\n",
            ),
            static_recipients(["ops@example.test"]),
        )

        assert await notifier.notify(_alert(HOSTILE_TITLE)) is True
        assert len(captured.messages) == 1
        message = captured.messages[0]
        assert message["Subject"] == "[ALERTA] App error on ios 1.0: E Bcc: x@evil.test"
        assert message["Bcc"] is None

"""The SDK's alert channel: a plain-text e-mail."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from tempest_fastapi_sdk.alerts.schemas import AlertSourceEnum
from tempest_fastapi_sdk.core.alerting import DEFAULT_ALERT_SUBJECT_PREFIX

if TYPE_CHECKING:
    from tempest_fastapi_sdk.alerts.protocols import AdminMailer
    from tempest_fastapi_sdk.alerts.schemas import AlertSchema


class EmailAlertChannel:
    """Send each alert as one plain-text e-mail.

    Plain text on purpose: the body carries an exception message, and
    rendering it as HTML would turn an attacker-shaped message into markup
    in an admin's inbox.

    Attributes:
        subject_prefix (str): Prepended to every subject.
    """

    def __init__(
        self,
        mailer: AdminMailer,
        *,
        subject_prefix: str = DEFAULT_ALERT_SUBJECT_PREFIX,
    ) -> None:
        """Initialize the channel.

        Args:
            mailer (AdminMailer): Sends the message —
                :class:`~tempest_fastapi_sdk.utils.EmailUtils` as is.
            subject_prefix (str): Prepended to every subject
                (``ALERT_SUBJECT_PREFIX``).
        """
        self._mailer: AdminMailer = mailer
        self.subject_prefix: str = subject_prefix

    def subject(self, alert: AlertSchema) -> str:
        """Build the subject line.

        Every run of whitespace — ``\\r`` and ``\\n`` included — collapses
        to one space. The title of an app crash alert carries the ``code`` a
        client sent to a public endpoint, and a ``\\r`` left in it made
        ``EmailMessage`` refuse the ``Subject`` header, so a client could
        keep its own report from being e-mailed (#992).

        Args:
            alert (AlertSchema): The alert.

        Returns:
            str: ``<prefix> [<environment>] <title>``, on one line.
        """
        parts = [self.subject_prefix]
        if alert.environment:
            parts.append(f"[{alert.environment}]")
        parts.append(alert.title)
        return " ".join(" ".join(parts).split())

    def body(self, alert: AlertSchema) -> str:
        """Build the plain-text body.

        Args:
            alert (AlertSchema): The alert.

        Returns:
            str: Summary, labelled details, held-back count and frames.
        """
        lines = [alert.title, "", alert.summary, ""]
        lines.append(f"source: {AlertSourceEnum(alert.source).value}")
        if alert.environment:
            lines.append(f"environment: {alert.environment}")
        lines.append(f"occurred_at: {alert.occurred_at.isoformat()}")
        lines.extend(f"{label}: {value}" for label, value in alert.details.items())
        lines.append(f"fingerprint: {alert.fingerprint}")
        if alert.suppressed:
            lines.append(
                f"suppressed: {alert.suppressed} earlier occurrence(s) "
                "of this fingerprint were not e-mailed"
            )
        if alert.traceback:
            lines.extend(["", "traceback (innermost last):"])
            lines.extend(f"  {frame}" for frame in alert.traceback)
        return "\n".join(lines) + "\n"

    async def send(self, alert: AlertSchema, recipients: Sequence[str], /) -> None:
        """E-mail ``alert`` to ``recipients``.

        Args:
            alert (AlertSchema): The alert.
            recipients (Sequence[str]): Addresses.
        """
        await self._mailer.send(list(recipients), self.subject(alert), self.body(alert))


__all__: list[str] = ["EmailAlertChannel"]

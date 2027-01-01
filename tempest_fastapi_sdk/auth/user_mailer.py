"""Mail for users: only to an address its owner has proven.

:class:`~tempest_fastapi_sdk.utils.EmailUtils` sends to an address and knows
nothing about who is behind it, so nothing stops a service from mailing an
account that never confirmed its e-mail. :class:`UserMailer` takes the user
row instead and applies ``AUTH_EMAIL_VERIFIED_ONLY``.

The mail of the auth flow itself (activation, verification, password reset,
e-mail change and the notice to the previous address) does not go through
here: those messages are what confirms or recovers the account.
"""

from __future__ import annotations

import logging
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from tempest_fastapi_sdk.db.user_model import BaseUserModel
    from tempest_fastapi_sdk.settings import AuthSettings

_LOGGER: logging.Logger = logging.getLogger(__name__)


class UserMailOutcomeEnum(StrEnum):
    """What happened to one message addressed to a user.

    Attributes:
        SENT: The mailer took the message.
        EMAIL_UNVERIFIED: Nothing was sent: the rule is on and the account
            has no ``email_verified_at``.
    """

    SENT = "SENT"
    EMAIL_UNVERIFIED = "EMAIL_UNVERIFIED"


class UserMailTransport(Protocol):
    """What :class:`UserMailer` needs from a mailer.

    :class:`~tempest_fastapi_sdk.utils.EmailUtils` satisfies it as is.
    """

    def send(
        self,
        to: str,
        /,
        *,
        subject: str,
        body: str,
        html: str | None = None,
    ) -> Awaitable[None]:
        """Send one message.

        Args:
            to (str): The recipient.
            subject (str): The subject line.
            body (str): The plain-text body.
            html (str | None): The HTML alternative.

        Returns:
            Awaitable[None]: Completes once the message is handed over.
        """
        ...


def verified_email(user: BaseUserModel) -> str | None:
    """Return the user's address when its ownership was proven.

    Args:
        user (BaseUserModel): The account.

    Returns:
        str | None: ``user.email`` when ``email_verified_at`` is set,
        ``None`` otherwise.
    """
    return user.email if user.email_verified_at is not None else None


class UserMailer:
    """Send mail to users, skipping addresses nobody has proven.

    Attributes:
        verified_only (bool): Whether the rule is on.
    """

    def __init__(self, mailer: UserMailTransport, *, verified_only: bool) -> None:
        """Wrap a mailer.

        Args:
            mailer (UserMailTransport): Sends the message, usually
                :class:`~tempest_fastapi_sdk.utils.EmailUtils`.
            verified_only (bool): ``True`` sends only to accounts with
                ``email_verified_at``. ``False`` sends to every account.
        """
        self._mailer: UserMailTransport = mailer
        self.verified_only: bool = verified_only

    @classmethod
    def from_settings(
        cls, mailer: UserMailTransport, settings: AuthSettings
    ) -> UserMailer:
        """Build the mailer with the rule read from the settings.

        Args:
            mailer (UserMailTransport): Sends the message.
            settings (AuthSettings): Read for ``AUTH_EMAIL_VERIFIED_ONLY``.

        Returns:
            UserMailer: The configured mailer.
        """
        return cls(mailer, verified_only=settings.AUTH_EMAIL_VERIFIED_ONLY)

    def may_send_to(self, user: BaseUserModel) -> bool:
        """Return whether a message to this user would be sent.

        Args:
            user (BaseUserModel): The recipient.

        Returns:
            bool: ``False`` only when the rule is on and the address was
            never proven.
        """
        return not self.verified_only or verified_email(user) is not None

    async def send_to_user(
        self,
        user: BaseUserModel,
        *,
        subject: str,
        body: str,
        html: str | None = None,
    ) -> UserMailOutcomeEnum:
        """Send one message to the user's address, if the rule allows it.

        A skipped message is logged at ``INFO`` with the user's id and
        never the address.

        Args:
            user (BaseUserModel): The recipient.
            subject (str): The subject line.
            body (str): The plain-text body.
            html (str | None): The HTML alternative.

        Returns:
            UserMailOutcomeEnum: ``SENT``, or ``EMAIL_UNVERIFIED`` when
            nothing was sent.

        Raises:
            EmailDeliveryException: When the server refuses the message.
            IntegrationDisabledException: When the mailer is switched off.
        """
        if not self.may_send_to(user):
            _LOGGER.info(
                "mail to user %s skipped: the e-mail address is not verified",
                user.id,
            )
            return UserMailOutcomeEnum.EMAIL_UNVERIFIED
        await self._mailer.send(user.email, subject=subject, body=body, html=html)
        return UserMailOutcomeEnum.SENT


__all__: list[str] = [
    "UserMailOutcomeEnum",
    "UserMailTransport",
    "UserMailer",
    "verified_email",
]

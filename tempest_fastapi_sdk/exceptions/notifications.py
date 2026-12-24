"""Exceptions raised by :mod:`tempest_fastapi_sdk.notifications`."""

from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException


class NotificationNotFoundException(NotFoundException):
    """Raised when a user has no notification with the given id.

    Somebody else's notification answers exactly like an id that never
    existed, so the inbox does not confirm what other users received.
    """

    message: str = "Notification not found"
    code: str = "NOTIFICATION_NOT_FOUND"


class NotificationContentException(AppException):
    """Raised when a notification has nothing readable to say.

    An event without text in the catalog, a placeholder the caller gave no
    value for, or neither a text nor an event. ``details`` names the event
    and the missing parameters. Only a strict
    :meth:`~tempest_fastapi_sdk.notifications.UserNotifier.notify` raises
    it; the default logs it, and nothing is delivered either way.
    """

    status_code: int = 422
    message: str = "The notification has no deliverable text"
    code: str = "NOTIFICATION_CONTENT_INVALID"


__all__: list[str] = [
    "NotificationContentException",
    "NotificationNotFoundException",
]

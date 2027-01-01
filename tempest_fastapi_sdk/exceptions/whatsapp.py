"""What a WhatsApp provider answered, as the exceptions a service raises.

Kept apart from :mod:`tempest_fastapi_sdk.exceptions.integration`, which
re-exports every name here. The attributes are read from ``details``, which is
what :mod:`tempest_integrations.messaging.whatsapp` fills.
"""

from typing import Any, ClassVar

from tempest_integrations.errors import (
    WhatsAppError,
    WhatsAppInvalidRecipientError,
    WhatsAppMediaUnavailableError,
    WhatsAppOutsideWindowError,
    WhatsAppRequestError,
    WhatsAppSendError,
    WhatsAppUnsupportedError,
    WhatsAppWebhookSignatureError,
)

from tempest_fastapi_sdk.exceptions.base import AppException


class WhatsAppException(AppException, WhatsAppError):  # noqa: N818
    """Base of the WhatsApp exceptions (``502``).

    Attributes:
        provider (str): The provider behind the client, such as ``"zap"``.
        account (str): The account, instance or phone number id used.
    """

    status_code: int = 502
    message: str = "The WhatsApp operation failed"
    code: str = "WHATSAPP_ERROR"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "evolution",
        "account": "bot",
    }

    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception and read its attributes from ``details``.

        Args:
            message (str | None): Override the class-level message.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): The context of the failure.
        """
        AppException.__init__(self, message, code=code, details=details)
        self.provider: str = str(self.details.get("provider", ""))
        self.account: str = str(self.details.get("account", ""))


class WhatsAppInvalidRecipientException(  # noqa: N818
    WhatsAppException, WhatsAppInvalidRecipientError
):
    """Raised when the recipient is not a phone number (``400``).

    Attributes:
        to (str): The recipient as the caller gave it.
    """

    status_code: int = 400
    message: str = "The WhatsApp recipient is not a phone number"
    code: str = "WHATSAPP_INVALID_RECIPIENT"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "evolution",
        "account": "bot",
        "to": "not-a-number",
    }

    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception and read its attributes from ``details``.

        Args:
            message (str | None): Override the class-level message.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): The context of the failure.
        """
        super().__init__(message, code=code, details=details)
        self.to: str = str(self.details.get("to", ""))


class WhatsAppMediaUnavailableException(  # noqa: N818
    WhatsAppException, WhatsAppMediaUnavailableError
):
    """Raised when a message's media cannot be had (``404``).

    Attributes:
        message_id (str): The message whose media was asked for.
    """

    status_code: int = 404
    message: str = "The media of the WhatsApp message is not available"
    code: str = "WHATSAPP_MEDIA_UNAVAILABLE"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "evolution",
        "account": "bot",
        "message_id": "3EB0",
    }

    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception and read its attributes from ``details``.

        Args:
            message (str | None): Override the class-level message.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): The context of the failure.
        """
        super().__init__(message, code=code, details=details)
        self.message_id: str = str(self.details.get("message_id", ""))


class WhatsAppSendException(WhatsAppException, WhatsAppSendError):  # noqa: N818
    """Raised when the provider refused or failed a send (``502``).

    Attributes:
        upstream_status (int | None): The provider's HTTP status.
        provider_code (str): The provider's own error code.
        reason (str): Short failure detail.
    """

    status_code: int = 502
    message: str = "The WhatsApp message could not be sent"
    code: str = "WHATSAPP_SEND_FAILED"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "cloud_api",
        "account": "1",
        "upstream_status": 400,
        "provider_code": "100",
        "reason": "refused",
    }

    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception and read its attributes from ``details``.

        Args:
            message (str | None): Override the class-level message.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): The context of the failure.
        """
        super().__init__(message, code=code, details=details)
        self.upstream_status: int | None = self.details.get("upstream_status")
        self.provider_code: str = str(self.details.get("provider_code", ""))
        self.reason: str = str(self.details.get("reason", ""))


class WhatsAppOutsideWindowException(WhatsAppSendException, WhatsAppOutsideWindowError):  # noqa: N818
    """Raised when the 24-hour customer service window is closed (``502``).

    Repeating the same send cannot succeed.
    """

    status_code: int = 502
    message: str = "The 24-hour WhatsApp messaging window is closed"
    code: str = "WHATSAPP_OUTSIDE_WINDOW"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "cloud_api",
        "account": "1",
        "upstream_status": 400,
        "provider_code": "131047",
        "reason": "",
    }


class WhatsAppRequestException(WhatsAppException, WhatsAppRequestError):  # noqa: N818
    """Raised when a status or media read failed (``502``).

    Attributes:
        upstream_status (int | None): The provider's HTTP status.
        reason (str): Short failure detail.
    """

    status_code: int = 502
    message: str = "The WhatsApp provider request failed"
    code: str = "WHATSAPP_REQUEST_FAILED"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "evolution",
        "account": "bot",
        "upstream_status": 500,
        "reason": "boom",
    }

    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception and read its attributes from ``details``.

        Args:
            message (str | None): Override the class-level message.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): The context of the failure.
        """
        super().__init__(message, code=code, details=details)
        self.upstream_status: int | None = self.details.get("upstream_status")
        self.reason: str = str(self.details.get("reason", ""))


class WhatsAppUnsupportedException(WhatsAppException, WhatsAppUnsupportedError):  # noqa: N818
    """Raised when the provider lacks the capability asked for (``501``).

    Attributes:
        capability (str): The missing capability.
    """

    status_code: int = 501
    message: str = "The WhatsApp provider does not support this operation"
    code: str = "WHATSAPP_UNSUPPORTED"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "evolution",
        "account": "bot",
        "capability": "send_location",
    }

    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception and read its attributes from ``details``.

        Args:
            message (str | None): Override the class-level message.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): The context of the failure.
        """
        super().__init__(message, code=code, details=details)
        self.capability: str = str(self.details.get("capability", ""))


class WhatsAppWebhookSignatureException(  # noqa: N818
    WhatsAppException, WhatsAppWebhookSignatureError
):
    """Raised when a webhook is not proven to come from the provider (``401``).

    Neither the secret nor the received header is in ``details``.
    """

    status_code: int = 401
    message: str = "The WhatsApp webhook signature is missing or invalid"
    code: str = "WHATSAPP_WEBHOOK_SIGNATURE"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "cloud_api",
        "account": "1",
    }


__all__: list[str] = [
    "WhatsAppException",
    "WhatsAppInvalidRecipientException",
    "WhatsAppMediaUnavailableException",
    "WhatsAppOutsideWindowException",
    "WhatsAppRequestException",
    "WhatsAppSendException",
    "WhatsAppUnsupportedException",
    "WhatsAppWebhookSignatureException",
]

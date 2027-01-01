"""What Instagram answered, as the exceptions a service raises.

Kept apart from :mod:`tempest_fastapi_sdk.exceptions.integration`, which
re-exports every name here.
"""

from typing import Any, ClassVar

from tempest_integrations.errors import (
    InstagramApiError,
    InstagramForbiddenError,
    InstagramMediaProcessingError,
    InstagramRateLimitError,
    InstagramUnauthorizedError,
)

from tempest_fastapi_sdk.exceptions.base import AppException


class InstagramApiException(AppException, InstagramApiError):  # noqa: N818
    """Raised when Instagram's API or OAuth endpoint refuses a call (``502``).

    The text Meta writes is not copied: some of its messages quote the access
    token. ``details`` keeps the numbers that identify the problem.

    Attributes:
        upstream_status (int | None): Instagram's HTTP status, or ``None``
            when no response arrived.
        reason (str | None): Machine-readable classification.
        error_code (int | None): Meta's ``error.code``.
        error_subcode (int | None): Meta's ``error.error_subcode``.
        fbtrace_id (str | None): Identifier Meta's support asks for.
        retry_after (float | None): Seconds until the limit ends, when Meta
            informs it.
        container_id (str | None): The media container involved, when there is
            one.
    """

    status_code: int = 502
    message: str = "Instagram refused the request"
    code: str = "INSTAGRAM_API_ERROR"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 500,
        "reason": "upstream_error",
    }

    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        upstream_status: int | None = None,
        reason: str | None = None,
        error_code: int | None = None,
        error_subcode: int | None = None,
        fbtrace_id: str | None = None,
        retry_after: float | None = None,
        container_id: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Args:
            message (str | None): Override the class-level message.
            upstream_status (int | None): Instagram's HTTP status.
            reason (str | None): Machine-readable classification.
            error_code (int | None): Meta's ``error.code``.
            error_subcode (int | None): Meta's ``error.error_subcode``.
            fbtrace_id (str | None): Meta's trace identifier.
            retry_after (float | None): Seconds until the limit ends.
            container_id (str | None): The media container involved.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form: the
                attributes are read from it and the arguments above ignored.
        """
        context: dict[str, Any] = dict(details or {})
        if details is None:
            optional: dict[str, Any] = {
                "error_code": error_code,
                "error_subcode": error_subcode,
                "fbtrace_id": fbtrace_id,
                "retry_after": retry_after,
                "container_id": container_id,
            }
            context = {"status": upstream_status, "reason": reason}
            context.update(
                {name: value for name, value in optional.items() if value is not None}
            )
        self.upstream_status: int | None = context.get("status")
        self.reason: str | None = context.get("reason")
        self.error_code: int | None = context.get("error_code")
        self.error_subcode: int | None = context.get("error_subcode")
        self.fbtrace_id: str | None = context.get("fbtrace_id")
        self.retry_after: float | None = context.get("retry_after")
        self.container_id: str | None = context.get("container_id")
        super().__init__(message=message, code=code, details=context)


class InstagramUnauthorizedException(InstagramApiException, InstagramUnauthorizedError):  # noqa: N818
    """Raised when the access token is invalid, revoked or expired.

    Answers ``502`` rather than ``401`` so an expired Instagram token is not
    mistaken by the end user's client for their own session expiring.
    """

    status_code: int = 502
    message: str = "Instagram rejected or expired the access token"
    code: str = "INSTAGRAM_UNAUTHORIZED"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 400,
        "reason": "unauthorized",
        "error_code": 190,
    }


class InstagramForbiddenException(InstagramApiException, InstagramForbiddenError):  # noqa: N818
    """Raised when the token lacks a permission or the account is restricted."""

    status_code: int = 502
    message: str = "Instagram denied the request due to missing permissions"
    code: str = "INSTAGRAM_FORBIDDEN"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 403,
        "reason": "forbidden",
        "error_code": 10,
    }


class InstagramRateLimitException(InstagramApiException, InstagramRateLimitError):  # noqa: N818
    """Raised on a call limit or on the 24-hour publishing limit (``503``).

    ``details["reason"]`` is ``"publishing_limit"`` for the second one.
    """

    status_code: int = 503
    message: str = "Instagram's limit was reached"
    code: str = "INSTAGRAM_RATE_LIMITED"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 400,
        "reason": "publishing_limit",
        "error_code": 9,
        "error_subcode": 2207042,
    }


class InstagramMediaProcessingException(  # noqa: N818
    InstagramApiException, InstagramMediaProcessingError
):
    """Raised when Instagram cannot fetch or process the media.

    With ``details["reason"]`` equal to ``"processing_timeout"`` the container
    may still finish: waiting on ``container_id`` again resumes it.
    """

    status_code: int = 502
    message: str = "Instagram could not process the media"
    code: str = "INSTAGRAM_MEDIA_PROCESSING_ERROR"
    details_example: ClassVar[dict[str, Any]] = {
        "status": None,
        "reason": "unsupported_video_format",
        "error_subcode": 2207026,
        "container_id": "17900000000000001",
    }


__all__: list[str] = [
    "InstagramApiException",
    "InstagramForbiddenException",
    "InstagramMediaProcessingException",
    "InstagramRateLimitException",
    "InstagramUnauthorizedException",
]

"""What LinkedIn answered, as the exceptions a service raises.

Kept apart from :mod:`tempest_fastapi_sdk.exceptions.integration`, which
re-exports every name here.
"""

from typing import Any, ClassVar, overload

from tempest_integrations.errors import (
    LinkedInApiError,
    LinkedInForbiddenError,
    LinkedInRateLimitError,
    LinkedInUnauthorizedError,
)

from tempest_fastapi_sdk.exceptions.base import AppException


class LinkedInApiException(AppException, LinkedInApiError):  # noqa: N818
    """Raised when LinkedIn's API or OAuth endpoint refuses a call.

    :mod:`tempest_fastapi_sdk.integrations.social.linkedin` raises this
    hierarchy for every non-2xx or transport failure. ``details`` carries
    the upstream HTTP status in ``details["status"]`` (``None`` when the
    request never reached LinkedIn) and a machine-readable classification
    or upstream error code in ``details["reason"]``. When LinkedIn returns
    a numeric ``serviceErrorCode`` or a ``Retry-After`` header, they are
    attached as ``details["service_error_code"]`` and
    ``details["retry_after"]`` respectively.

    It answers ``502`` because the caller's request reached this service
    fine and the downstream social API failed. Access tokens and client
    secrets never appear in the message or ``details``.

    Attributes:
        upstream_status (int | None): LinkedIn's HTTP status, or ``None``.
        reason (str | None): Classification or upstream error code.
        service_error_code (int | None): LinkedIn's ``serviceErrorCode``,
            when present in the JSON error payload.
        retry_after (float | None): Seconds from the ``Retry-After``
            header when numeric, or ``None``.
    """

    status_code: int = 502
    message: str = "LinkedIn refused the request"
    code: str = "LINKEDIN_API_ERROR"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 500,
        "reason": "upstream_error",
    }

    @overload
    def __init__(
        self,
        *,
        upstream_status: int | None,
        reason: str | None = None,
        service_error_code: int | None = None,
        retry_after: float | None = None,
        message: str | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        text: str | None = None,
        *,
        upstream_status: int | None = None,
        reason: str | None = None,
        service_error_code: int | None = None,
        retry_after: float | None = None,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            text (str | None): The message, passed positionally.
            upstream_status (int | None): LinkedIn's HTTP status, or
                ``None`` for a transport failure.
            reason (str | None): Machine-readable classification or
                upstream error code.
            service_error_code (int | None): LinkedIn's numeric
                ``serviceErrorCode``, when present.
            retry_after (float | None): Numeric ``Retry-After`` value in
                seconds, when present.
            message (str | None): Optional human-readable override.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``status``, ``reason``, ``service_error_code``
                and ``retry_after``.
        """
        context: dict[str, Any] = dict(details or {})
        if details is None:
            context = {"status": upstream_status, "reason": reason}
            if service_error_code is not None:
                context["service_error_code"] = service_error_code
            if retry_after is not None:
                context["retry_after"] = retry_after
        self.upstream_status: int | None = context.get("status")
        self.reason: str | None = context.get("reason")
        self.service_error_code: int | None = context.get("service_error_code")
        self.retry_after: float | None = context.get("retry_after")
        super().__init__(
            message=message if message is not None else text,
            code=code,
            details=context,
        )


class LinkedInUnauthorizedException(LinkedInApiException, LinkedInUnauthorizedError):  # noqa: N818
    """Raised when LinkedIn answers ``401`` (invalid or expired token).

    Subclasses :class:`LinkedInApiException`, so ``except
    LinkedInApiException`` still catches it. Keeps ``status_code = 502``
    rather than ``401`` so a downstream LinkedIn token expiration is not
    mistaken by the end user's client for their own session expiring.
    """

    status_code: int = 502
    message: str = "LinkedIn rejected or expired the access token"
    code: str = "LINKEDIN_UNAUTHORIZED"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 401,
        "reason": "unauthorized",
    }

    @overload
    def __init__(
        self,
        *,
        reason: str | None = "unauthorized",
        service_error_code: int | None = None,
        message: str | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        text: str | None = None,
        *,
        reason: str | None = "unauthorized",
        service_error_code: int | None = None,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            text (str | None): The message, passed positionally.
            reason (str | None): Upstream error code or ``"unauthorized"``.
            service_error_code (int | None): LinkedIn's numeric
                ``serviceErrorCode``, when present.
            message (str | None): Optional human-readable override.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``status``, ``reason``, ``service_error_code``
                and ``retry_after``.
        """
        if details is None:
            details = {"status": 401, "reason": reason or "unauthorized"}
            if service_error_code is not None:
                details["service_error_code"] = service_error_code
        super().__init__(
            message if message is not None else text, code=code, details=details
        )


class LinkedInForbiddenException(LinkedInApiException, LinkedInForbiddenError):  # noqa: N818
    """Raised when LinkedIn answers ``403`` (missing scope or permission).

    Typical causes are publishing on behalf of an organization without
    ``w_organization_social`` approved, or posting to an author URN the
    token owner cannot administer.
    """

    status_code: int = 502
    message: str = "LinkedIn denied the request due to missing permissions or scopes"
    code: str = "LINKEDIN_FORBIDDEN"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 403,
        "reason": "forbidden",
    }

    @overload
    def __init__(
        self,
        *,
        reason: str | None = "forbidden",
        service_error_code: int | None = None,
        message: str | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        text: str | None = None,
        *,
        reason: str | None = "forbidden",
        service_error_code: int | None = None,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            text (str | None): The message, passed positionally.
            reason (str | None): Upstream error code or ``"forbidden"``.
            service_error_code (int | None): LinkedIn's numeric
                ``serviceErrorCode``, when present.
            message (str | None): Optional human-readable override.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``status``, ``reason``, ``service_error_code``
                and ``retry_after``.
        """
        if details is None:
            details = {"status": 403, "reason": reason or "forbidden"}
            if service_error_code is not None:
                details["service_error_code"] = service_error_code
        super().__init__(
            message if message is not None else text, code=code, details=details
        )


class LinkedInRateLimitException(LinkedInApiException, LinkedInRateLimitError):  # noqa: N818
    """Raised when LinkedIn answers ``429`` (rate limit exceeded).

    Answers ``503`` to signal a transient upstream throttle; when LinkedIn
    supplies a numeric ``Retry-After`` header, it is preserved in
    :attr:`retry_after` and ``details["retry_after"]``.
    """

    status_code: int = 503
    message: str = "LinkedIn rate limit reached; try again later"
    code: str = "LINKEDIN_RATE_LIMITED"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 429,
        "reason": "rate_limited",
        "retry_after": 60.0,
    }

    @overload
    def __init__(
        self,
        *,
        reason: str | None = "rate_limited",
        service_error_code: int | None = None,
        retry_after: float | None = None,
        message: str | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        text: str | None = None,
        *,
        reason: str | None = "rate_limited",
        service_error_code: int | None = None,
        retry_after: float | None = None,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            text (str | None): The message, passed positionally.
            reason (str | None): Upstream error code or ``"rate_limited"``.
            service_error_code (int | None): LinkedIn's numeric
                ``serviceErrorCode``, when present.
            retry_after (float | None): Numeric ``Retry-After`` seconds,
                when supplied by LinkedIn.
            message (str | None): Optional human-readable override.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``status``, ``reason``, ``service_error_code``
                and ``retry_after``.
        """
        if details is None:
            details = {"status": 429, "reason": reason or "rate_limited"}
            if service_error_code is not None:
                details["service_error_code"] = service_error_code
            if retry_after is not None:
                details["retry_after"] = retry_after
        super().__init__(
            message if message is not None else text, code=code, details=details
        )


__all__: list[str] = [
    "LinkedInApiException",
    "LinkedInForbiddenException",
    "LinkedInRateLimitException",
    "LinkedInUnauthorizedException",
]

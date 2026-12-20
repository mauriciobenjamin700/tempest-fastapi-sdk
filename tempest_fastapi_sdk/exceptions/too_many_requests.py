"""429 Too Many Requests exception."""

from typing import Any

from tempest_common.errors import TooManyRequestsError

from tempest_fastapi_sdk.exceptions.base import AppException


def _retry_after_from(details: dict[str, Any]) -> int | None:
    """Read the cooldown ``make_error`` carries in ``details``.

    Args:
        details (dict[str, Any]): The exception's context.

    Returns:
        int | None: ``details["retry_after_seconds"]`` when it is an
        integer (a ``bool`` is not), else ``None``.
    """
    value: object = details.get("retry_after_seconds")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


class TooManyRequestsException(AppException, TooManyRequestsError):  # noqa: N818
    """Raised when a client exceeds a rate limit or attempt budget.

    Carries an optional ``Retry-After`` header (seconds) and mirrors
    the same value under ``details["retry_after_seconds"]`` so clients
    can back off without parsing headers. Used by
    :class:`tempest_fastapi_sdk.utils.AttemptThrottle` and suitable for
    any throttled flow (login, OTP, code verification).

    Also a :class:`tempest_common.errors.TooManyRequestsError` (#1104), so code
    without a web framework catches it with ``except TooManyRequestsError``, and
    ``tempest_common.errors.make_error(TooManyRequestsError, ...)`` builds this
    class once :mod:`tempest_fastapi_sdk.exceptions` is imported.
    """

    status_code: int = 429
    message: str = "Too many requests"
    code: str = "TOO_MANY_REQUESTS"

    def __init__(
        self,
        message: str | None = None,
        *,
        retry_after_seconds: int | None = None,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        code: str | None = None,
    ) -> None:
        """Initialize the exception.

        Args:
            message (str | None): Override the class-level message.
            retry_after_seconds (int | None): Cooldown in seconds. When
                given, sets the ``Retry-After`` header and adds
                ``retry_after_seconds`` to ``details`` (unless already
                provided by the caller). When omitted, an integer
                ``details["retry_after_seconds"]`` sets the header instead:
                that is the only way ``tempest_common.errors.make_error``
                passes the cooldown, and the attempt throttle of
                ``tempest-common`` (re-exported as
                :class:`~tempest_fastapi_sdk.utils.AttemptThrottle`) raises
                through it, this class or the subclass given as
                ``exception=``.
            details (dict[str, Any] | None): Structured context.
            headers (dict[str, str] | None): Extra response headers;
                merged with the ``Retry-After`` header when applicable.
            code (str | None): Override the class-level ``code`` on this
                instance only. Accepted so
                ``tempest_common.errors.make_error``, which passes
                ``code=`` and ``details=``, can build this class.
        """
        merged_details: dict[str, Any] = dict(details or {})
        merged_headers: dict[str, str] = dict(headers or {})
        if retry_after_seconds is None:
            retry_after_seconds = _retry_after_from(merged_details)
        if retry_after_seconds is not None:
            merged_details.setdefault(
                "retry_after_seconds",
                retry_after_seconds,
            )
            merged_headers.setdefault(
                "Retry-After",
                str(retry_after_seconds),
            )
        super().__init__(
            message=message,
            code=code,
            details=merged_details,
            headers=merged_headers or None,
        )


__all__: list[str] = [
    "TooManyRequestsException",
]

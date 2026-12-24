"""Internal error translation from LinkedIn HTTP responses to SDK exceptions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, NoReturn

if TYPE_CHECKING:
    import httpx


def _parse_retry_after(value: str | None) -> float | None:
    """Parse a numeric ``Retry-After`` header value in seconds.

    Args:
        value (str | None): Raw header value, or ``None``.

    Returns:
        float | None: Non-negative delay in seconds, or ``None`` when
        absent or non-numeric.
    """
    if value is None:
        return None
    stripped: str = value.strip()
    if not stripped:
        return None
    try:
        seconds: float = float(stripped)
    except ValueError:
        return None
    if seconds < 0:
        return None
    return seconds


def _extract_error_fields(
    response: httpx.Response,
) -> tuple[str | None, int | None, str | None]:
    """Read LinkedIn's structured JSON error fields when present.

    Handles both REST API error envelopes
    (``{"status": 403, "serviceErrorCode": 100, "code": "ACCESS_DENIED",
    "message": "..."}``) and OAuth 2.0 error envelopes
    (``{"error": "invalid_grant", "error_description": "..."}``).

    Args:
        response (httpx.Response): Non-2xx response returned by LinkedIn.

    Returns:
        tuple[str | None, int | None, str | None]: ``(reason,
        service_error_code, upstream_message)``.
    """
    try:
        body: object = response.json()
    except ValueError:
        return None, None, None
    if not isinstance(body, Mapping):
        return None, None, None

    raw_reason: object = body.get("code") or body.get("error")
    reason: str | None = (
        raw_reason.strip()
        if isinstance(raw_reason, str) and raw_reason.strip()
        else None
    )

    raw_service_code: object = body.get("serviceErrorCode")
    service_error_code: int | None = (
        raw_service_code
        if isinstance(raw_service_code, int) and not isinstance(raw_service_code, bool)
        else None
    )

    raw_message: object = body.get("message") or body.get("error_description")
    upstream_message: str | None = (
        raw_message.strip()
        if isinstance(raw_message, str) and raw_message.strip()
        else None
    )
    return reason, service_error_code, upstream_message


def raise_for_linkedin_response(response: httpx.Response) -> NoReturn:
    """Translate a non-2xx LinkedIn response into a typed SDK exception.

    Args:
        response (httpx.Response): Non-2xx response from LinkedIn's REST or
            OAuth endpoints.

    Raises:
        LinkedInUnauthorizedException: When ``response.status_code == 401``.
        LinkedInForbiddenException: When ``response.status_code == 403``.
        LinkedInRateLimitException: When ``response.status_code == 429``.
        LinkedInApiException: For every other non-2xx HTTP status.
    """
    from tempest_fastapi_sdk.exceptions.integration import (
        LinkedInApiException,
        LinkedInForbiddenException,
        LinkedInRateLimitException,
        LinkedInUnauthorizedException,
    )

    status: int = response.status_code
    reason, service_error_code, upstream_message = _extract_error_fields(response)

    if status == 401:
        raise LinkedInUnauthorizedException(
            reason=reason or "unauthorized",
            service_error_code=service_error_code,
            message=upstream_message,
        )
    if status == 403:
        raise LinkedInForbiddenException(
            reason=reason or "forbidden",
            service_error_code=service_error_code,
            message=upstream_message,
        )
    if status == 429:
        retry_after: float | None = _parse_retry_after(
            response.headers.get("retry-after")
        )
        raise LinkedInRateLimitException(
            reason=reason or "rate_limited",
            service_error_code=service_error_code,
            retry_after=retry_after,
            message=upstream_message,
        )
    raise LinkedInApiException(
        upstream_status=status,
        reason=reason or "upstream_error",
        service_error_code=service_error_code,
        message=upstream_message,
    )


__all__: list[str] = ["raise_for_linkedin_response"]

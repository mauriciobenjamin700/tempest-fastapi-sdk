"""An error raised by ``tempest-integrations`` is still the SDK's exception.

``tempest_fastapi_sdk.integrations`` re-exports a package that knows no
FastAPI. A service keeps catching the class it caught before, with the same
status, ``code``, message, ``details`` and attributes, and the exception
handler answers the same body.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from tempest_common.errors import TempestError
from tempest_integrations import errors

import tempest_fastapi_sdk.integrations  # noqa: F401
from tempest_fastapi_sdk.exceptions import (
    ApifyRequestException,
    AppException,
    GmapsScraperJobError,
    GoogleDriveAuthRevokedException,
    GoogleDriveException,
    GooglePlacesException,
    InstagramApiException,
    InstagramForbiddenException,
    InstagramMediaProcessingException,
    InstagramRateLimitException,
    InstagramUnauthorizedException,
    LinkedInApiException,
    LinkedInForbiddenException,
    LinkedInRateLimitException,
    LinkedInUnauthorizedException,
    PayoutRejectedException,
    PixCreateException,
    PixCreateExhaustedException,
    PixCreateInvalidException,
    PixCreateRejectedException,
    PixCreateUnavailableException,
    PixCreateUncertainException,
    PixRefundExceedsBalanceException,
    PixRefundReferenceConflictException,
    WhatsAppInvalidRecipientException,
    WhatsAppMediaUnavailableException,
    WhatsAppOutsideWindowException,
    WhatsAppRequestException,
    WhatsAppSendException,
    WhatsAppUnsupportedException,
    WhatsAppWebhookSignatureException,
)

CASES: list[Any] = [
    pytest.param(
        lambda: errors.ApifyRequestError.build(
            upstream_status=402, actor_id="a~b", detail="no credit"
        ),
        lambda: ApifyRequestException(
            upstream_status=402, actor_id="a~b", detail="no credit"
        ),
        502,
        "APIFY_REQUEST_FAILED",
        {"upstream_status": 402, "actor_id": "a~b", "upstream_detail": "no credit"},
        id="apify",
    ),
    pytest.param(
        lambda: errors.GmapsScraperJobError.build(
            job_id="j1", status="failed", reason="timeout"
        ),
        lambda: GmapsScraperJobError(job_id="j1", status="failed", reason="timeout"),
        502,
        "GMAPS_SCRAPER_JOB_ERROR",
        {"job_id": "j1", "status": "failed", "reason": "timeout"},
        id="gmaps-scraper",
    ),
    pytest.param(
        lambda: errors.GooglePlacesError.build(upstream_status=403, reason="DENIED"),
        lambda: GooglePlacesException(upstream_status=403, reason="DENIED"),
        502,
        "GOOGLE_PLACES_ERROR",
        {"upstream_status": 403, "reason": "DENIED"},
        id="google-places",
    ),
    pytest.param(
        lambda: errors.GoogleDriveError.build(upstream_status=404, reason="notFound"),
        lambda: GoogleDriveException(upstream_status=404, reason="notFound"),
        502,
        "GOOGLE_DRIVE_ERROR",
        {"upstream_status": 404, "reason": "notFound"},
        id="google-drive",
    ),
    pytest.param(
        errors.GoogleDriveAuthRevokedError.build,
        GoogleDriveAuthRevokedException,
        502,
        "GOOGLE_DRIVE_AUTH_REVOKED",
        {"upstream_status": 400, "reason": "invalid_grant"},
        id="google-drive-revoked",
    ),
    pytest.param(
        lambda: errors.InstagramApiError.build(
            upstream_status=400,
            reason="r",
            error_code=9,
            error_subcode=2207042,
            fbtrace_id="t",
            retry_after=3.0,
            container_id="5",
        ),
        lambda: InstagramApiException(
            upstream_status=400,
            reason="r",
            error_code=9,
            error_subcode=2207042,
            fbtrace_id="t",
            retry_after=3.0,
            container_id="5",
        ),
        502,
        "INSTAGRAM_API_ERROR",
        {
            "upstream_status": 400,
            "reason": "r",
            "error_code": 9,
            "error_subcode": 2207042,
            "fbtrace_id": "t",
            "retry_after": 3.0,
            "container_id": "5",
        },
        id="instagram",
    ),
    pytest.param(
        lambda: errors.InstagramForbiddenError.build(
            upstream_status=400,
            reason="r",
            error_code=9,
            error_subcode=2207042,
            fbtrace_id="t",
            retry_after=3.0,
            container_id="5",
        ),
        lambda: InstagramForbiddenException(
            upstream_status=400,
            reason="r",
            error_code=9,
            error_subcode=2207042,
            fbtrace_id="t",
            retry_after=3.0,
            container_id="5",
        ),
        502,
        "INSTAGRAM_FORBIDDEN",
        {
            "upstream_status": 400,
            "reason": "r",
            "error_code": 9,
            "error_subcode": 2207042,
            "fbtrace_id": "t",
            "retry_after": 3.0,
            "container_id": "5",
        },
        id="instagram-forbidden",
    ),
    pytest.param(
        lambda: errors.InstagramMediaProcessingError.build(
            upstream_status=400,
            reason="r",
            error_code=9,
            error_subcode=2207042,
            fbtrace_id="t",
            retry_after=3.0,
            container_id="5",
        ),
        lambda: InstagramMediaProcessingException(
            upstream_status=400,
            reason="r",
            error_code=9,
            error_subcode=2207042,
            fbtrace_id="t",
            retry_after=3.0,
            container_id="5",
        ),
        502,
        "INSTAGRAM_MEDIA_PROCESSING_ERROR",
        {
            "upstream_status": 400,
            "reason": "r",
            "error_code": 9,
            "error_subcode": 2207042,
            "fbtrace_id": "t",
            "retry_after": 3.0,
            "container_id": "5",
        },
        id="instagram-media",
    ),
    pytest.param(
        lambda: errors.InstagramRateLimitError.build(
            upstream_status=400,
            reason="r",
            error_code=9,
            error_subcode=2207042,
            fbtrace_id="t",
            retry_after=3.0,
            container_id="5",
        ),
        lambda: InstagramRateLimitException(
            upstream_status=400,
            reason="r",
            error_code=9,
            error_subcode=2207042,
            fbtrace_id="t",
            retry_after=3.0,
            container_id="5",
        ),
        503,
        "INSTAGRAM_RATE_LIMITED",
        {
            "upstream_status": 400,
            "reason": "r",
            "error_code": 9,
            "error_subcode": 2207042,
            "fbtrace_id": "t",
            "retry_after": 3.0,
            "container_id": "5",
        },
        id="instagram-rate-limit",
    ),
    pytest.param(
        lambda: errors.InstagramUnauthorizedError.build(
            upstream_status=400,
            reason="r",
            error_code=9,
            error_subcode=2207042,
            fbtrace_id="t",
            retry_after=3.0,
            container_id="5",
        ),
        lambda: InstagramUnauthorizedException(
            upstream_status=400,
            reason="r",
            error_code=9,
            error_subcode=2207042,
            fbtrace_id="t",
            retry_after=3.0,
            container_id="5",
        ),
        502,
        "INSTAGRAM_UNAUTHORIZED",
        {
            "upstream_status": 400,
            "reason": "r",
            "error_code": 9,
            "error_subcode": 2207042,
            "fbtrace_id": "t",
            "retry_after": 3.0,
            "container_id": "5",
        },
        id="instagram-unauthorized",
    ),
    pytest.param(
        lambda: errors.WhatsAppInvalidRecipientError.build(
            **{"provider": "zap", "account": "a", "to": "x"}
        ),
        lambda: WhatsAppInvalidRecipientException(
            details={"provider": "zap", "account": "a", "to": "x"}
        ),
        400,
        "WHATSAPP_INVALID_RECIPIENT",
        {"provider": "zap", "account": "a", "to": "x"},
        id="whatsapp_invalid_recipient",
    ),
    pytest.param(
        lambda: errors.WhatsAppMediaUnavailableError.build(
            **{"provider": "zap", "account": "a", "message_id": "m"}
        ),
        lambda: WhatsAppMediaUnavailableException(
            details={"provider": "zap", "account": "a", "message_id": "m"}
        ),
        404,
        "WHATSAPP_MEDIA_UNAVAILABLE",
        {"provider": "zap", "account": "a", "message_id": "m"},
        id="whatsapp_media_unavailable",
    ),
    pytest.param(
        lambda: errors.WhatsAppSendError.build(
            **{
                "provider": "zap",
                "account": "a",
                "upstream_status": 400,
                "provider_code": "1",
                "reason": "r",
            }
        ),
        lambda: WhatsAppSendException(
            details={
                "provider": "zap",
                "account": "a",
                "upstream_status": 400,
                "provider_code": "1",
                "reason": "r",
            }
        ),
        502,
        "WHATSAPP_SEND_FAILED",
        {
            "provider": "zap",
            "account": "a",
            "upstream_status": 400,
            "provider_code": "1",
            "reason": "r",
        },
        id="whatsapp_send_failed",
    ),
    pytest.param(
        lambda: errors.WhatsAppOutsideWindowError.build(
            **{
                "provider": "zap",
                "account": "a",
                "upstream_status": 400,
                "provider_code": "131047",
                "reason": "",
            }
        ),
        lambda: WhatsAppOutsideWindowException(
            details={
                "provider": "zap",
                "account": "a",
                "upstream_status": 400,
                "provider_code": "131047",
                "reason": "",
            }
        ),
        502,
        "WHATSAPP_OUTSIDE_WINDOW",
        {
            "provider": "zap",
            "account": "a",
            "upstream_status": 400,
            "provider_code": "131047",
            "reason": "",
        },
        id="whatsapp_outside_window",
    ),
    pytest.param(
        lambda: errors.WhatsAppRequestError.build(
            **{"provider": "zap", "account": "a", "upstream_status": 500, "reason": "r"}
        ),
        lambda: WhatsAppRequestException(
            details={
                "provider": "zap",
                "account": "a",
                "upstream_status": 500,
                "reason": "r",
            }
        ),
        502,
        "WHATSAPP_REQUEST_FAILED",
        {"provider": "zap", "account": "a", "upstream_status": 500, "reason": "r"},
        id="whatsapp_request_failed",
    ),
    pytest.param(
        lambda: errors.WhatsAppUnsupportedError.build(
            **{"provider": "zap", "account": "a", "capability": "c"}
        ),
        lambda: WhatsAppUnsupportedException(
            details={"provider": "zap", "account": "a", "capability": "c"}
        ),
        501,
        "WHATSAPP_UNSUPPORTED",
        {"provider": "zap", "account": "a", "capability": "c"},
        id="whatsapp_unsupported",
    ),
    pytest.param(
        lambda: errors.WhatsAppWebhookSignatureError.build(
            **{"provider": "zap", "account": "a"}
        ),
        lambda: WhatsAppWebhookSignatureException(
            details={"provider": "zap", "account": "a"}
        ),
        401,
        "WHATSAPP_WEBHOOK_SIGNATURE",
        {"provider": "zap", "account": "a"},
        id="whatsapp_webhook_signature",
    ),
    pytest.param(
        lambda: errors.LinkedInApiError.build(
            upstream_status=500, reason="boom", service_error_code=7, retry_after=2.0
        ),
        lambda: LinkedInApiException(
            upstream_status=500, reason="boom", service_error_code=7, retry_after=2.0
        ),
        502,
        "LINKEDIN_API_ERROR",
        {
            "upstream_status": 500,
            "reason": "boom",
            "service_error_code": 7,
            "retry_after": 2.0,
        },
        id="linkedin",
    ),
    pytest.param(
        errors.LinkedInUnauthorizedError.build,
        LinkedInUnauthorizedException,
        502,
        "LINKEDIN_UNAUTHORIZED",
        {"upstream_status": 401, "reason": "unauthorized"},
        id="linkedin-unauthorized",
    ),
    pytest.param(
        errors.LinkedInForbiddenError.build,
        LinkedInForbiddenException,
        502,
        "LINKEDIN_FORBIDDEN",
        {"upstream_status": 403, "reason": "forbidden"},
        id="linkedin-forbidden",
    ),
    pytest.param(
        lambda: errors.LinkedInRateLimitError.build(retry_after=30.0),
        lambda: LinkedInRateLimitException(retry_after=30.0),
        503,
        "LINKEDIN_RATE_LIMITED",
        {"upstream_status": 429, "reason": "rate_limited", "retry_after": 30.0},
        id="linkedin-rate-limit",
    ),
    pytest.param(
        lambda: errors.PixCreateError.build("openpix", "o1", upstream_status=418),
        lambda: PixCreateException.build("openpix", "o1", upstream_status=418),
        502,
        "PIX_CREATE_FAILED",
        {"provider": "openpix", "reference": "o1", "upstream_status": 418},
        id="pix-create-base",
    ),
    pytest.param(
        lambda: errors.PixCreateExhaustedError.build(
            "openpix", "o1", upstream_status=418
        ),
        lambda: PixCreateExhaustedException.build("openpix", "o1", upstream_status=418),
        503,
        "PIX_CREATE_EXHAUSTED",
        {"provider": "openpix", "reference": "o1", "upstream_status": 418},
        id="pix-create-exhausted",
    ),
    pytest.param(
        lambda: errors.PixCreateInvalidError.build(
            "openpix", "o1", upstream_status=418
        ),
        lambda: PixCreateInvalidException.build("openpix", "o1", upstream_status=418),
        422,
        "PIX_CREATE_INVALID",
        {"provider": "openpix", "reference": "o1", "upstream_status": 418},
        id="pix-create-invalid",
    ),
    pytest.param(
        lambda: errors.PixCreateRejectedError.build(
            "openpix", "o1", upstream_status=418
        ),
        lambda: PixCreateRejectedException.build("openpix", "o1", upstream_status=418),
        502,
        "PIX_CREATE_REJECTED",
        {"provider": "openpix", "reference": "o1", "upstream_status": 418},
        id="pix-create-rejected",
    ),
    pytest.param(
        lambda: errors.PixCreateUnavailableError.build(
            "openpix", "o1", upstream_status=418
        ),
        lambda: PixCreateUnavailableException.build(
            "openpix", "o1", upstream_status=418
        ),
        503,
        "PIX_CREATE_UNAVAILABLE",
        {"provider": "openpix", "reference": "o1", "upstream_status": 418},
        id="pix-create-unavailable",
    ),
    pytest.param(
        lambda: errors.PixCreateUncertainError.build(
            "openpix", "o1", upstream_status=418
        ),
        lambda: PixCreateUncertainException.build("openpix", "o1", upstream_status=418),
        502,
        "PIX_CREATE_UNCERTAIN",
        {"provider": "openpix", "reference": "o1", "upstream_status": 418},
        id="pix-create-uncertain",
    ),
    pytest.param(
        lambda: errors.PixRefundExceedsBalanceError.build(
            "c1", requested_cents=200, refundable_cents=150
        ),
        lambda: PixRefundExceedsBalanceException(
            "c1", requested_cents=200, refundable_cents=150
        ),
        409,
        "PIX_REFUND_EXCEEDS_BALANCE",
        {"charge_id": "c1", "requested_cents": 200, "refundable_cents": 150},
        id="pix-refund-balance",
    ),
    pytest.param(
        lambda: errors.PixRefundReferenceConflictError.build(
            "c1", refund_reference="r1"
        ),
        lambda: PixRefundReferenceConflictException("c1", refund_reference="r1"),
        409,
        "PIX_REFUND_REFERENCE_CONFLICT",
        {"charge_id": "c1", "refund_reference": "r1"},
        id="pix-refund-reference",
    ),
    pytest.param(
        lambda: errors.PayoutRejectedError.build("OpenPix answered FAILED"),
        lambda: PayoutRejectedException("OpenPix answered FAILED"),
        502,
        "WALLET_PAYOUT_REJECTED",
        {},
        id="payout-rejected",
    ),
]
"""Build through the package, the same through the SDK class, and the answer."""


@pytest.mark.parametrize(("build", "expected", "status", "code", "attributes"), CASES)
def test_the_package_error_is_caught_as_the_sdk_exception(
    build: Callable[[], TempestError],
    expected: Callable[[], AppException],
    status: int,
    code: str,
    attributes: dict[str, object],
) -> None:
    reference = expected()

    with pytest.raises(type(reference)) as caught:
        raise build()

    error = caught.value
    assert type(error) is type(reference)
    assert (error.status_code, error.code) == (status, code)
    assert {name: getattr(error, name) for name in attributes} == attributes
    assert (error.message, error.details) == (reference.message, reference.details)
    assert (error.detail, error.headers) == (reference.detail, reference.headers)


def test_every_registered_error_is_covered() -> None:
    """A new entry of the package in the table needs a case here."""
    from tempest_fastapi_sdk._extracted_errors import EXTRACTED_ERRORS

    names = {
        path.partition(":")[2] for path in EXTRACTED_ERRORS["tempest_integrations"]
    }
    covered = {
        base.__name__
        for case in CASES
        for base in type(case.values[0]()).__mro__
        if base.__module__.startswith("tempest_integrations.errors")
    }
    assert names <= covered

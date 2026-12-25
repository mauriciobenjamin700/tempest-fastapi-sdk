"""Guard: every ``tempest_common.errors`` category builds the SDK's exception.

Since ``tempest-common`` 0.3.0 (#1104) framework-free code raises through
``tempest_common.errors.make_error``. With nothing registered that is a
plain ``TempestError`` category, which FastAPI does not know: a service
without ``register_exception_handlers`` would answer ``500`` where the SDK
exception answered ``422``/``404``/``429``. The SDK registers one class per
category (``tempest_fastapi_sdk/exceptions/_common_errors.py``), each a
subclass of both ``AppException`` and the common category.

What this guard holds:

* for every category the common declares — the values of
  ``DEFAULT_ERRORS`` **and** every direct ``TempestError`` subclass defined
  in ``tempest_common`` — ``make_error(category)`` and ``make_error(kind)``
  return the registered SDK class, which is a ``fastapi.HTTPException``
  and answers the category's status in an app with no handlers. A category
  the common adds without an SDK registration fails here;
* the status, default ``code`` and default ``message`` of each SDK class are
  the ones it had before the double inheritance (pinned below);
* ``mypy --strict`` accepts a consumer that reads ``message``/``code``/
  ``status_code``/``details`` with their old types and passes an SDK
  exception where the common category is expected.

Since ``tempest-common`` 0.4.0 the common also declares specific errors
(``PasswordTooLongError``, ``InvalidTokenError``, ``OrderByNotAllowedError``,
``WrongExpectedVersionError``...), and ``make_error`` deliberately does not
fall back from a specific class to its category's registration. So the guard
also holds, for **every** ``TempestError`` subclass defined in
``tempest_common`` (every subpackage imported first, so ``__subclasses__``
sees ``security``, ``schemas`` and ``eventsourcing``) and in
``tempest_integrations``:

* it has an SDK class registered (``COMMON_ERROR_CLASSES`` or
  ``SPECIFIC_ERROR_CLASSES``), and ``make_error(cls)`` returns that class, a
  ``fastapi.HTTPException`` with the status and ``code`` of 1.3.3 (pinned in
  ``PINNED_SPECIFIC``);
* the three SDK constructors that predate the bridge reach the same state —
  attributes, ``message``, ``code``, ``details``, status and ``str()`` — in
  their own form and in the ``(message, /, *, code, details)`` form
  ``make_error`` calls, and the old form still passes ``mypy --strict``.

Blind spot: an SDK class whose constructor accepts ``make_error``'s form but
misreads a ``details`` key the common does not fill (the guard feeds the keys
the common's raise sites fill today).
"""

from __future__ import annotations

import hashlib
import importlib
import pkgutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest
import tempest_common
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from tempest_common.errors import (
    DEFAULT_ERRORS,
    ErrorKindEnum,
    TempestError,
    make_error,
    register_error_class,
)
from tempest_integrations.errors import UpstreamError

from tempest_fastapi_sdk.exceptions import (
    ConflictException,
    EmailDeliveryException,
    ExpiredSignedURLException,
    ExpiredTokenException,
    FileTooLargeException,
    ForbiddenException,
    ImageDecodeException,
    ImageFormatUnsupportedException,
    ImageTooLargeException,
    ImageTypeMismatchException,
    IntegrationDisabledException,
    InvalidFileTypeException,
    InvalidSignedURLException,
    InvalidStatusTransitionException,
    InvalidTokenException,
    NotFoundException,
    OAuthAudienceUnverifiableException,
    OAuthTokenAudienceMismatchException,
    OAuthTokenRejectedException,
    OrderByNotAllowedException,
    PasswordTooLongException,
    StorageException,
    StorageIntegrityException,
    StorageObjectNotFoundException,
    StorageUnavailableException,
    TooManyRequestsException,
    TusInvalidHeaderException,
    UnauthorizedException,
    ValidationException,
    WrongExpectedVersionException,
)
from tempest_fastapi_sdk.exceptions._common_errors import (
    COMMON_ERROR_CLASSES,
    SPECIFIC_ERROR_CLASSES,
    register_common_error_classes,
)
from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.integration import (
    ApifyRequestException,
    GmapsScraperJobError,
    GoogleDriveAuthRevokedException,
    GoogleDriveException,
    GooglePlacesException,
    LinkedInApiException,
    LinkedInForbiddenException,
    LinkedInRateLimitException,
    LinkedInUnauthorizedException,
)
from tempest_fastapi_sdk.exceptions.keycloak import (
    KeycloakAttributesIgnoredException,
    KeycloakAuthException,
    KeycloakConflictException,
    KeycloakException,
    KeycloakNotFoundException,
    KeycloakRefusedException,
    KeycloakUnavailableException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthError,
    OAuthProviderUnavailableException,
)
from tempest_fastapi_sdk.exceptions.payment import (
    PixCreateException,
    PixCreateExhaustedException,
    PixCreateInvalidException,
    PixCreateRejectedException,
    PixCreateUnavailableException,
    PixCreateUncertainException,
    PixRefundExceedsBalanceException,
    PixRefundReferenceConflictException,
)
from tempest_fastapi_sdk.exceptions.pdf import (
    AssetRefused,
    PdfDecryptError,
    PdfExtractError,
    TemplateNotFound,
)
from tempest_fastapi_sdk.exceptions.slides import (
    MarkdownArchiveError,
    SlideSourceEmptyError,
    SlideSourceTooLargeError,
)
from tempest_fastapi_sdk.exceptions.spreadsheet import (
    GoogleSheetAccessError,
    GoogleSheetRowError,
    InvalidSpreadsheetError,
    SheetNotFoundError,
    SpreadsheetRowError,
    SpreadsheetTooLargeError,
)
from tempest_fastapi_sdk.exceptions.wallet import PayoutRejectedException

ROOT: Path = Path(__file__).resolve().parent.parent

PINNED: dict[type[HTTPException], tuple[int, str, str]] = {
    ValidationException: (422, "VALIDATION_ERROR", "Validation error"),
    NotFoundException: (404, "NOT_FOUND", "Resource not found"),
    ForbiddenException: (403, "FORBIDDEN", "Forbidden"),
    UnauthorizedException: (401, "UNAUTHORIZED", "Unauthorized"),
    ConflictException: (409, "CONFLICT", "Resource conflict"),
    FileTooLargeException: (413, "FILE_TOO_LARGE", "File too large"),
    TooManyRequestsException: (429, "TOO_MANY_REQUESTS", "Too many requests"),
}
"""Status, ``code`` and ``message`` of each SDK category, as of 1.3.2."""

PINNED_SPECIFIC: dict[type[HTTPException], tuple[int, str, type[HTTPException]]] = {
    PasswordTooLongException: (422, "VALIDATION_ERROR", ValidationException),
    InvalidTokenException: (401, "INVALID_TOKEN", UnauthorizedException),
    ExpiredTokenException: (401, "TOKEN_EXPIRED", UnauthorizedException),
    InvalidSignedURLException: (403, "SIGNED_URL_INVALID", ForbiddenException),
    ExpiredSignedURLException: (403, "SIGNED_URL_EXPIRED", ForbiddenException),
    OrderByNotAllowedException: (422, "ORDER_BY_NOT_ALLOWED", ValidationException),
    InvalidStatusTransitionException: (
        409,
        "INVALID_STATUS_TRANSITION",
        ConflictException,
    ),
    WrongExpectedVersionException: (
        409,
        "EVENTSOURCING_WRONG_EXPECTED_VERSION",
        ConflictException,
    ),
    StorageException: (502, "STORAGE_ERROR", AppException),
    StorageUnavailableException: (503, "STORAGE_UNAVAILABLE", StorageException),
    StorageObjectNotFoundException: (
        404,
        "STORAGE_OBJECT_NOT_FOUND",
        StorageException,
    ),
    StorageIntegrityException: (500, "STORAGE_INTEGRITY_ERROR", AppException),
    IntegrationDisabledException: (503, "INTEGRATION_DISABLED", AppException),
    TusInvalidHeaderException: (400, "TUS_HEADER_INVALID", AppException),
    OAuthError: (502, "OAUTH_ERROR", AppException),
    OAuthProviderUnavailableException: (
        502,
        "OAUTH_PROVIDER_UNAVAILABLE",
        OAuthError,
    ),
    OAuthTokenRejectedException: (401, "OAUTH_TOKEN_REJECTED", UnauthorizedException),
    OAuthTokenAudienceMismatchException: (
        401,
        "OAUTH_TOKEN_AUDIENCE_MISMATCH",
        UnauthorizedException,
    ),
    OAuthAudienceUnverifiableException: (
        501,
        "OAUTH_AUDIENCE_UNVERIFIABLE",
        AppException,
    ),
    EmailDeliveryException: (503, "EMAIL_UNAVAILABLE", AppException),
    InvalidFileTypeException: (415, "INVALID_FILE_TYPE", AppException),
    ImageDecodeException: (422, "IMAGE_DECODE_FAILED", AppException),
    ImageTypeMismatchException: (
        415,
        "IMAGE_TYPE_MISMATCH",
        InvalidFileTypeException,
    ),
    ImageFormatUnsupportedException: (
        415,
        "IMAGE_FORMAT_UNSUPPORTED",
        InvalidFileTypeException,
    ),
    ImageTooLargeException: (413, "IMAGE_TOO_LARGE", FileTooLargeException),
    AssetRefused: (422, "PDF_ASSET_REFUSED", ValidationException),
    TemplateNotFound: (404, "PDF_TEMPLATE_NOT_FOUND", NotFoundException),
    PdfDecryptError: (400, "PDF_DECRYPT_FAILED", ValidationException),
    PdfExtractError: (422, "PDF_EXTRACT_FAILED", AppException),
    SlideSourceEmptyError: (422, "SLIDES_SOURCE_EMPTY", ValidationException),
    SlideSourceTooLargeError: (413, "SLIDES_SOURCE_TOO_LARGE", AppException),
    MarkdownArchiveError: (422, "MARKDOWN_ARCHIVE_INVALID", ValidationException),
    InvalidSpreadsheetError: (422, "SPREADSHEET_INVALID", AppException),
    SheetNotFoundError: (422, "SPREADSHEET_SHEET_NOT_FOUND", AppException),
    SpreadsheetRowError: (422, "SPREADSHEET_ROW_INVALID", AppException),
    SpreadsheetTooLargeError: (413, "SPREADSHEET_TOO_LARGE", FileTooLargeException),
    GoogleSheetAccessError: (502, "GOOGLE_SHEET_UNAVAILABLE", AppException),
    GoogleSheetRowError: (422, "GOOGLE_SHEET_ROW_INVALID", SpreadsheetRowError),
    ApifyRequestException: (502, "APIFY_REQUEST_FAILED", AppException),
    GmapsScraperJobError: (502, "GMAPS_SCRAPER_JOB_ERROR", AppException),
    GoogleDriveException: (502, "GOOGLE_DRIVE_ERROR", AppException),
    GoogleDriveAuthRevokedException: (
        502,
        "GOOGLE_DRIVE_AUTH_REVOKED",
        GoogleDriveException,
    ),
    GooglePlacesException: (502, "GOOGLE_PLACES_ERROR", AppException),
    KeycloakException: (502, "KEYCLOAK_ERROR", AppException),
    KeycloakAttributesIgnoredException: (
        502,
        "KEYCLOAK_ATTRIBUTES_IGNORED",
        KeycloakException,
    ),
    KeycloakAuthException: (502, "KEYCLOAK_AUTH_ERROR", KeycloakException),
    KeycloakRefusedException: (400, "KEYCLOAK_REQUEST_REFUSED", KeycloakException),
    KeycloakConflictException: (409, "KEYCLOAK_CONFLICT", KeycloakRefusedException),
    KeycloakNotFoundException: (404, "KEYCLOAK_NOT_FOUND", KeycloakRefusedException),
    KeycloakUnavailableException: (503, "KEYCLOAK_UNAVAILABLE", KeycloakException),
    LinkedInApiException: (502, "LINKEDIN_API_ERROR", AppException),
    LinkedInForbiddenException: (502, "LINKEDIN_FORBIDDEN", LinkedInApiException),
    LinkedInRateLimitException: (503, "LINKEDIN_RATE_LIMITED", LinkedInApiException),
    LinkedInUnauthorizedException: (502, "LINKEDIN_UNAUTHORIZED", LinkedInApiException),
    PayoutRejectedException: (502, "WALLET_PAYOUT_REJECTED", AppException),
    PixCreateException: (502, "PIX_CREATE_FAILED", AppException),
    PixCreateExhaustedException: (503, "PIX_CREATE_EXHAUSTED", PixCreateException),
    PixCreateInvalidException: (422, "PIX_CREATE_INVALID", PixCreateException),
    PixCreateRejectedException: (502, "PIX_CREATE_REJECTED", PixCreateException),
    PixCreateUnavailableException: (503, "PIX_CREATE_UNAVAILABLE", PixCreateException),
    PixCreateUncertainException: (502, "PIX_CREATE_UNCERTAIN", PixCreateException),
    PixRefundExceedsBalanceException: (409, "PIX_REFUND_EXCEEDS_BALANCE", AppException),
    PixRefundReferenceConflictException: (
        409,
        "PIX_REFUND_REFERENCE_CONFLICT",
        AppException,
    ),
}
"""Status, ``code`` and SDK parent of each specific SDK exception."""

ERROR_PACKAGES: tuple[str, ...] = ("tempest_common.", "tempest_integrations.")
"""Base dependencies whose errors the SDK registers when it is imported."""

ALL_REGISTERED: dict[type[TempestError], type[TempestError]] = {
    **COMMON_ERROR_CLASSES,
    **SPECIFIC_ERROR_CLASSES,
}
"""Every common class the SDK registers, category or specific."""


def all_common_errors() -> set[type[TempestError]]:
    """Return every ``TempestError`` subclass of ``common`` and ``integrations``.

    ``tempest_integrations`` keeps its own in ``errors``, except the
    abstract ``UpstreamError``, which no code raises: only its subclasses
    are answers of a provider. Every subpackage of ``tempest_common`` is
    imported first: a specific error (``security.errors``,
    ``schemas.query_errors``, ``eventsourcing.errors``) only shows up in
    ``__subclasses__`` once its module ran.

    Returns:
        set[type[TempestError]]: The categories and the specific errors.
    """
    for module in pkgutil.walk_packages(tempest_common.__path__, "tempest_common."):
        importlib.import_module(module.name)
    found: set[type[TempestError]] = set()
    pending: list[type[TempestError]] = [TempestError]
    while pending:
        for sub in pending.pop().__subclasses__():
            if sub.__module__.startswith(ERROR_PACKAGES) and sub not in found:
                found.add(sub)
                pending.append(sub)
    return found - {UpstreamError}


def common_categories() -> set[type[TempestError]]:
    """Return every category class ``tempest_common.errors`` declares.

    Returns:
        set[type[TempestError]]: The values of ``DEFAULT_ERRORS`` plus the
        direct ``TempestError`` subclasses defined inside
        ``tempest_common.errors``.
    """
    direct: set[type[TempestError]] = {
        cls
        for cls in TempestError.__subclasses__()
        if cls.__module__.startswith("tempest_common.errors")
    }
    return set(DEFAULT_ERRORS.values()) | direct


def unregistered(
    categories: set[type[TempestError]],
    registered: dict[type[TempestError], type[TempestError]],
) -> list[str]:
    """Return the categories without an SDK class.

    Args:
        categories (set[type[TempestError]]): The common's categories.
        registered (dict[type[TempestError], type[TempestError]]): Category
            to SDK class, as the SDK registers them.

    Returns:
        list[str]: The qualified names of the categories missing from
        ``registered``, sorted; empty when every one is covered.
    """
    return sorted(cls.__qualname__ for cls in categories - set(registered))


def test_every_common_category_has_an_sdk_class() -> None:
    assert unregistered(common_categories(), COMMON_ERROR_CLASSES) == []


def test_every_common_error_has_an_sdk_class() -> None:
    """Categories and specific errors alike, from every subpackage."""
    errors = all_common_errors()

    assert set(SPECIFIC_ERROR_CLASSES) <= errors
    assert unregistered(errors, ALL_REGISTERED) == []


@pytest.mark.parametrize(
    "common_class", sorted(SPECIFIC_ERROR_CLASSES, key=lambda cls: cls.__name__)
)
def test_make_error_builds_the_specific_sdk_exception(
    common_class: type[TempestError],
) -> None:
    sdk_class = SPECIFIC_ERROR_CLASSES[common_class]
    status, code, parent = PINNED_SPECIFIC[sdk_class]  # type: ignore[index]
    error = make_error(common_class)

    assert type(error) is sdk_class
    assert isinstance(error, HTTPException)
    assert isinstance(error, common_class)
    assert isinstance(error, parent)
    assert sdk_class.__mro__[1] is parent
    assert (error.status_code, error.code) == (status, code)
    assert (sdk_class.status_code, sdk_class.code) == (status, code)
    assert common_class.code == code


@pytest.mark.parametrize(
    "common_class", sorted(SPECIFIC_ERROR_CLASSES, key=lambda cls: cls.__name__)
)
def test_the_specific_status_reaches_the_client_without_handlers(
    common_class: type[TempestError],
) -> None:
    app = FastAPI()

    @app.get("/boom")
    async def boom() -> None:
        raise make_error(common_class, "boom")

    response = TestClient(app).get("/boom")

    assert response.status_code == common_class.status_code
    assert response.json() == {"detail": "boom"}


def _state(error: Any) -> dict[str, Any]:
    """Collect what a caller can observe on an SDK exception.

    Args:
        error (Any): The exception.

    Returns:
        dict[str, Any]: Type, status, ``code``, ``message``, ``detail``,
        ``details``, ``str()`` and the i18n and class-specific attributes.
    """
    names = (
        "status_code",
        "code",
        "message",
        "detail",
        "details",
        "message_key",
        "message_params",
        "field",
        "headers",
        "max_bytes",
        "length_bytes",
        "order_by",
        "stream_id",
        "expected_version",
        "actual_version",
    )
    state: dict[str, Any] = {name: getattr(error, name, "<absent>") for name in names}
    state["type"] = type(error)
    state["str"] = str(error)
    return state


def test_password_too_long_reaches_the_same_state_in_both_forms() -> None:
    from tempest_common.security.errors import PasswordTooLongError

    old = PasswordTooLongException(80, max_bytes=72)
    new = make_error(
        PasswordTooLongError,
        "password must be at most 72 bytes",
        details={"max_bytes": 72, "length_bytes": 80},
    )

    assert _state(new) == _state(old)
    assert _state(old)["message_params"] == {"max_bytes": 72, "length_bytes": 80}
    assert isinstance(new, ValueError)


def test_slide_errors_reach_the_same_state_in_both_forms() -> None:
    from tempest_common.slides.errors import MarkdownArchiveError as CommonArchive
    from tempest_common.slides.errors import source_too_large

    assert _state(source_too_large(5)) == _state(SlideSourceTooLargeError(5))
    assert _state(source_too_large(5))["message_params"] == {"limit": 5}
    assert _state(make_error(CommonArchive, details={"reason": "too_large"})) == (
        _state(MarkdownArchiveError("too_large"))
    )


def test_password_too_long_from_the_real_hash() -> None:
    from tempest_fastapi_sdk.utils import PasswordUtils

    with pytest.raises(PasswordTooLongException) as caught:
        PasswordUtils(rounds=4).hash("x" * 80)

    assert _state(caught.value) == _state(PasswordTooLongException(80))


@pytest.mark.parametrize(
    ("allowed", "reason"),
    [(None, None), (["name", "created_at"], None), (["a"], "nullable")],
)
def test_order_by_reaches_the_same_state_in_both_forms(
    allowed: list[str] | None, reason: str | None
) -> None:
    from tempest_common.schemas.query_errors import OrderByNotAllowedError

    old = OrderByNotAllowedException("secret", allowed=allowed, reason=reason)
    details: dict[str, Any] = {"order_by": "secret"}
    if allowed is not None:
        details["allowed"] = sorted(allowed)
    if reason is not None:
        details["reason"] = reason
    new = make_error(OrderByNotAllowedError, details=details)

    assert _state(new) == _state(old)


def test_order_by_refuses_mixing_the_two_forms() -> None:
    with pytest.raises(TypeError, match="allowed"):
        OrderByNotAllowedException(  # type: ignore[call-overload]
            "x", allowed=["a"], details={}
        )


@pytest.mark.parametrize(
    ("expected", "actual"), [(3, 4), ("no_stream", 0), ("exists", None)]
)
def test_wrong_expected_version_reaches_the_same_state_in_both_forms(
    expected: int | str, actual: int | None
) -> None:
    from tempest_common.eventsourcing import (
        StreamStateEnum,
        wrong_expected_version_error,
    )

    old = WrongExpectedVersionException(
        "order-42", expected_version=expected, actual_version=actual
    )
    raw: int | StreamStateEnum = (
        expected if isinstance(expected, int) else StreamStateEnum(expected)
    )
    new = wrong_expected_version_error(
        "order-42", expected_version=raw, actual_version=actual
    )

    assert _state(new) == _state(old)


def test_storage_exception_keeps_s3_code_out_of_details() -> None:
    from tempest_common.storage.errors import StorageError

    old = StorageException(s3_code="AccessDenied", message="denied")
    new = make_error(StorageError, "denied", details={})
    new.s3_code = "AccessDenied"
    assert _state(new) == _state(old)
    assert "s3_code" not in old.details
    assert "s3_code" not in new.details


def test_storage_object_not_found_is_file_not_found() -> None:
    from tempest_common.errors import NotFoundError
    from tempest_common.storage.errors import StorageObjectNotFoundError

    err = make_error(StorageObjectNotFoundError)
    assert isinstance(err, StorageObjectNotFoundException)
    assert isinstance(err, FileNotFoundError)
    assert isinstance(err, NotFoundError)


def test_storage_integrity_reaches_same_state_in_both_forms() -> None:
    from tempest_common.storage.errors import StorageIntegrityError

    old = StorageIntegrityException("format", message="bad header")
    new = make_error(StorageIntegrityError, "bad header", details={"reason": "format"})
    assert old.reason == "format"
    assert new.reason == "format"
    assert old.details == new.details == {"reason": "format"}
    assert old.message == new.message == "bad header"


def test_integration_disabled_reaches_same_state_in_both_forms() -> None:
    from tempest_common.storage.errors import IntegrationDisabledError

    old = IntegrationDisabledException("storage")
    new = make_error(IntegrationDisabledError, details={"integration": "storage"})
    assert old.integration == new.integration == "storage"
    assert old.details == new.details == {"integration": "storage"}
    assert old.message == new.message
    assert old.message_params == new.message_params == {"integration": "storage"}


def test_pdf_and_spreadsheet_i18n_derived_from_details() -> None:
    from tempest_common.pdf.errors import PdfExtractError as CommonPdfExtract
    from tempest_common.spreadsheet.errors import (
        GoogleSheetRowError as CommonGoogleRow,
    )
    from tempest_common.spreadsheet.errors import (
        SheetNotFoundError as CommonSheetNotFound,
    )
    from tempest_common.spreadsheet.errors import (
        SpreadsheetRowError as CommonRow,
    )

    pdf_err = make_error(CommonPdfExtract, details={"page": 3, "reason": "boom"})
    assert type(pdf_err) is PdfExtractError
    assert pdf_err.message_key == "PDF_PAGE_EXTRACT_FAILED"
    assert pdf_err.message_params == {"page": 3}

    sheet_err = make_error(
        CommonSheetNotFound, details={"sheet": "Aba1", "available": ["Aba2"]}
    )
    assert type(sheet_err) is SheetNotFoundError
    assert sheet_err.message_params == {"sheet": "Aba1"}
    assert sheet_err.details == {"sheet": "Aba1", "available": ["Aba2"]}

    row_err = make_error(
        CommonRow, details={"row": 2, "sheet": "Aba1", "errors": [{"loc": ["a"]}]}
    )
    assert type(row_err) is SpreadsheetRowError
    assert row_err.message_params == {"row": 2, "sheet": "Aba1"}

    grow_err = make_error(
        CommonGoogleRow, details={"row": 5, "errors": [{"loc": ["b"]}]}
    )
    assert type(grow_err) is GoogleSheetRowError
    assert grow_err.message_params == {"row": 5}


def test_old_constructors_of_050_exceptions_work() -> None:
    assert StorageException(s3_code="NoSuchBucket").s3_code == "NoSuchBucket"
    assert StorageUnavailableException(s3_code="SlowDown").status_code == 503
    assert StorageObjectNotFoundException(s3_code="NoSuchKey").status_code == 404
    assert StorageIntegrityException("unknown_key").reason == "unknown_key"
    assert IntegrationDisabledException("email").integration == "email"
    assert (
        TusInvalidHeaderException(details={"header": "Upload-Offset"}).status_code
        == 400
    )
    assert AssetRefused("blocked").status_code == 422
    assert TemplateNotFound("missing").status_code == 404
    assert PdfDecryptError(details={"reason": "pw"}).status_code == 400
    assert PdfExtractError(details={"page": 1}).message_key == "PDF_PAGE_EXTRACT_FAILED"
    assert InvalidSpreadsheetError(details={"reason": "zip"}).status_code == 422
    assert SheetNotFoundError(
        details={"sheet": "x", "available": []}
    ).message_params == {"sheet": "x"}
    assert SpreadsheetRowError(
        details={"row": 2, "sheet": "s", "errors": []}
    ).message_params == {"row": 2, "sheet": "s"}
    assert SpreadsheetTooLargeError(details={"limit": "rows"}).status_code == 413
    assert GoogleSheetAccessError(details={"status_code": 403}).status_code == 502
    assert GoogleSheetRowError(details={"row": 3, "errors": []}).message_params == {
        "row": 3
    }


ALONE: dict[str, tuple[str, str]] = {
    "utils.password": (
        "from tempest_fastapi_sdk.utils.password import PasswordUtils\n"
        "PasswordUtils(rounds=4).hash('x' * 80)",
        "PasswordTooLongException",
    ),
    "utils.jwt": (
        "from tempest_fastapi_sdk.utils.jwt import JWTUtils\n"
        "JWTUtils(secret='s' * 32).decode('not-a-token')",
        "InvalidTokenException",
    ),
    "utils.signed_url": (
        "from tempest_fastapi_sdk.utils.signed_url import verify_path\n"
        "verify_path('/f', expires=1, signature='x', secret='s' * 32, "
        "purpose='p')",
        "InvalidSignedURLException",
    ),
    "utils.throttle": (
        "import asyncio\n"
        "from tempest_fastapi_sdk.utils.throttle import (\n"
        "    AttemptThrottle, InMemoryThrottleBackend)\n"
        "t = AttemptThrottle(InMemoryThrottleBackend(), max_attempts=1, "
        "window_seconds=60)\n"
        "asyncio.run(t.reserve('k'))\n"
        "asyncio.run(t.reserve('k'))",
        "TooManyRequestsException",
    ),
    "schemas.pagination": (
        "from typing import ClassVar\n"
        "from tempest_fastapi_sdk.schemas.pagination import "
        "BasePaginationFilterSchema\n"
        "class F(BasePaginationFilterSchema):\n"
        "    orderable_columns: ClassVar[frozenset[str]] = frozenset({'name'})\n"
        "F(order_by='secret')",
        "OrderByNotAllowedException",
    ),
    "authz.permissions": (
        "import asyncio\n"
        "from tempest_fastapi_sdk.authz.permissions import PermissionRegistry\n"
        "class U:\n"
        "    is_superuser = False\n"
        "asyncio.run(PermissionRegistry().check_permission(U(), 'x:y'))",
        "ForbiddenException",
    ),
    "storage.tus.models": (
        "from tempest_fastapi_sdk.storage.tus.models import parse_upload_metadata\n"
        "parse_upload_metadata('filename not-base64!')",
        "TusInvalidHeaderException",
    ),
}
"""Each converted module imported alone, and the SDK class its code raises."""


@pytest.mark.parametrize(("module", "case"), sorted(ALONE.items()))
def test_a_converted_module_imported_alone_raises_the_sdk_class(
    module: str, case: tuple[str, str]
) -> None:
    """Importing only the converted module registers the SDK classes.

    The SDK modules imported their exception before the conversion, so the
    class came with them; the re-export must keep that without the caller
    importing ``tempest_fastapi_sdk.exceptions`` first.
    """
    body, expected = case
    script = (
        "import sys\n"
        "try:\n"
        + "".join(f"    {line}\n" for line in body.splitlines())
        + "except Exception as error:\n"
        "    print(type(error).__name__)\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == expected, module


def test_retry_after_comes_from_details_when_the_keyword_is_absent() -> None:
    from tempest_common.errors import TooManyRequestsError

    error = make_error(TooManyRequestsError, details={"retry_after_seconds": 7})

    assert type(error) is TooManyRequestsException
    assert error.headers == {"Retry-After": "7"}
    assert error.details == {"retry_after_seconds": 7}
    assert (
        TooManyRequestsException(details={"retry_after_seconds": True}).headers is None
    )


@pytest.mark.parametrize("category", sorted(DEFAULT_ERRORS.values(), key=repr))
def test_make_error_by_class_builds_the_sdk_exception(
    category: type[TempestError],
) -> None:
    sdk_class = COMMON_ERROR_CLASSES[category]
    error = make_error(category, "boom", details={"k": 1})

    assert type(error) is sdk_class
    assert isinstance(error, HTTPException)
    assert isinstance(error, category)
    assert error.status_code == category.status_code
    assert error.code == category.code
    assert error.message == "boom"
    assert error.details == {"k": 1}


@pytest.mark.parametrize("kind", sorted(ErrorKindEnum, key=str))
def test_make_error_by_kind_builds_the_sdk_exception(kind: ErrorKindEnum) -> None:
    category = DEFAULT_ERRORS[kind]
    error = make_error(kind)

    assert type(error) is COMMON_ERROR_CLASSES[category]
    assert isinstance(error, HTTPException)


@pytest.mark.parametrize("category", sorted(DEFAULT_ERRORS.values(), key=repr))
def test_the_status_reaches_the_client_without_handlers(
    category: type[TempestError],
) -> None:
    app = FastAPI()

    @app.get("/boom")
    async def boom() -> None:
        raise make_error(category, "boom")

    response = TestClient(app).get("/boom")

    assert response.status_code == category.status_code
    assert response.json() == {"detail": "boom"}


@pytest.mark.parametrize(("sdk_class", "pinned"), PINNED.items(), ids=repr)
def test_status_code_and_message_did_not_change(
    sdk_class: type[HTTPException], pinned: tuple[int, str, str]
) -> None:
    status, _code, message = pinned
    error: Any = sdk_class()

    assert (error.status_code, error.code, error.message) == pinned
    assert (sdk_class.status_code, sdk_class.code, message) == pinned
    assert sdk_class.__mro__[1].__name__ == "AppException"
    assert error.detail == message
    assert str(error) == f"{status}: {message}"


def test_too_many_requests_accepts_code_without_breaking_retry_after() -> None:
    error = TooManyRequestsException(
        "slow down", retry_after_seconds=5, code="OTP_THROTTLED"
    )

    assert error.code == "OTP_THROTTLED"
    assert error.details == {"retry_after_seconds": 5}
    assert error.headers == {"Retry-After": "5"}


def test_registering_again_is_idempotent() -> None:
    register_common_error_classes()
    register_common_error_classes()

    for category, sdk_class in ALL_REGISTERED.items():
        assert type(make_error(category)) is sdk_class


CONSUMER: str = """
from typing import Any

from tempest_common.errors import InvalidInputError, TempestError, make_error

from tempest_fastapi_sdk.exceptions import (
    TooManyRequestsException,
    ValidationException,
)


def as_common(error: ValidationException) -> InvalidInputError:
    return error


def read(error: ValidationException) -> tuple[str, str, int, dict[str, Any]]:
    return error.message, error.code, error.status_code, error.details


def built() -> InvalidInputError:
    return make_error(InvalidInputError, "x", code="X", details={"a": 1})


def throttle() -> TempestError:
    return TooManyRequestsException("x", retry_after_seconds=1, code="Y")
"""
"""A consumer reading the attributes with their 1.3.2 types."""

OLD_FORM_CONSUMER: str = """
from tempest_common.eventsourcing import WrongExpectedVersionError
from tempest_common.schemas import OrderByNotAllowedError
from tempest_common.security import PasswordTooLongError

from tempest_fastapi_sdk.exceptions import (
    OrderByNotAllowedException,
    PasswordTooLongException,
    WrongExpectedVersionException,
)


def too_long() -> PasswordTooLongError:
    error = PasswordTooLongException(80, max_bytes=72)
    total: int = error.max_bytes + error.length_bytes
    return PasswordTooLongException(total)


def order_by() -> OrderByNotAllowedError:
    error = OrderByNotAllowedException("x", allowed=["a"], reason="nullable")
    value: str = error.order_by
    return OrderByNotAllowedException(order_by=value)


def conflict() -> WrongExpectedVersionError:
    error = WrongExpectedVersionException(
        "order-42", expected_version=3, actual_version=None
    )
    expected: int | str = error.expected_version
    actual: int | None = error.actual_version
    return WrongExpectedVersionException(
        stream_id=error.stream_id, expected_version=expected, actual_version=actual
    )


def make_error_form() -> list[Exception]:
    return [
        PasswordTooLongException("m", code="C", details={"length_bytes": 80}),
        OrderByNotAllowedException(details={"order_by": "x"}),
        WrongExpectedVersionException("m", details={"stream_id": "s"}),
    ]
"""
"""A consumer of the 1.3.3 constructors, plus the ``make_error`` form."""


def _mypy_errors(source: str, tmp_path: Path) -> list[str]:
    """Run ``mypy --strict`` on ``source`` in a clean subprocess.

    Args:
        source (str): The module to check.
        tmp_path (Path): Where to write it.

    Returns:
        list[str]: The ``error:`` lines mypy printed.
    """
    pytest.importorskip("mypy", reason="mypy is a dev-group dependency")
    module = tmp_path / "common_error_consumer.py"
    module.write_text(source, encoding="utf-8")
    digest: str = hashlib.sha256(str(ROOT).encode("utf-8")).hexdigest()[:12]
    cache: Path = Path(tempfile.gettempdir()) / f"tempest-mypy-{digest}-errors"
    completed: subprocess.CompletedProcess[str] = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            str(module),
            "--strict",
            "--follow-imports=silent",
            "--no-error-summary",
            "--hide-error-context",
            "--no-color-output",
            "--cache-dir",
            str(cache),
            "--python-executable",
            sys.executable,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return [line for line in completed.stdout.splitlines() if ": error:" in line]


def test_a_consumer_type_checks_under_strict(tmp_path: Path) -> None:
    assert _mypy_errors(CONSUMER, tmp_path) == []


def test_the_old_constructors_type_check_under_strict(tmp_path: Path) -> None:
    assert _mypy_errors(OLD_FORM_CONSUMER, tmp_path) == []


class TestTheGuardFires:
    def test_a_new_category_without_registration_is_reported(self) -> None:
        class RateLimitedError(TempestError):
            """A category the common could add."""

        categories = common_categories() | {RateLimitedError}

        assert unregistered(categories, COMMON_ERROR_CLASSES) == [
            "TestTheGuardFires.test_a_new_category_without_registration_is_reported"
            ".<locals>.RateLimitedError"
        ]

    def test_a_dropped_registration_returns_the_plain_category(self) -> None:
        from tempest_common.errors import NotFoundError

        previous = register_error_class(NotFoundError, None)
        try:
            error = make_error(NotFoundError, "gone")
            assert type(error) is NotFoundError
            assert not isinstance(error, HTTPException)
        finally:
            register_error_class(NotFoundError, previous)

    def test_a_new_specific_error_without_registration_is_reported(self) -> None:
        from tempest_common.security.errors import InvalidTokenError

        class RevokedTokenError(InvalidTokenError):
            """A specific error the common could add."""

        errors = all_common_errors() | {RevokedTokenError}

        assert unregistered(errors, ALL_REGISTERED) == [
            "TestTheGuardFires.test_a_new_specific_error_without_registration"
            "_is_reported.<locals>.RevokedTokenError"
        ]

    def test_a_dropped_specific_registration_is_a_plain_error(self) -> None:
        from tempest_common.security.errors import PasswordTooLongError

        previous = register_error_class(PasswordTooLongError, None)
        try:
            error = make_error(PasswordTooLongError, details={"length_bytes": 80})
            assert type(error) is PasswordTooLongError
            assert not isinstance(error, HTTPException)
            assert unregistered(
                all_common_errors(),
                {
                    key: value
                    for key, value in ALL_REGISTERED.items()
                    if key is not PasswordTooLongError
                },
            ) == ["PasswordTooLongError"]
        finally:
            register_error_class(PasswordTooLongError, previous)

    def test_a_constructor_without_the_make_error_form_breaks(self) -> None:
        """The 1.3.3 constructor, registered, fails inside ``make_error``."""
        from tempest_common.security.errors import PasswordTooLongError

        class OldForm(ValidationException, PasswordTooLongError):  # noqa: N818
            code = "VALIDATION_ERROR"

            def __init__(self, length_bytes: int, *, max_bytes: int = 72) -> None:
                super().__init__(details={"length_bytes": length_bytes})

        previous = register_error_class(PasswordTooLongError, OldForm)
        try:
            with pytest.raises(TypeError):
                make_error(PasswordTooLongError, details={"length_bytes": 80})
        finally:
            register_error_class(PasswordTooLongError, previous)

    def test_a_consumer_with_a_wrong_type_fails_mypy(self, tmp_path: Path) -> None:
        source = CONSUMER + (
            "\n\ndef wrong(error: ValidationException) -> int:\n    return error.code\n"
        )

        errors = _mypy_errors(source, tmp_path)

        assert len(errors) == 1
        assert "Incompatible return value type" in errors[0]

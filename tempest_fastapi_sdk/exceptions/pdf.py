"""HTTP exceptions for :mod:`tempest_fastapi_sdk.pdf` (#1104).

Each class inherits from its SDK HTTP base and from the matching
framework-free error in :mod:`tempest_common.pdf.errors`, and is registered
in :mod:`tempest_fastapi_sdk.exceptions._common_errors` so
:func:`tempest_common.errors.make_error` returns the SDK class.
"""

from __future__ import annotations

from typing import Any

from tempest_common.pdf.errors import (
    AssetRefused as CommonAssetRefused,
)
from tempest_common.pdf.errors import (
    PdfDecryptError as CommonPdfDecryptError,
)
from tempest_common.pdf.errors import (
    PdfExtractError as CommonPdfExtractError,
)
from tempest_common.pdf.errors import (
    TemplateNotFound as CommonTemplateNotFound,
)

from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException
from tempest_fastapi_sdk.exceptions.validation import ValidationException


class AssetRefused(ValidationException, CommonAssetRefused):
    """Raised when a template tried to load something the policy denies.

    Carries every refusal from one render rather than the first, so a
    template with three blocked references is fixed in one pass.
    """

    code: str = "PDF_ASSET_REFUSED"
    message: str = "The document referenced an asset that is not allowed"


class TemplateNotFound(NotFoundException, CommonTemplateNotFound):
    """Raised when neither the project nor the SDK has the template."""

    code: str = "PDF_TEMPLATE_NOT_FOUND"
    message: str = "Template not found"


class PdfDecryptError(ValidationException, CommonPdfDecryptError):
    """The PDF is encrypted and the supplied password was wrong or absent."""

    message: str = "PDF is encrypted. Provide the correct password."
    code: str = "PDF_DECRYPT_FAILED"
    status_code: int = 400


class PdfExtractError(AppException, CommonPdfExtractError):
    """Parsing the PDF failed for a reason that is not a wrong password."""

    message: str = "Failed to extract PDF content."
    code: str = "PDF_EXTRACT_FAILED"
    status_code: int = 422

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        message_key: str | None = None,
        message_params: dict[str, Any] | None = None,
        field: str | None = None,
    ) -> None:
        """Initialize the exception, deriving page i18n from ``details``.

        When ``details`` carries ``"page"`` (as ``tempest_common.pdf.pages``
        passes on per-page extraction failures) and ``message_key`` is not
        given, selects ``"PDF_PAGE_EXTRACT_FAILED"`` with
        ``message_params={"page": details["page"]}``.

        Args:
            message (str | None): Override the class-level message.
            code (str | None): Override the class-level error code.
            status_code (int | None): Override the HTTP status code.
            details (dict[str, Any] | None): Structured context dictionary.
            headers (dict[str, str] | None): Optional HTTP headers.
            message_key (str | None): Explicit catalog key override.
            message_params (dict[str, Any] | None): Explicit catalog params.
            field (str | None): Input field name, if any.
        """
        context: dict[str, Any] = dict(details or {})
        if message_key is None and "page" in context:
            message_key = "PDF_PAGE_EXTRACT_FAILED"
            if message_params is None:
                message_params = {"page": context["page"]}
        super().__init__(
            message=message,
            code=code,
            status_code=status_code,
            details=context,
            headers=headers,
            message_key=message_key,
            message_params=message_params,
            field=field,
        )


__all__: list[str] = [
    "AssetRefused",
    "PdfDecryptError",
    "PdfExtractError",
    "TemplateNotFound",
]

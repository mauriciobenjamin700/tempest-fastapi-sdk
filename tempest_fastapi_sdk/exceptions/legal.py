"""Exceptions raised by :mod:`tempest_fastapi_sdk.legal`."""

from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException


class LegalDocumentNotFoundException(NotFoundException):
    """Raised for a document type, or a version of it, that does not exist."""

    message: str = "Legal document not found"
    code: str = "LEGAL_DOCUMENT_NOT_FOUND"


class LegalVersionOutdatedException(AppException):
    """Raised when the version the user read is no longer the current one.

    Recording it would prove consent to a text the user did not see.
    ``details["version"]`` is the version to show and ask about again.
    """

    status_code: int = 409
    message: str = "A newer version of this document must be read first"
    code: str = "LEGAL_VERSION_OUTDATED"


__all__: list[str] = [
    "LegalDocumentNotFoundException",
    "LegalVersionOutdatedException",
]

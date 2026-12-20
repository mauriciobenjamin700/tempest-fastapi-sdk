"""Partial re-export of ``tempest_common.pdf.pages`` (#1104).

``PdfDecryptError`` and ``PdfExtractError`` are the SDK's HTTP subclasses
from :mod:`tempest_fastapi_sdk.exceptions.pdf`.
"""

from tempest_common.pdf.pages import PdfExtractorEnum as PdfExtractorEnum
from tempest_common.pdf.pages import PdfPage as PdfPage
from tempest_common.pdf.pages import PdfPagesResult as PdfPagesResult
from tempest_common.pdf.pages import read_pdf_pages as read_pdf_pages

from tempest_fastapi_sdk.exceptions.pdf import PdfDecryptError as PdfDecryptError
from tempest_fastapi_sdk.exceptions.pdf import PdfExtractError as PdfExtractError

__all__: list[str] = [
    "PdfDecryptError",
    "PdfExtractError",
    "PdfExtractorEnum",
    "PdfPage",
    "PdfPagesResult",
    "read_pdf_pages",
]

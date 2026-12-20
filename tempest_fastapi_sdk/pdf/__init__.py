"""PDF generation from HTML templates.

Renders documents — receipts, quotes, paginated reports, contracts,
vouchers — through WeasyPrint, from typed Pydantic payloads and Jinja2
templates the project can shadow file by file.

    from tempest_fastapi_sdk.pdf import PdfRenderer, ReceiptDocument

    renderer = PdfRenderer()
    pdf = await renderer.render_document(
        ReceiptDocument(
            issue_date=date.today(),
            issuer=Party(name="Acme LTDA"),
            payer=Party(name="Ana Souza"),
            amount_cents=125000,
            reference="Consultoria de julho/2026",
        ),
    )

Since 1.3.6 (#1104) the framework-free core is re-exported from
``tempest-common`` (:mod:`tempest_common.pdf`), and the bundled templates
ship in the ``tempest-common`` wheel. The FastAPI router stays in
:mod:`tempest_fastapi_sdk.pdf.router`.

Names load on first access (PEP 562) through :func:`__getattr__`. Type
checkers read the names from the ``TYPE_CHECKING`` block.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.pdf.assets import (
        DEFAULT_MAX_ASSET_BYTES as DEFAULT_MAX_ASSET_BYTES,
    )
    from tempest_fastapi_sdk.pdf.assets import (
        DEFAULT_REMOTE_TIMEOUT as DEFAULT_REMOTE_TIMEOUT,
    )
    from tempest_fastapi_sdk.pdf.assets import AssetPolicy as AssetPolicy
    from tempest_fastapi_sdk.pdf.assets import AssetRefused as AssetRefused
    from tempest_fastapi_sdk.pdf.assets import UrlFetcher as UrlFetcher
    from tempest_fastapi_sdk.pdf.assets import (
        UrlFetcherResponse as UrlFetcherResponse,
    )
    from tempest_fastapi_sdk.pdf.assets import build_url_fetcher as build_url_fetcher
    from tempest_fastapi_sdk.pdf.documents import (
        BUNDLED_DOCUMENTS as BUNDLED_DOCUMENTS,
    )
    from tempest_fastapi_sdk.pdf.documents import Branding as Branding
    from tempest_fastapi_sdk.pdf.documents import Clause as Clause
    from tempest_fastapi_sdk.pdf.documents import (
        ContractDocument as ContractDocument,
    )
    from tempest_fastapi_sdk.pdf.documents import LineItem as LineItem
    from tempest_fastapi_sdk.pdf.documents import Party as Party
    from tempest_fastapi_sdk.pdf.documents import PdfDocument as PdfDocument
    from tempest_fastapi_sdk.pdf.documents import QuoteDocument as QuoteDocument
    from tempest_fastapi_sdk.pdf.documents import ReceiptDocument as ReceiptDocument
    from tempest_fastapi_sdk.pdf.documents import ReportColumn as ReportColumn
    from tempest_fastapi_sdk.pdf.documents import ReportDocument as ReportDocument
    from tempest_fastapi_sdk.pdf.documents import Signatory as Signatory
    from tempest_fastapi_sdk.pdf.documents import VoucherDocument as VoucherDocument
    from tempest_fastapi_sdk.pdf.formatting import (
        MAX_EXTENSO_CENTS as MAX_EXTENSO_CENTS,
    )
    from tempest_fastapi_sdk.pdf.formatting import MONTHS_PT_BR as MONTHS_PT_BR
    from tempest_fastapi_sdk.pdf.formatting import format_cents as format_cents
    from tempest_fastapi_sdk.pdf.formatting import format_date as format_date
    from tempest_fastapi_sdk.pdf.formatting import format_date_long as format_date_long
    from tempest_fastapi_sdk.pdf.formatting import format_document as format_document
    from tempest_fastapi_sdk.pdf.formatting import format_quantity as format_quantity
    from tempest_fastapi_sdk.pdf.formatting import (
        valor_por_extenso as valor_por_extenso,
    )
    from tempest_fastapi_sdk.pdf.pages import PdfDecryptError as PdfDecryptError
    from tempest_fastapi_sdk.pdf.pages import PdfExtractError as PdfExtractError
    from tempest_fastapi_sdk.pdf.pages import PdfExtractorEnum as PdfExtractorEnum
    from tempest_fastapi_sdk.pdf.pages import PdfPage as PdfPage
    from tempest_fastapi_sdk.pdf.pages import PdfPagesResult as PdfPagesResult
    from tempest_fastapi_sdk.pdf.pages import read_pdf_pages as read_pdf_pages
    from tempest_fastapi_sdk.pdf.qr import QR_BORDER as QR_BORDER
    from tempest_fastapi_sdk.pdf.qr import QR_ERROR_CORRECTION as QR_ERROR_CORRECTION
    from tempest_fastapi_sdk.pdf.qr import QR_SCALE as QR_SCALE
    from tempest_fastapi_sdk.pdf.qr import QrErrorLevel as QrErrorLevel
    from tempest_fastapi_sdk.pdf.qr import qr_data_uri as qr_data_uri
    from tempest_fastapi_sdk.pdf.reader import (
        DEFAULT_PAGE_MARKER as DEFAULT_PAGE_MARKER,
    )
    from tempest_fastapi_sdk.pdf.reader import (
        DEFAULT_PARTIAL_PAGE_NOTICE as DEFAULT_PARTIAL_PAGE_NOTICE,
    )
    from tempest_fastapi_sdk.pdf.reader import (
        DEFAULT_TRUNCATION_NOTICE as DEFAULT_TRUNCATION_NOTICE,
    )
    from tempest_fastapi_sdk.pdf.reader import PageText as PageText
    from tempest_fastapi_sdk.pdf.reader import extract_pdf_pages as extract_pdf_pages
    from tempest_fastapi_sdk.pdf.reader import extract_pdf_text as extract_pdf_text
    from tempest_fastapi_sdk.pdf.renderer import (
        BUNDLED_TEMPLATE_DIR as BUNDLED_TEMPLATE_DIR,
    )
    from tempest_fastapi_sdk.pdf.renderer import (
        DEFAULT_MAX_CONCURRENT_RENDERS as DEFAULT_MAX_CONCURRENT_RENDERS,
    )
    from tempest_fastapi_sdk.pdf.renderer import PdfRenderer as PdfRenderer
    from tempest_fastapi_sdk.pdf.renderer import TemplateNotFound as TemplateNotFound
    from tempest_fastapi_sdk.pdf.renderer import (
        bundled_document_names as bundled_document_names,
    )
    from tempest_fastapi_sdk.pdf.renderer import document_schema as document_schema
    from tempest_fastapi_sdk.pdf.router import PDF_MEDIA_TYPE as PDF_MEDIA_TYPE
    from tempest_fastapi_sdk.pdf.router import (
        DocumentListSchema as DocumentListSchema,
    )
    from tempest_fastapi_sdk.pdf.router import (
        DocumentRequestSchema as DocumentRequestSchema,
    )
    from tempest_fastapi_sdk.pdf.router import make_pdf_router as make_pdf_router
    from tempest_fastapi_sdk.pdf.router import safe_filename as safe_filename

_LAZY_ATTRIBUTES: dict[str, str] = {
    "BUNDLED_DOCUMENTS": "tempest_fastapi_sdk.pdf.documents",
    "BUNDLED_TEMPLATE_DIR": "tempest_fastapi_sdk.pdf.renderer",
    "DEFAULT_MAX_ASSET_BYTES": "tempest_fastapi_sdk.pdf.assets",
    "DEFAULT_MAX_CONCURRENT_RENDERS": "tempest_fastapi_sdk.pdf.renderer",
    "DEFAULT_PAGE_MARKER": "tempest_fastapi_sdk.pdf.reader",
    "DEFAULT_PARTIAL_PAGE_NOTICE": "tempest_fastapi_sdk.pdf.reader",
    "DEFAULT_REMOTE_TIMEOUT": "tempest_fastapi_sdk.pdf.assets",
    "DEFAULT_TRUNCATION_NOTICE": "tempest_fastapi_sdk.pdf.reader",
    "MAX_EXTENSO_CENTS": "tempest_fastapi_sdk.pdf.formatting",
    "MONTHS_PT_BR": "tempest_fastapi_sdk.pdf.formatting",
    "PDF_MEDIA_TYPE": "tempest_fastapi_sdk.pdf.router",
    "QR_BORDER": "tempest_fastapi_sdk.pdf.qr",
    "QR_ERROR_CORRECTION": "tempest_fastapi_sdk.pdf.qr",
    "QR_SCALE": "tempest_fastapi_sdk.pdf.qr",
    "AssetPolicy": "tempest_fastapi_sdk.pdf.assets",
    "AssetRefused": "tempest_fastapi_sdk.pdf.assets",
    "Branding": "tempest_fastapi_sdk.pdf.documents",
    "Clause": "tempest_fastapi_sdk.pdf.documents",
    "ContractDocument": "tempest_fastapi_sdk.pdf.documents",
    "DocumentListSchema": "tempest_fastapi_sdk.pdf.router",
    "DocumentRequestSchema": "tempest_fastapi_sdk.pdf.router",
    "LineItem": "tempest_fastapi_sdk.pdf.documents",
    "PageText": "tempest_fastapi_sdk.pdf.reader",
    "Party": "tempest_fastapi_sdk.pdf.documents",
    "PdfDecryptError": "tempest_fastapi_sdk.pdf.pages",
    "PdfDocument": "tempest_fastapi_sdk.pdf.documents",
    "PdfExtractError": "tempest_fastapi_sdk.pdf.pages",
    "PdfExtractorEnum": "tempest_fastapi_sdk.pdf.pages",
    "PdfPage": "tempest_fastapi_sdk.pdf.pages",
    "PdfPagesResult": "tempest_fastapi_sdk.pdf.pages",
    "PdfRenderer": "tempest_fastapi_sdk.pdf.renderer",
    "QrErrorLevel": "tempest_fastapi_sdk.pdf.qr",
    "QuoteDocument": "tempest_fastapi_sdk.pdf.documents",
    "ReceiptDocument": "tempest_fastapi_sdk.pdf.documents",
    "ReportColumn": "tempest_fastapi_sdk.pdf.documents",
    "ReportDocument": "tempest_fastapi_sdk.pdf.documents",
    "Signatory": "tempest_fastapi_sdk.pdf.documents",
    "TemplateNotFound": "tempest_fastapi_sdk.pdf.renderer",
    "UrlFetcher": "tempest_fastapi_sdk.pdf.assets",
    "UrlFetcherResponse": "tempest_fastapi_sdk.pdf.assets",
    "VoucherDocument": "tempest_fastapi_sdk.pdf.documents",
    "build_url_fetcher": "tempest_fastapi_sdk.pdf.assets",
    "bundled_document_names": "tempest_fastapi_sdk.pdf.renderer",
    "document_schema": "tempest_fastapi_sdk.pdf.renderer",
    "extract_pdf_pages": "tempest_fastapi_sdk.pdf.reader",
    "extract_pdf_text": "tempest_fastapi_sdk.pdf.reader",
    "format_cents": "tempest_fastapi_sdk.pdf.formatting",
    "format_date": "tempest_fastapi_sdk.pdf.formatting",
    "format_date_long": "tempest_fastapi_sdk.pdf.formatting",
    "format_document": "tempest_fastapi_sdk.pdf.formatting",
    "format_quantity": "tempest_fastapi_sdk.pdf.formatting",
    "make_pdf_router": "tempest_fastapi_sdk.pdf.router",
    "qr_data_uri": "tempest_fastapi_sdk.pdf.qr",
    "read_pdf_pages": "tempest_fastapi_sdk.pdf.pages",
    "safe_filename": "tempest_fastapi_sdk.pdf.router",
    "valor_por_extenso": "tempest_fastapi_sdk.pdf.formatting",
}
"""Exported name → submodule that defines it, for :func:`__getattr__`."""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Import an exported name on first access and cache it.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The object the defining submodule exports under ``name``,
            or the submodule itself.
        """
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "BUNDLED_DOCUMENTS",
    "BUNDLED_TEMPLATE_DIR",
    "DEFAULT_MAX_ASSET_BYTES",
    "DEFAULT_MAX_CONCURRENT_RENDERS",
    "DEFAULT_PAGE_MARKER",
    "DEFAULT_PARTIAL_PAGE_NOTICE",
    "DEFAULT_REMOTE_TIMEOUT",
    "DEFAULT_TRUNCATION_NOTICE",
    "MAX_EXTENSO_CENTS",
    "MONTHS_PT_BR",
    "PDF_MEDIA_TYPE",
    "QR_BORDER",
    "QR_ERROR_CORRECTION",
    "QR_SCALE",
    "AssetPolicy",
    "AssetRefused",
    "Branding",
    "Clause",
    "ContractDocument",
    "DocumentListSchema",
    "DocumentRequestSchema",
    "LineItem",
    "PageText",
    "Party",
    "PdfDecryptError",
    "PdfDocument",
    "PdfExtractError",
    "PdfExtractorEnum",
    "PdfPage",
    "PdfPagesResult",
    "PdfRenderer",
    "QrErrorLevel",
    "QuoteDocument",
    "ReceiptDocument",
    "ReportColumn",
    "ReportDocument",
    "Signatory",
    "TemplateNotFound",
    "UrlFetcher",
    "UrlFetcherResponse",
    "VoucherDocument",
    "build_url_fetcher",
    "bundled_document_names",
    "document_schema",
    "extract_pdf_pages",
    "extract_pdf_text",
    "format_cents",
    "format_date",
    "format_date_long",
    "format_document",
    "format_quantity",
    "make_pdf_router",
    "qr_data_uri",
    "read_pdf_pages",
    "safe_filename",
    "valor_por_extenso",
]

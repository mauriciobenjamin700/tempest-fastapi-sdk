"""Re-export of ``tempest_common.pdf.reader`` (#1104)."""

from tempest_common.pdf.reader import DEFAULT_PAGE_MARKER as DEFAULT_PAGE_MARKER
from tempest_common.pdf.reader import (
    DEFAULT_PARTIAL_PAGE_NOTICE as DEFAULT_PARTIAL_PAGE_NOTICE,
)
from tempest_common.pdf.reader import (
    DEFAULT_TRUNCATION_NOTICE as DEFAULT_TRUNCATION_NOTICE,
)
from tempest_common.pdf.reader import PageText as PageText
from tempest_common.pdf.reader import extract_pdf_pages as extract_pdf_pages
from tempest_common.pdf.reader import extract_pdf_text as extract_pdf_text

__all__: list[str] = [
    "DEFAULT_PAGE_MARKER",
    "DEFAULT_PARTIAL_PAGE_NOTICE",
    "DEFAULT_TRUNCATION_NOTICE",
    "PageText",
    "extract_pdf_pages",
    "extract_pdf_text",
]

"""Raw Markdown, or a zip of Markdown and images, to PDF.

Re-exported from :mod:`tempest_common.slides.markdown_pdf` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.slides.markdown_pdf``, the
module whose code reads it.
"""

from tempest_common.slides.markdown_pdf import (
    DEFAULT_DOCUMENT_TITLE as DEFAULT_DOCUMENT_TITLE,
)
from tempest_common.slides.markdown_pdf import (
    DEFAULT_MAX_ARCHIVE_BYTES as DEFAULT_MAX_ARCHIVE_BYTES,
)
from tempest_common.slides.markdown_pdf import (
    DEFAULT_MAX_ARCHIVE_MEMBERS as DEFAULT_MAX_ARCHIVE_MEMBERS,
)
from tempest_common.slides.markdown_pdf import (
    DEFAULT_MERMAID_ERROR as DEFAULT_MERMAID_ERROR,
)
from tempest_common.slides.markdown_pdf import (
    MARKDOWN_EXTENSIONS as MARKDOWN_EXTENSIONS,
)
from tempest_common.slides.markdown_pdf import MarkdownPdf as MarkdownPdf
from tempest_common.slides.markdown_pdf import (
    MarkdownPdfRenderer as MarkdownPdfRenderer,
)

__all__: list[str] = [
    "DEFAULT_DOCUMENT_TITLE",
    "DEFAULT_MAX_ARCHIVE_BYTES",
    "DEFAULT_MAX_ARCHIVE_MEMBERS",
    "DEFAULT_MERMAID_ERROR",
    "MARKDOWN_EXTENSIONS",
    "MarkdownPdf",
    "MarkdownPdfRenderer",
]

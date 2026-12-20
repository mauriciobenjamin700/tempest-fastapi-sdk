"""Partial re-export of ``tempest_common.pdf.renderer`` (#1104).

``TemplateNotFound`` is the SDK's HTTP subclass from
:mod:`tempest_fastapi_sdk.exceptions.pdf`.
"""

from tempest_common.pdf.renderer import (
    BUNDLED_TEMPLATE_DIR as BUNDLED_TEMPLATE_DIR,
)
from tempest_common.pdf.renderer import (
    DEFAULT_MAX_CONCURRENT_RENDERS as DEFAULT_MAX_CONCURRENT_RENDERS,
)
from tempest_common.pdf.renderer import PdfRenderer as PdfRenderer
from tempest_common.pdf.renderer import (
    bundled_document_names as bundled_document_names,
)
from tempest_common.pdf.renderer import document_schema as document_schema

from tempest_fastapi_sdk.exceptions.pdf import TemplateNotFound as TemplateNotFound

__all__: list[str] = [
    "BUNDLED_TEMPLATE_DIR",
    "DEFAULT_MAX_CONCURRENT_RENDERS",
    "PdfRenderer",
    "TemplateNotFound",
    "bundled_document_names",
    "document_schema",
]

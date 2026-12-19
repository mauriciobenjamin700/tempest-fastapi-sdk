"""Stable media types and :func:`guess_media_type`, independent of the host.

Re-exported from :mod:`tempest_common.media.media_types`
(``tempest-common``). Every name below is the object defined there, not a copy.
A test that monkeypatches a module global patches
``tempest_common.media.media_types``, the module whose code reads it.
"""

from tempest_common.media.media_types import _IMAGE_EXTENSIONS as _IMAGE_EXTENSIONS
from tempest_common.media.media_types import _KNOWN_MEDIA_TYPES as _KNOWN_MEDIA_TYPES
from tempest_common.media.media_types import DOCX_MEDIA_TYPE as DOCX_MEDIA_TYPE
from tempest_common.media.media_types import PPTX_MEDIA_TYPE as PPTX_MEDIA_TYPE
from tempest_common.media.media_types import XLSX_MEDIA_TYPE as XLSX_MEDIA_TYPE
from tempest_common.media.media_types import ImageMediaTypeEnum as ImageMediaTypeEnum
from tempest_common.media.media_types import guess_media_type as guess_media_type
from tempest_common.media.sniff import _MIME_ALIASES as _MIME_ALIASES

__all__: list[str] = [
    "DOCX_MEDIA_TYPE",
    "PPTX_MEDIA_TYPE",
    "XLSX_MEDIA_TYPE",
    "ImageMediaTypeEnum",
    "guess_media_type",
]

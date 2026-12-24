"""Re-encode a user image without the metadata it was sent with.

Re-exported from :mod:`tempest_common.images.metadata` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.images.metadata``, the
module whose code reads it.

Requires the ``[image]`` extra, imported on the first call.

The common code raises through ``tempest_common.errors.make_error``. This
module registers the SDK exceptions on import (``register_extracted_errors``),
so importing it alone raises ``ImageDecodeException``,
``ImageTypeMismatchException``, ``ImageFormatUnsupportedException`` and
``ImageTooLargeException`` without loading FastAPI until one is raised.
"""

from tempest_common.images.metadata import DEFAULT_JPEG_QUALITY as DEFAULT_JPEG_QUALITY
from tempest_common.images.metadata import (
    DEFAULT_MAX_IMAGE_PIXELS as DEFAULT_MAX_IMAGE_PIXELS,
)
from tempest_common.images.metadata import DEFAULT_WEBP_QUALITY as DEFAULT_WEBP_QUALITY
from tempest_common.images.metadata import strip_image_metadata as strip_image_metadata

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

register_extracted_errors("tempest_common.images", "tempest_common.media")

__all__: list[str] = [
    "DEFAULT_JPEG_QUALITY",
    "DEFAULT_MAX_IMAGE_PIXELS",
    "DEFAULT_WEBP_QUALITY",
    "strip_image_metadata",
]

"""Pillow decode that refuses truncated images.

Re-exported from :mod:`tempest_common.images.decode` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.images.decode``, the
module whose code reads it.
"""

from tempest_common.images.decode import ImageStream as ImageStream
from tempest_common.images.decode import TruncatedImageError as TruncatedImageError
from tempest_common.images.decode import decode_image as decode_image

__all__: list[str] = [
    "ImageStream",
    "TruncatedImageError",
    "decode_image",
]

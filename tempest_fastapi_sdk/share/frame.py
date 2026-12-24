"""The shareable frame, story or square, with a QR code.

Re-exported from :mod:`tempest_common.share.frame` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.share.frame``, the
module whose code reads it.
"""

from tempest_common.share.frame import LAYOUTS as LAYOUTS
from tempest_common.share.frame import MAX_PHOTO_PIXELS as MAX_PHOTO_PIXELS
from tempest_common.share.frame import QR_QUIET_ZONE_MODULES as QR_QUIET_ZONE_MODULES
from tempest_common.share.frame import ShareFrameRenderer as ShareFrameRenderer
from tempest_common.share.frame import _initials as _initials

__all__: list[str] = [
    "LAYOUTS",
    "MAX_PHOTO_PIXELS",
    "QR_QUIET_ZONE_MODULES",
    "ShareFrameRenderer",
]

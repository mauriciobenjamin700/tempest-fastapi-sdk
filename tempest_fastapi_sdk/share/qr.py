"""QR codes with the brand logo inside.

Re-exported from :mod:`tempest_common.share.qr` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.share.qr``, the
module whose code reads it.
"""

from tempest_common.share.qr import DEFAULT_QR_LOGO_FRACTION as DEFAULT_QR_LOGO_FRACTION
from tempest_common.share.qr import MAX_QR_LOGO_FRACTION as MAX_QR_LOGO_FRACTION
from tempest_common.share.qr import MAX_QR_LOGO_PIXELS as MAX_QR_LOGO_PIXELS
from tempest_common.share.qr import QR_LOGO_PADDING_MODULES as QR_LOGO_PADDING_MODULES
from tempest_common.share.qr import decode_logo as decode_logo
from tempest_common.share.qr import qr_image as qr_image
from tempest_common.share.qr import render_qr as render_qr

__all__: list[str] = [
    "DEFAULT_QR_LOGO_FRACTION",
    "MAX_QR_LOGO_FRACTION",
    "MAX_QR_LOGO_PIXELS",
    "QR_LOGO_PADDING_MODULES",
    "decode_logo",
    "qr_image",
    "render_qr",
]

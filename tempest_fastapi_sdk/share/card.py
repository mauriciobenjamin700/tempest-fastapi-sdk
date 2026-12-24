"""The 1200x630 Open Graph card.

Re-exported from :mod:`tempest_common.share.card` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.share.card``, the
module whose code reads it.
"""

from tempest_common.share.card import DEFAULT_FONT_CANDIDATES as DEFAULT_FONT_CANDIDATES
from tempest_common.share.card import LOGO_HEIGHT as LOGO_HEIGHT
from tempest_common.share.card import MARGIN as MARGIN
from tempest_common.share.card import MAX_LOGO_PIXELS as MAX_LOGO_PIXELS
from tempest_common.share.card import MAX_LOGO_WIDTH as MAX_LOGO_WIDTH
from tempest_common.share.card import OG_IMAGE_HEIGHT as OG_IMAGE_HEIGHT
from tempest_common.share.card import OG_IMAGE_WIDTH as OG_IMAGE_WIDTH
from tempest_common.share.card import ShareCardRenderer as ShareCardRenderer
from tempest_common.share.card import card_etag as card_etag

__all__: list[str] = [
    "DEFAULT_FONT_CANDIDATES",
    "LOGO_HEIGHT",
    "MARGIN",
    "MAX_LOGO_PIXELS",
    "MAX_LOGO_WIDTH",
    "OG_IMAGE_HEIGHT",
    "OG_IMAGE_WIDTH",
    "ShareCardRenderer",
    "card_etag",
]

"""Schemas of the link preview, the card and the frame.

Re-exported from :mod:`tempest_common.share.schemas` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.share.schemas``, the
module whose code reads it.
"""

from tempest_common.share.schemas import ALLOWED_URL_SCHEMES as ALLOWED_URL_SCHEMES
from tempest_common.share.schemas import ShareCardLineSchema as ShareCardLineSchema
from tempest_common.share.schemas import ShareCardSchema as ShareCardSchema
from tempest_common.share.schemas import ShareFrameLayoutEnum as ShareFrameLayoutEnum
from tempest_common.share.schemas import ShareFrameSchema as ShareFrameSchema
from tempest_common.share.schemas import SharePreviewSchema as SharePreviewSchema
from tempest_common.share.schemas import collapse_whitespace as collapse_whitespace
from tempest_common.share.schemas import (
    require_absolute_http_url as require_absolute_http_url,
)

__all__: list[str] = [
    "ALLOWED_URL_SCHEMES",
    "ShareCardLineSchema",
    "ShareCardSchema",
    "ShareFrameLayoutEnum",
    "ShareFrameSchema",
    "SharePreviewSchema",
    "collapse_whitespace",
    "require_absolute_http_url",
]

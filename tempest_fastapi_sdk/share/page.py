"""The Open Graph HTML page of a shared item.

Re-exported from :mod:`tempest_common.share.page` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.share.page``, the
module whose code reads it.
"""

from tempest_common.share.page import render_share_page as render_share_page

__all__: list[str] = [
    "render_share_page",
]

"""Pagination: page links for a paginated listing.

Re-exported from :mod:`tempestweb.ssr_kit.components.pagination` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.components.pagination``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.components.pagination import Pagination as Pagination
from tempestweb.ssr_kit.components.pagination import (
    PaginationEnvelopeLike as PaginationEnvelopeLike,
)
from tempestweb.ssr_kit.components.pagination import pagination_for as pagination_for

__all__: list[str] = [
    "Pagination",
    "PaginationEnvelopeLike",
    "pagination_for",
]

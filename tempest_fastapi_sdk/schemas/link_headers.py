"""RFC 5988 / RFC 8288 ``Link`` header builder for paginated responses.

Re-exported from :mod:`tempest_common.schemas.link_headers`
(``tempest-common``). Every name below is the object defined there, not a copy.
A test that monkeypatches a module global patches
``tempest_common.schemas.link_headers``, the module whose code reads it.
"""

from tempest_common.schemas.link_headers import (
    build_pagination_link_header as build_pagination_link_header,
)

__all__: list[str] = [
    "build_pagination_link_header",
]

"""HTTP validators and byte ranges shared by the SDK's response builders.

Re-exported from :mod:`tempest_common.http.validators` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.http.validators``,
the module whose code reads it.

A header that cannot be read (a digit run ``int`` refuses, a date no
``datetime`` holds) is ignored, as RFC 9110 asks, and never raises.
"""

from tempest_common.http.validators import ByteRange as ByteRange
from tempest_common.http.validators import (
    RangeNotSatisfiableError as RangeNotSatisfiableError,
)
from tempest_common.http.validators import etag_matches as etag_matches
from tempest_common.http.validators import format_http_date as format_http_date
from tempest_common.http.validators import if_range_allows as if_range_allows
from tempest_common.http.validators import is_not_modified as is_not_modified
from tempest_common.http.validators import parse_http_date as parse_http_date
from tempest_common.http.validators import resolve_byte_range as resolve_byte_range
from tempest_common.http.validators import to_http_datetime as to_http_datetime

__all__: list[str] = [
    "ByteRange",
    "RangeNotSatisfiableError",
    "etag_matches",
    "format_http_date",
    "if_range_allows",
    "is_not_modified",
    "parse_http_date",
    "resolve_byte_range",
    "to_http_datetime",
]

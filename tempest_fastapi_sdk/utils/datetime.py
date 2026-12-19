"""Datetime helpers used by the SDK base schemas.

Re-exported from :mod:`tempest_common.utils.datetime` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.utils.datetime``, the
module whose code reads it.
"""

from tempest_common.utils.datetime import to_utc as to_utc
from tempest_common.utils.datetime import utcnow as utcnow

__all__: list[str] = [
    "to_utc",
    "utcnow",
]

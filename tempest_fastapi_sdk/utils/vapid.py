"""The rule a VAPID ``sub`` claim has to satisfy, checked before any send.

Re-exported from :mod:`tempest_common.security.vapid` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.security.vapid``,
the module whose code reads it.
"""

from tempest_common.security.vapid import VAPID_SUBJECT_PATTERN as VAPID_SUBJECT_PATTERN
from tempest_common.security.vapid import check_vapid_subject as check_vapid_subject
from tempest_common.security.vapid import (
    is_valid_vapid_subject as is_valid_vapid_subject,
)

__all__: list[str] = [
    "VAPID_SUBJECT_PATTERN",
    "check_vapid_subject",
    "is_valid_vapid_subject",
]

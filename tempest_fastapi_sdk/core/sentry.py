"""A Sentry ``before_send`` that redacts credentials by value.

Re-exported from :mod:`tempest_common.redaction.sentry` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.redaction.sentry``, the
module whose code reads it.
"""

from tempest_common.redaction.sentry import SENTRY_FILTERED as SENTRY_FILTERED
from tempest_common.redaction.sentry import SENTRY_META_KEY as SENTRY_META_KEY
from tempest_common.redaction.sentry import SentryBeforeSend as SentryBeforeSend
from tempest_common.redaction.sentry import (
    make_sentry_before_send as make_sentry_before_send,
)

__all__: list[str] = [
    "SENTRY_FILTERED",
    "SENTRY_META_KEY",
    "SentryBeforeSend",
    "make_sentry_before_send",
]

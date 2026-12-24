"""Turn Sentry on, the same way in the API and in the workers.

Re-exported from :mod:`tempest_common.redaction.sentry_init` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.redaction.sentry_init``, the
module whose code reads it.
"""

from tempest_common.redaction.sentry_init import (
    SENTRY_COMPONENT_TAG as SENTRY_COMPONENT_TAG,
)
from tempest_common.redaction.sentry_init import (
    SENTRY_INSTALL_HINT as SENTRY_INSTALL_HINT,
)
from tempest_common.redaction.sentry_init import (
    SentryComponentEnum as SentryComponentEnum,
)
from tempest_common.redaction.sentry_init import init_sentry as init_sentry

__all__: list[str] = [
    "SENTRY_COMPONENT_TAG",
    "SENTRY_INSTALL_HINT",
    "SentryComponentEnum",
    "init_sentry",
]

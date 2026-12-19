"""Redaction of personal data and credentials from log records.

Re-exported from :mod:`tempest_common.redaction.policy` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.redaction.policy``, the
module whose code reads it.
"""

from tempest_common.redaction.policy import BEARER_PATTERN as BEARER_PATTERN
from tempest_common.redaction.policy import (
    CAPABILITY_PATH_PATTERN as CAPABILITY_PATH_PATTERN,
)
from tempest_common.redaction.policy import (
    CAPABILITY_PATH_SEGMENTS as CAPABILITY_PATH_SEGMENTS,
)
from tempest_common.redaction.policy import (
    CAPABILITY_QUERY_PATTERN as CAPABILITY_QUERY_PATTERN,
)
from tempest_common.redaction.policy import DEFAULT_REDACT_KEYS as DEFAULT_REDACT_KEYS
from tempest_common.redaction.policy import (
    DEFAULT_REDACT_PATTERNS as DEFAULT_REDACT_PATTERNS,
)
from tempest_common.redaction.policy import EMAIL_PATTERN as EMAIL_PATTERN
from tempest_common.redaction.policy import JWT_PATTERN as JWT_PATTERN
from tempest_common.redaction.policy import REDACTED as REDACTED
from tempest_common.redaction.policy import SECRET_KEY_PATTERN as SECRET_KEY_PATTERN
from tempest_common.redaction.policy import RedactedValue as RedactedValue
from tempest_common.redaction.policy import RedactionFilter as RedactionFilter
from tempest_common.redaction.policy import RedactionPolicy as RedactionPolicy
from tempest_common.redaction.policy import (
    redact_capability_url as redact_capability_url,
)

__all__: list[str] = [
    "BEARER_PATTERN",
    "CAPABILITY_PATH_PATTERN",
    "CAPABILITY_PATH_SEGMENTS",
    "CAPABILITY_QUERY_PATTERN",
    "DEFAULT_REDACT_KEYS",
    "DEFAULT_REDACT_PATTERNS",
    "EMAIL_PATTERN",
    "JWT_PATTERN",
    "REDACTED",
    "SECRET_KEY_PATTERN",
    "RedactedValue",
    "RedactionFilter",
    "RedactionPolicy",
    "redact_capability_url",
]

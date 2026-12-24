"""Summarize validation errors without the values they refused.

Re-exported from :mod:`tempest_common.redaction.exceptions`
(``tempest-common``). Every name below is the object defined there, not a
copy. A test that monkeypatches a module global patches
``tempest_common.redaction.exceptions``, the module whose code reads it.
"""

from tempest_common.redaction.exceptions import (
    MAX_DESCRIBED_ERRORS as MAX_DESCRIBED_ERRORS,
)
from tempest_common.redaction.exceptions import (
    WITHHELD_VALIDATION_MESSAGE as WITHHELD_VALIDATION_MESSAGE,
)
from tempest_common.redaction.exceptions import (
    describe_validation_errors as describe_validation_errors,
)

__all__: list[str] = [
    "MAX_DESCRIBED_ERRORS",
    "WITHHELD_VALIDATION_MESSAGE",
    "describe_validation_errors",
]

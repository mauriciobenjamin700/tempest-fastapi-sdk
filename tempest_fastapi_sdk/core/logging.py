"""Structured JSON logging with request-ID correlation.

Re-exported from :mod:`tempest_common.logging.config` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.logging.config``, the
module whose code reads it.

The configure-once latch ``_root_configured`` lives in
:mod:`tempest_common.logging.config`; a test that resets it writes it there.
"""

from tempest_common.logging.config import (
    DEFAULT_LOG_BACKUP_COUNT as DEFAULT_LOG_BACKUP_COUNT,
)
from tempest_common.logging.config import DEFAULT_LOG_MAX_BYTES as DEFAULT_LOG_MAX_BYTES
from tempest_common.logging.config import HTTP_500_LOG_FILE as HTTP_500_LOG_FILE
from tempest_common.logging.config import HTTP_500_MARKER as HTTP_500_MARKER
from tempest_common.logging.config import LEVEL_LOG_FILES as LEVEL_LOG_FILES
from tempest_common.logging.config import (
    LOG_ROTATE_WHEN_CHOICES as LOG_ROTATE_WHEN_CHOICES,
)
from tempest_common.logging.config import JSONFormatter as JSONFormatter
from tempest_common.logging.config import configure_logging as configure_logging
from tempest_common.logging.config import configure_root_once as configure_root_once
from tempest_common.logging.config import reinitialize_logging as reinitialize_logging
from tempest_common.logging.config import validate_rotate_when as validate_rotate_when

__all__: list[str] = [
    "DEFAULT_LOG_BACKUP_COUNT",
    "DEFAULT_LOG_MAX_BYTES",
    "HTTP_500_LOG_FILE",
    "HTTP_500_MARKER",
    "LEVEL_LOG_FILES",
    "LOG_ROTATE_WHEN_CHOICES",
    "JSONFormatter",
    "configure_logging",
    "configure_root_once",
    "reinitialize_logging",
    "validate_rotate_when",
]

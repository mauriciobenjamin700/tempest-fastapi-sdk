"""Decide whether an alert goes out: deduplication, ceiling and delivery.

Re-exported from :mod:`tempest_common.alerts.notifier` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.alerts.notifier``, the
module whose code reads it.

What it logs comes from the logger ``tempest_common.alerts``.
"""

from tempest_common.alerts.notifier import (
    DEFAULT_ALERT_MAX_TRACKED_KEYS as DEFAULT_ALERT_MAX_TRACKED_KEYS,
)
from tempest_common.alerts.notifier import (
    SUPPRESSED_COUNT_TTL_SECONDS as SUPPRESSED_COUNT_TTL_SECONDS,
)
from tempest_common.alerts.notifier import AlertNotifier as AlertNotifier
from tempest_common.alerts.notifier import logger as logger

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

register_extracted_errors("tempest_common.alerts")

__all__: list[str] = [
    "DEFAULT_ALERT_MAX_TRACKED_KEYS",
    "SUPPRESSED_COUNT_TTL_SECONDS",
    "AlertNotifier",
]

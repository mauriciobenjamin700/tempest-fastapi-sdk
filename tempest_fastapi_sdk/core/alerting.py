"""Severity levels and defaults shared by the alerts and the crash reports.

Re-exported from :mod:`tempest_common.alerts.vocabulary` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.alerts.vocabulary``, the
module whose code reads it.
"""

from tempest_common.alerts.vocabulary import (
    DEFAULT_ALERT_MAX_PER_WINDOW as DEFAULT_ALERT_MAX_PER_WINDOW,
)
from tempest_common.alerts.vocabulary import (
    DEFAULT_ALERT_SUBJECT_PREFIX as DEFAULT_ALERT_SUBJECT_PREFIX,
)
from tempest_common.alerts.vocabulary import (
    DEFAULT_ALERT_WINDOW_SECONDS as DEFAULT_ALERT_WINDOW_SECONDS,
)
from tempest_common.alerts.vocabulary import (
    AppErrorSeverityEnum as AppErrorSeverityEnum,
)

__all__: list[str] = [
    "DEFAULT_ALERT_MAX_PER_WINDOW",
    "DEFAULT_ALERT_SUBJECT_PREFIX",
    "DEFAULT_ALERT_WINDOW_SECONDS",
    "AppErrorSeverityEnum",
]

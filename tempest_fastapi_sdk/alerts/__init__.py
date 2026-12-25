"""E-mail the admins when the API answers a ``5xx`` or the app crashes.

Three pieces, each replaceable:

* :class:`AlertNotifier` decides whether an alert goes out — one delivery
  per fingerprint per window, a per-source ceiling per window, never raising.
* :class:`EmailAlertChannel` delivers it as plain text through any
  :class:`AdminMailer` (``EmailUtils`` as is). Another
  :class:`AlertChannel` (push, chat webhook) plugs in the same place.
* :func:`static_recipients` (``ALERT_EMAILS``) or
  :func:`admin_recipients` (active admins in the user table) say who.

Wiring: :func:`make_server_error_alert` is the ``on_server_error`` of
:func:`~tempest_fastapi_sdk.register_exception_handlers`, and
:class:`~tempest_fastapi_sdk.app_errors.AppErrorService` takes the notifier
for crash reports at or above a severity. Outside the request,
:class:`AlertingDeadLetterSink` alerts on a task (TaskIQ) or a consumer
(FastStream) that failed terminally, composed with the sink that stores it, and
:func:`make_dependency_alert` is the ``on_down`` and ``on_up`` of a
:class:`~tempest_fastapi_sdk.core.DependencyMonitor`.
"""

from tempest_fastapi_sdk.alerts.builders import (
    ALERT_SUMMARY_MAX_LENGTH as ALERT_SUMMARY_MAX_LENGTH,
)
from tempest_fastapi_sdk.alerts.builders import (
    ALERT_TRACEBACK_MAX_FRAMES as ALERT_TRACEBACK_MAX_FRAMES,
)
from tempest_fastapi_sdk.alerts.builders import UNMATCHED_ROUTE as UNMATCHED_ROUTE
from tempest_fastapi_sdk.alerts.builders import (
    UNNAMED_DEAD_LETTER as UNNAMED_DEAD_LETTER,
)
from tempest_fastapi_sdk.alerts.builders import app_error_alert as app_error_alert
from tempest_fastapi_sdk.alerts.builders import dead_letter_alert as dead_letter_alert
from tempest_fastapi_sdk.alerts.builders import dependency_alert as dependency_alert
from tempest_fastapi_sdk.alerts.builders import fingerprint_of as fingerprint_of
from tempest_fastapi_sdk.alerts.builders import frames_of as frames_of
from tempest_fastapi_sdk.alerts.builders import (
    make_dependency_alert as make_dependency_alert,
)
from tempest_fastapi_sdk.alerts.builders import (
    make_server_error_alert as make_server_error_alert,
)
from tempest_fastapi_sdk.alerts.builders import route_of as route_of
from tempest_fastapi_sdk.alerts.builders import server_error_alert as server_error_alert
from tempest_fastapi_sdk.alerts.builders import status_of as status_of
from tempest_fastapi_sdk.alerts.channels import EmailAlertChannel as EmailAlertChannel
from tempest_fastapi_sdk.alerts.dead_letter import (
    AlertingDeadLetterSink as AlertingDeadLetterSink,
)
from tempest_fastapi_sdk.alerts.notifier import (
    DEFAULT_ALERT_MAX_TRACKED_KEYS as DEFAULT_ALERT_MAX_TRACKED_KEYS,
)
from tempest_fastapi_sdk.alerts.notifier import (
    SUPPRESSED_COUNT_TTL_SECONDS as SUPPRESSED_COUNT_TTL_SECONDS,
)
from tempest_fastapi_sdk.alerts.notifier import AlertNotifier as AlertNotifier
from tempest_fastapi_sdk.alerts.protocols import AdminMailer as AdminMailer
from tempest_fastapi_sdk.alerts.protocols import AlertChannel as AlertChannel
from tempest_fastapi_sdk.alerts.protocols import (
    AlertRecipientsProvider as AlertRecipientsProvider,
)
from tempest_fastapi_sdk.alerts.recipients import admin_recipients as admin_recipients
from tempest_fastapi_sdk.alerts.recipients import (
    static_recipients as static_recipients,
)
from tempest_fastapi_sdk.alerts.schemas import AlertSchema as AlertSchema
from tempest_fastapi_sdk.alerts.schemas import AlertSourceEnum as AlertSourceEnum
from tempest_fastapi_sdk.core.alerting import (
    DEFAULT_ALERT_MAX_PER_WINDOW as DEFAULT_ALERT_MAX_PER_WINDOW,
)
from tempest_fastapi_sdk.core.alerting import (
    DEFAULT_ALERT_SUBJECT_PREFIX as DEFAULT_ALERT_SUBJECT_PREFIX,
)
from tempest_fastapi_sdk.core.alerting import (
    DEFAULT_ALERT_WINDOW_SECONDS as DEFAULT_ALERT_WINDOW_SECONDS,
)

__all__: list[str] = [
    "ALERT_SUMMARY_MAX_LENGTH",
    "ALERT_TRACEBACK_MAX_FRAMES",
    "DEFAULT_ALERT_MAX_PER_WINDOW",
    "DEFAULT_ALERT_MAX_TRACKED_KEYS",
    "DEFAULT_ALERT_SUBJECT_PREFIX",
    "DEFAULT_ALERT_WINDOW_SECONDS",
    "SUPPRESSED_COUNT_TTL_SECONDS",
    "UNMATCHED_ROUTE",
    "UNNAMED_DEAD_LETTER",
    "AdminMailer",
    "AlertChannel",
    "AlertNotifier",
    "AlertRecipientsProvider",
    "AlertSchema",
    "AlertSourceEnum",
    "AlertingDeadLetterSink",
    "EmailAlertChannel",
    "admin_recipients",
    "app_error_alert",
    "dead_letter_alert",
    "dependency_alert",
    "fingerprint_of",
    "frames_of",
    "make_dependency_alert",
    "make_server_error_alert",
    "route_of",
    "server_error_alert",
    "static_recipients",
]

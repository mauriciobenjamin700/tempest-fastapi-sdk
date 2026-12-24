"""What an alert channel, a mailer and a recipients provider must offer.

Re-exported from :mod:`tempest_common.alerts.protocols` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.alerts.protocols``, the
module whose code reads it.
"""

from tempest_common.alerts.protocols import AdminMailer as AdminMailer
from tempest_common.alerts.protocols import AlertChannel as AlertChannel
from tempest_common.alerts.protocols import (
    AlertRecipientsProvider as AlertRecipientsProvider,
)

__all__: list[str] = ["AdminMailer", "AlertChannel", "AlertRecipientsProvider"]

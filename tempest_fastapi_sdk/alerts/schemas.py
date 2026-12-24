"""The alert handed to a channel, and where it came from.

Re-exported from :mod:`tempest_common.alerts.schemas` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.alerts.schemas``, the
module whose code reads it.
"""

from tempest_common.alerts.schemas import AlertSchema as AlertSchema
from tempest_common.alerts.schemas import AlertSourceEnum as AlertSourceEnum

__all__: list[str] = ["AlertSchema", "AlertSourceEnum"]

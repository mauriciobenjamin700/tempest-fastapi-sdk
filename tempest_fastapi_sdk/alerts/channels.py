"""Deliver an alert as a plain-text e-mail.

Re-exported from :mod:`tempest_common.alerts.channels` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.alerts.channels``, the
module whose code reads it.
"""

from tempest_common.alerts.channels import EmailAlertChannel as EmailAlertChannel

__all__: list[str] = ["EmailAlertChannel"]

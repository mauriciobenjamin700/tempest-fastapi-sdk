"""The verified OpenPix delivery, without the web framework that verifies it.

Re-exported from :mod:`tempest_integrations.payment.openpix._webhook_event`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.payment.openpix._webhook_event import (
    OpenPixWebhookEvent as OpenPixWebhookEvent,
)

__all__: list[str] = [
    "OpenPixWebhookEvent",
]

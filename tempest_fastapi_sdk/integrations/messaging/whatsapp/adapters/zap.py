"""The in-house zap gateway behind the contract.

Re-exported from :mod:`tempest_integrations.messaging.whatsapp.adapters.zap`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.messaging.whatsapp.adapters.zap import (
    ZapWhatsAppProvider as ZapWhatsAppProvider,
)

__all__: list[str] = [
    "ZapWhatsAppProvider",
]

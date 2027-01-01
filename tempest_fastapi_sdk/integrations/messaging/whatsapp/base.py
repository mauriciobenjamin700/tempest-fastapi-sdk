"""The WhatsApp contract every bundled provider is mapped into.

Re-exported from :mod:`tempest_integrations.messaging.whatsapp.base`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.messaging.whatsapp.base import (
    WhatsAppCapabilityEnum as WhatsAppCapabilityEnum,
)
from tempest_integrations.messaging.whatsapp.base import (
    WhatsAppConnectionStatus as WhatsAppConnectionStatus,
)
from tempest_integrations.messaging.whatsapp.base import (
    WhatsAppInboundMessage as WhatsAppInboundMessage,
)
from tempest_integrations.messaging.whatsapp.base import (
    WhatsAppLocation as WhatsAppLocation,
)
from tempest_integrations.messaging.whatsapp.base import WhatsAppMedia as WhatsAppMedia
from tempest_integrations.messaging.whatsapp.base import (
    WhatsAppMessageTypeEnum as WhatsAppMessageTypeEnum,
)
from tempest_integrations.messaging.whatsapp.base import (
    WhatsAppProvider as WhatsAppProvider,
)
from tempest_integrations.messaging.whatsapp.base import (
    WhatsAppProviderNameEnum as WhatsAppProviderNameEnum,
)
from tempest_integrations.messaging.whatsapp.base import (
    WhatsAppSendResult as WhatsAppSendResult,
)

__all__: list[str] = [
    "WhatsAppCapabilityEnum",
    "WhatsAppConnectionStatus",
    "WhatsAppInboundMessage",
    "WhatsAppLocation",
    "WhatsAppMedia",
    "WhatsAppMessageTypeEnum",
    "WhatsAppProvider",
    "WhatsAppProviderNameEnum",
    "WhatsAppSendResult",
]

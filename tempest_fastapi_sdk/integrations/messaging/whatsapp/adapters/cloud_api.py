"""Meta's WhatsApp Cloud API behind the contract.

Re-exported from :mod:`tempest_integrations.messaging.whatsapp.adapters.cloud_api`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.messaging.whatsapp.adapters.cloud_api import (
    CLOUD_API_BASE_URL as CLOUD_API_BASE_URL,
)
from tempest_integrations.messaging.whatsapp.adapters.cloud_api import (
    CLOUD_API_OUTSIDE_WINDOW_CODES as CLOUD_API_OUTSIDE_WINDOW_CODES,
)
from tempest_integrations.messaging.whatsapp.adapters.cloud_api import (
    CLOUD_API_SIGNATURE_HEADER as CLOUD_API_SIGNATURE_HEADER,
)
from tempest_integrations.messaging.whatsapp.adapters.cloud_api import (
    DEFAULT_GRAPH_VERSION as DEFAULT_GRAPH_VERSION,
)
from tempest_integrations.messaging.whatsapp.adapters.cloud_api import (
    META_MEDIA_HOST_SUFFIXES as META_MEDIA_HOST_SUFFIXES,
)
from tempest_integrations.messaging.whatsapp.adapters.cloud_api import (
    CloudApiWhatsAppProvider as CloudApiWhatsAppProvider,
)

__all__: list[str] = [
    "CLOUD_API_BASE_URL",
    "CLOUD_API_OUTSIDE_WINDOW_CODES",
    "CLOUD_API_SIGNATURE_HEADER",
    "DEFAULT_GRAPH_VERSION",
    "META_MEDIA_HOST_SUFFIXES",
    "CloudApiWhatsAppProvider",
]

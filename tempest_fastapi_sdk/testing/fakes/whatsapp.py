"""In-memory WhatsApp provider and webhook builders for tests.

Re-exported from :mod:`tempest_integrations.testing.whatsapp`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.testing.whatsapp import (
    FAKE_WEBHOOK_TOKEN_HEADER as FAKE_WEBHOOK_TOKEN_HEADER,
)
from tempest_integrations.testing.whatsapp import FakeSentMessage as FakeSentMessage
from tempest_integrations.testing.whatsapp import (
    FakeWhatsAppProvider as FakeWhatsAppProvider,
)
from tempest_integrations.testing.whatsapp import (
    make_cloud_api_webhook as make_cloud_api_webhook,
)
from tempest_integrations.testing.whatsapp import (
    make_evolution_webhook as make_evolution_webhook,
)
from tempest_integrations.testing.whatsapp import (
    make_whatsapp_inbound as make_whatsapp_inbound,
)
from tempest_integrations.testing.whatsapp import (
    sign_cloud_api_webhook as sign_cloud_api_webhook,
)

__all__: list[str] = [
    "FAKE_WEBHOOK_TOKEN_HEADER",
    "FakeSentMessage",
    "FakeWhatsAppProvider",
    "make_cloud_api_webhook",
    "make_evolution_webhook",
    "make_whatsapp_inbound",
    "sign_cloud_api_webhook",
]

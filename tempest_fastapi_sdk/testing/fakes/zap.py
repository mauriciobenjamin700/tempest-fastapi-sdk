"""In-memory stand-in for ``ZapClient`` and signed webhook helpers for tests.

Re-exported from :mod:`tempest_integrations.testing.zap`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.testing.zap import FakeZapClient as FakeZapClient
from tempest_integrations.testing.zap import ZapSentLocation as ZapSentLocation
from tempest_integrations.testing.zap import ZapSentStatus as ZapSentStatus
from tempest_integrations.testing.zap import ZapSentText as ZapSentText
from tempest_integrations.testing.zap import make_zap_inbound as make_zap_inbound
from tempest_integrations.testing.zap import make_zap_status as make_zap_status
from tempest_integrations.testing.zap import sign_zap_webhook as sign_zap_webhook

__all__: list[str] = [
    "FakeZapClient",
    "ZapSentLocation",
    "ZapSentStatus",
    "ZapSentText",
    "make_zap_inbound",
    "make_zap_status",
    "sign_zap_webhook",
]

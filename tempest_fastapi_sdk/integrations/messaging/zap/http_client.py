"""Factory for the :class:`~tempest_fastapi_sdk.utils.HTTPClient` zap-api expects.

Re-exported from :mod:`tempest_integrations.messaging.zap.http_client`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.messaging.zap.http_client import (
    ZAP_API_KEY_HEADER as ZAP_API_KEY_HEADER,
)
from tempest_integrations.messaging.zap.http_client import (
    zap_http_client as zap_http_client,
)

__all__: list[str] = [
    "ZAP_API_KEY_HEADER",
    "zap_http_client",
]

"""One request to Instagram, answered as a JSON object or a typed error.

Re-exported from :mod:`tempest_integrations.social.instagram._transport`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.social.instagram._transport import (
    call_instagram as call_instagram,
)
from tempest_integrations.social.instagram._transport import (
    invalid_response_error as invalid_response_error,
)
from tempest_integrations.social.instagram._transport import (
    redact_secrets_in_httpx_logs as redact_secrets_in_httpx_logs,
)
from tempest_integrations.social.instagram._transport import (
    unwrap_first as unwrap_first,
)

__all__: list[str] = [
    "call_instagram",
    "invalid_response_error",
    "redact_secrets_in_httpx_logs",
    "unwrap_first",
]

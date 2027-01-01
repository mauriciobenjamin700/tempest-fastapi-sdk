"""The publishing flow, shared by the real client and its fake.

Re-exported from :mod:`tempest_integrations.social.instagram.publisher`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.social.instagram.publisher import (
    INSTAGRAM_MAX_POLL_INTERVAL as INSTAGRAM_MAX_POLL_INTERVAL,
)
from tempest_integrations.social.instagram.publisher import (
    INSTAGRAM_POLL_INTERVAL as INSTAGRAM_POLL_INTERVAL,
)
from tempest_integrations.social.instagram.publisher import (
    INSTAGRAM_PROCESSING_TIMEOUT as INSTAGRAM_PROCESSING_TIMEOUT,
)
from tempest_integrations.social.instagram.publisher import (
    InstagramPublisher as InstagramPublisher,
)

__all__: list[str] = [
    "INSTAGRAM_MAX_POLL_INTERVAL",
    "INSTAGRAM_POLL_INTERVAL",
    "INSTAGRAM_PROCESSING_TIMEOUT",
    "InstagramPublisher",
]

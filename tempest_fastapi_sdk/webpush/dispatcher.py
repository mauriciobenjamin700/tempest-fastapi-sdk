"""Async Web Push (VAPID) dispatcher.

Re-exported from :mod:`tempest_common.webpush.dispatcher` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.webpush.dispatcher``,
the module whose code reads it.

It logs to the logger of that name too, not to
``tempest_fastapi_sdk.webpush.dispatcher``.
"""

from tempest_common.webpush.dispatcher import (
    DEFAULT_DNS_REFUSAL_WINDOW_SECONDS as DEFAULT_DNS_REFUSAL_WINDOW_SECONDS,
)
from tempest_common.webpush.dispatcher import (
    DEFAULT_PRUNE_AFTER_DNS_REFUSALS as DEFAULT_PRUNE_AFTER_DNS_REFUSALS,
)
from tempest_common.webpush.dispatcher import (
    DEFAULT_WEBPUSH_TIMEOUT as DEFAULT_WEBPUSH_TIMEOUT,
)
from tempest_common.webpush.dispatcher import (
    KNOWN_PUSH_SERVICE_HOSTS as KNOWN_PUSH_SERVICE_HOSTS,
)
from tempest_common.webpush.dispatcher import (
    MAX_TRACKED_DNS_REFUSALS as MAX_TRACKED_DNS_REFUSALS,
)
from tempest_common.webpush.dispatcher import (
    WebPushConfigurationError as WebPushConfigurationError,
)
from tempest_common.webpush.dispatcher import WebPushDispatcher as WebPushDispatcher
from tempest_common.webpush.dispatcher import (
    WebPushEndpointRefusedError as WebPushEndpointRefusedError,
)
from tempest_common.webpush.dispatcher import WebPushError as WebPushError
from tempest_common.webpush.dispatcher import WebPushGoneError as WebPushGoneError
from tempest_common.webpush.dispatcher import (
    _vapid_can_sign_for as _vapid_can_sign_for,
)

__all__: list[str] = [
    "DEFAULT_DNS_REFUSAL_WINDOW_SECONDS",
    "DEFAULT_PRUNE_AFTER_DNS_REFUSALS",
    "DEFAULT_WEBPUSH_TIMEOUT",
    "KNOWN_PUSH_SERVICE_HOSTS",
    "MAX_TRACKED_DNS_REFUSALS",
    "WebPushConfigurationError",
    "WebPushDispatcher",
    "WebPushEndpointRefusedError",
    "WebPushError",
    "WebPushGoneError",
]

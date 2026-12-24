"""Pydantic schemas mirroring the Web Push browser API surface.

Re-exported from :mod:`tempest_common.webpush.schemas` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.webpush.schemas``,
the module whose code reads it.

The subscription's ``endpoint`` and ``auth`` stay out of its ``repr``. The
module logs to the logger of that name too, not to
``tempest_fastapi_sdk.webpush.schemas``.
"""

from tempest_common.webpush.schemas import WebPushActionSchema as WebPushActionSchema
from tempest_common.webpush.schemas import WebPushKeysSchema as WebPushKeysSchema
from tempest_common.webpush.schemas import WebPushPayloadSchema as WebPushPayloadSchema
from tempest_common.webpush.schemas import (
    WebPushSubscriptionSchema as WebPushSubscriptionSchema,
)

__all__: list[str] = [
    "WebPushActionSchema",
    "WebPushKeysSchema",
    "WebPushPayloadSchema",
    "WebPushSubscriptionSchema",
]

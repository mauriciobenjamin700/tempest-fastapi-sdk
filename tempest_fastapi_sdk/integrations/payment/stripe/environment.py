"""Where Stripe lives, and which version of it you are talking to.

Re-exported from :mod:`tempest_integrations.payment.stripe.environment`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.payment.stripe.environment import (
    STRIPE_API_VERSION as STRIPE_API_VERSION,
)
from tempest_integrations.payment.stripe.environment import (
    STRIPE_BASE_URL as STRIPE_BASE_URL,
)
from tempest_integrations.payment.stripe.environment import (
    STRIPE_IDEMPOTENCY_HEADER as STRIPE_IDEMPOTENCY_HEADER,
)
from tempest_integrations.payment.stripe.environment import (
    STRIPE_VERSION_HEADER as STRIPE_VERSION_HEADER,
)
from tempest_integrations.payment.stripe.environment import (
    stripe_http_client as stripe_http_client,
)

__all__: list[str] = [
    "STRIPE_API_VERSION",
    "STRIPE_BASE_URL",
    "STRIPE_IDEMPOTENCY_HEADER",
    "STRIPE_VERSION_HEADER",
    "stripe_http_client",
]

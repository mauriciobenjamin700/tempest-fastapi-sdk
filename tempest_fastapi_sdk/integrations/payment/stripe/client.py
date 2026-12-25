"""A typed async client for the Stripe resources a payments flow uses.

Re-exported from :mod:`tempest_integrations.payment.stripe.client`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.payment.stripe.client import StripeClient as StripeClient
from tempest_integrations.payment.stripe.client import StripeError as StripeError
from tempest_integrations.payment.stripe.client import (
    StripeObjectMismatchError as StripeObjectMismatchError,
)
from tempest_integrations.payment.stripe.client import StripeResource as StripeResource

__all__: list[str] = [
    "StripeClient",
    "StripeError",
    "StripeObjectMismatchError",
    "StripeResource",
]

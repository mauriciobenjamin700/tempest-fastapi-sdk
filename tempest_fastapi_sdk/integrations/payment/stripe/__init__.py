"""Stripe, from the API key to the verified webhook.

.. code-block:: python

    from tempest_fastapi_sdk.integrations.payment.stripe import (
        StripeClient,
        stripe_http_client,
        to_minor_units,
    )

    client = StripeClient(stripe_http_client("sk_test_..."))
    intent = await client.payment_intents.create(
        {
            "amount": to_minor_units("199.90", "brl"),
            "currency": "brl",
            "automatic_payment_methods": {"enabled": True},
            "metadata": {"order_id": "1042"},
        }
    )

Four pieces, and each exists because getting it wrong costs money:

- **A typed client** over :class:`~tempest_fastapi_sdk.utils.HTTPClient`,
  with an ``Idempotency-Key`` on every write. Bodies are form-encoded —
  Stripe accepts no JSON on writes — and nested values become bracket
  notation through :func:`~tempest_fastapi_sdk.utils.form_encode`.
- **Money that respects zero-decimal currencies.** ``¥1050`` is ``1050``,
  not ``105000``; dividing everything by 100 is a silent billing bug no
  BRL-only test will catch.
- **Webhook verification** over the ``t.body`` payload Stripe actually
  signs, with a replay window.
- **265 event types as an enum**, generated from the specification rather
  than typed from memory.

!!! note "This client is hand-written, and that is measured"
    The SDK generates integrations from OpenAPI — the OpenPix client is
    generated. Stripe's specification does not survive the trip: the full
    generation is 3.3 MB of schemas that cost **5.8 s and 492 MB of RSS**
    to import, and slicing by resource does not help because
    ``/v1/prices`` alone reaches 864 of the 1440 component schemas. So the
    response models here are thin and keep unknown fields
    (``extra="allow"``), and the request side is a mapping. The numbers,
    and how to re-run them, are in ``scripts/regen_stripe.py``.

!!! warning "A verified webhook is a filter, not an authorization"
    The signature proves the delivery came from Stripe. It does not prove
    the state you are about to act on is current — deliveries retry, and
    arrive out of order. Before shipping goods on
    ``payment_intent.succeeded``, re-read the intent through the API.

The generated half loads lazily (:pep:`562`), so importing this package
for ``to_minor_units`` does not build the event enum.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations.payment.stripe.client import (
        StripeClient as StripeClient,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.client import (
        StripeError as StripeError,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.client import (
        StripeObjectMismatchError as StripeObjectMismatchError,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.client import (
        StripeResource as StripeResource,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.environment import (
        STRIPE_API_VERSION as STRIPE_API_VERSION,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.environment import (
        STRIPE_BASE_URL as STRIPE_BASE_URL,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.environment import (
        STRIPE_IDEMPOTENCY_HEADER as STRIPE_IDEMPOTENCY_HEADER,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.environment import (
        STRIPE_VERSION_HEADER as STRIPE_VERSION_HEADER,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.environment import (
        stripe_http_client as stripe_http_client,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.events import (
        StripeEvent as StripeEvent,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.money import (
        THREE_DECIMAL_CURRENCIES as THREE_DECIMAL_CURRENCIES,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.money import (
        ZERO_DECIMAL_CURRENCIES as ZERO_DECIMAL_CURRENCIES,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.money import (
        currency_exponent as currency_exponent,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.money import (
        format_amount as format_amount,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.money import (
        from_minor_units as from_minor_units,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.money import (
        to_minor_units as to_minor_units,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.schemas import (
        StripeCheckoutSession as StripeCheckoutSession,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.schemas import (
        StripeCustomer as StripeCustomer,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.schemas import (
        StripeDeleted as StripeDeleted,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.schemas import (
        StripeEventObject as StripeEventObject,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.schemas import (
        StripeInvoice as StripeInvoice,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.schemas import (
        StripeList as StripeList,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.schemas import (
        StripeObject as StripeObject,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.schemas import (
        StripePaymentIntent as StripePaymentIntent,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.schemas import (
        StripePrice as StripePrice,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.schemas import (
        StripeProduct as StripeProduct,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.schemas import (
        StripeRefund as StripeRefund,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.schemas import (
        StripeSubscription as StripeSubscription,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.webhooks import (
        DEFAULT_TOLERANCE_SECONDS as DEFAULT_TOLERANCE_SECONDS,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.webhooks import (
        STRIPE_SIGNATURE_HEADER as STRIPE_SIGNATURE_HEADER,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.webhooks import (
        StripeWebhookEvent as StripeWebhookEvent,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.webhooks import (
        make_stripe_webhook_dependency as make_stripe_webhook_dependency,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.webhooks import (
        parse_event as parse_event,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.webhooks import (
        parse_signature_header as parse_signature_header,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.webhooks import (
        sign_payload as sign_payload,
    )
    from tempest_fastapi_sdk.integrations.payment.stripe.webhooks import (
        verify_signature as verify_signature,
    )

_LAZY_ATTRIBUTES: dict[str, str] = {
    "DEFAULT_TOLERANCE_SECONDS": f"{__name__}.webhooks",
    "STRIPE_API_VERSION": f"{__name__}.environment",
    "STRIPE_BASE_URL": f"{__name__}.environment",
    "STRIPE_IDEMPOTENCY_HEADER": f"{__name__}.environment",
    "STRIPE_SIGNATURE_HEADER": f"{__name__}.webhooks",
    "STRIPE_VERSION_HEADER": f"{__name__}.environment",
    "StripeCheckoutSession": f"{__name__}.schemas",
    "StripeClient": f"{__name__}.client",
    "StripeCustomer": f"{__name__}.schemas",
    "StripeDeleted": f"{__name__}.schemas",
    "StripeError": f"{__name__}.client",
    "StripeEvent": f"{__name__}.events",
    "StripeEventObject": f"{__name__}.schemas",
    "StripeInvoice": f"{__name__}.schemas",
    "StripeList": f"{__name__}.schemas",
    "StripeObject": f"{__name__}.schemas",
    "StripeObjectMismatchError": f"{__name__}.client",
    "StripePaymentIntent": f"{__name__}.schemas",
    "StripePrice": f"{__name__}.schemas",
    "StripeProduct": f"{__name__}.schemas",
    "StripeRefund": f"{__name__}.schemas",
    "StripeResource": f"{__name__}.client",
    "StripeSubscription": f"{__name__}.schemas",
    "StripeWebhookEvent": f"{__name__}.webhooks",
    "THREE_DECIMAL_CURRENCIES": f"{__name__}.money",
    "ZERO_DECIMAL_CURRENCIES": f"{__name__}.money",
    "currency_exponent": f"{__name__}.money",
    "format_amount": f"{__name__}.money",
    "from_minor_units": f"{__name__}.money",
    "make_stripe_webhook_dependency": f"{__name__}.webhooks",
    "parse_event": f"{__name__}.webhooks",
    "parse_signature_header": f"{__name__}.webhooks",
    "sign_payload": f"{__name__}.webhooks",
    "stripe_http_client": f"{__name__}.environment",
    "to_minor_units": f"{__name__}.money",
    "verify_signature": f"{__name__}.webhooks",
}
"""Exported name → submodule that defines it, read by :func:`__getattr__`."""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Load a re-exported name from its submodule on first access.

        Hidden from type checkers on purpose: a visible ``__getattr__``
        would make every unknown attribute type as ``Any`` instead of an
        error.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The re-exported object, or the submodule itself.

        Raises:
            AttributeError: When ``name`` is neither exported nor a
                submodule.
        """
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "DEFAULT_TOLERANCE_SECONDS",
    "STRIPE_API_VERSION",
    "STRIPE_BASE_URL",
    "STRIPE_IDEMPOTENCY_HEADER",
    "STRIPE_SIGNATURE_HEADER",
    "STRIPE_VERSION_HEADER",
    "THREE_DECIMAL_CURRENCIES",
    "ZERO_DECIMAL_CURRENCIES",
    "StripeCheckoutSession",
    "StripeClient",
    "StripeCustomer",
    "StripeDeleted",
    "StripeError",
    "StripeEvent",
    "StripeEventObject",
    "StripeInvoice",
    "StripeList",
    "StripeObject",
    "StripeObjectMismatchError",
    "StripePaymentIntent",
    "StripePrice",
    "StripeProduct",
    "StripeRefund",
    "StripeResource",
    "StripeSubscription",
    "StripeWebhookEvent",
    "currency_exponent",
    "format_amount",
    "from_minor_units",
    "make_stripe_webhook_dependency",
    "parse_event",
    "parse_signature_header",
    "sign_payload",
    "stripe_http_client",
    "to_minor_units",
    "verify_signature",
]

"""Payment providers.

One subpackage per provider. Each one carries the provider's full API plus the
pieces its specification leaves out: webhook verification, the environments,
and whatever the provider documents in prose instead of in the schema. The
clients live in ``tempest-integrations``; what is built on FastAPI or on the
database lives here.

The canonical contract lives in
:mod:`tempest_fastapi_sdk.integrations.payment.base`: a service that wants
to charge over Pix depends on ``PixProvider`` and gets ``PixCharge`` back,
whichever provider is configured. Before releasing an order on a webhook,
:func:`~tempest_fastapi_sdk.integrations.payment.settlement.confirm_pix_payment`
re-reads the charge and checks reference, status and amount. The
translations live in
:mod:`tempest_fastapi_sdk.integrations.payment.adapters`.

Available:

- **`openpix`** — OpenPix / Woovi (Pix). 358 schemas, 105 operations,
  webhook signature verification, and exact-cents helpers. Generated from
  the provider's specification.
- **`stripe`** — Stripe (cards, subscriptions, Checkout). A typed client
  with idempotent writes, webhook verification over the payload Stripe
  really signs, zero-decimal-aware money, and the 265 event types as an
  enum. Hand-written on purpose: generating Stripe's specification costs
  3.3 MB of schemas and 492 MB of RSS at import, measured in the
  ``tempest-integrations`` repository.

.. code-block:: python

    from tempest_fastapi_sdk.utils import HTTPClient
    from tempest_fastapi_sdk.integrations.payment.openpix import (
        OpenPixClient,
        OpenPixEnvironmentEnum,
    )

    http: HTTPClient = HTTPClient(
        base_url=OpenPixEnvironmentEnum.SANDBOX.base_url,
        default_headers={"Authorization": "<your AppID>"},
    )
    client: OpenPixClient = OpenPixClient(http)

Importing a provider costs almost nothing: its generated schemas load on
first use, not on import. The same holds for this module — importing it
leaves ``openpix.schemas`` out of ``sys.modules``, which is what makes it
safe for the contract to live here.
"""

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk.integrations.payment.base import (
    CardCharge as CardCharge,
)
from tempest_fastapi_sdk.integrations.payment.base import (
    CardChargeRequest as CardChargeRequest,
)
from tempest_fastapi_sdk.integrations.payment.base import (
    CardProvider as CardProvider,
)
from tempest_fastapi_sdk.integrations.payment.base import (
    PaymentStatusEnum as PaymentStatusEnum,
)
from tempest_fastapi_sdk.integrations.payment.base import (
    PayoutProvider as PayoutProvider,
)
from tempest_fastapi_sdk.integrations.payment.base import (
    PayoutRequest as PayoutRequest,
)
from tempest_fastapi_sdk.integrations.payment.base import (
    PayoutResult as PayoutResult,
)
from tempest_fastapi_sdk.integrations.payment.base import (
    PayoutStatusEnum as PayoutStatusEnum,
)
from tempest_fastapi_sdk.integrations.payment.base import PixCharge as PixCharge
from tempest_fastapi_sdk.integrations.payment.base import (
    PixChargeRequest as PixChargeRequest,
)
from tempest_fastapi_sdk.integrations.payment.base import (
    PixEventTypeEnum as PixEventTypeEnum,
)
from tempest_fastapi_sdk.integrations.payment.base import PixPayer as PixPayer
from tempest_fastapi_sdk.integrations.payment.base import (
    PixPaymentEvent as PixPaymentEvent,
)
from tempest_fastapi_sdk.integrations.payment.base import (
    PixProvider as PixProvider,
)
from tempest_fastapi_sdk.integrations.payment.base import PixRefund as PixRefund
from tempest_fastapi_sdk.integrations.payment.base import (
    PixRefundProvider as PixRefundProvider,
)
from tempest_fastapi_sdk.integrations.payment.base import (
    PixRefundStatusEnum as PixRefundStatusEnum,
)
from tempest_fastapi_sdk.integrations.payment.routing import (
    PixProviderRouter as PixProviderRouter,
)
from tempest_fastapi_sdk.integrations.payment.settlement import (
    PixConfirmationOutcomeEnum as PixConfirmationOutcomeEnum,
)
from tempest_fastapi_sdk.integrations.payment.settlement import (
    PixPaymentConfirmation as PixPaymentConfirmation,
)
from tempest_fastapi_sdk.integrations.payment.settlement import (
    confirm_pix_payment as confirm_pix_payment,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations.payment import adapters as adapters
    from tempest_fastapi_sdk.integrations.payment import mercado_pago as mercado_pago
    from tempest_fastapi_sdk.integrations.payment import openpix as openpix
    from tempest_fastapi_sdk.integrations.payment import stripe as stripe


_LAZY_SUBPACKAGES: frozenset[str] = frozenset(
    {"adapters", "mercado_pago", "openpix", "stripe"}
)


if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Resolve a payment subpackage on first access.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The requested subpackage.

        Raises:
            AttributeError: For any other name.

        Importing a provider eagerly here would
        pull provider schemas and webhook dependencies into ``sys.modules``.
        """
        if name in _LAZY_SUBPACKAGES:
            from importlib import import_module

            module = import_module(f"{__name__}.{name}")
            globals()[name] = module
            return module
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """List the exported names, loaded or not."""
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "CardCharge",
    "CardChargeRequest",
    "CardProvider",
    "PaymentStatusEnum",
    "PayoutProvider",
    "PayoutRequest",
    "PayoutResult",
    "PayoutStatusEnum",
    "PixCharge",
    "PixChargeRequest",
    "PixConfirmationOutcomeEnum",
    "PixEventTypeEnum",
    "PixPayer",
    "PixPaymentConfirmation",
    "PixPaymentEvent",
    "PixProvider",
    "PixProviderRouter",
    "PixRefund",
    "PixRefundProvider",
    "PixRefundStatusEnum",
    "adapters",
    "confirm_pix_payment",
    "mercado_pago",
    "openpix",
    "stripe",
]

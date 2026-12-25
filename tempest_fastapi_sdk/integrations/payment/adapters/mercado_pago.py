"""Mercado Pago's Orders API behind the canonical payment contract.

Re-exported from :mod:`tempest_integrations.payment.adapters.mercado_pago`
(``tempest-integrations``): every name below is the object defined there,
except :func:`make_mercado_pago_webhook_delivery_dependency`, which builds on
FastAPI and is resolved on first access so importing an adapter does not load
it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_integrations.payment.adapters.mercado_pago import (
    AUTHORIZED_STATUS_DETAIL as AUTHORIZED_STATUS_DETAIL,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    DEFAULT_ACTION_RETRY_DELAYS as DEFAULT_ACTION_RETRY_DELAYS,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    IDEMPOTENCY_KEY_REUSED_CODE as IDEMPOTENCY_KEY_REUSED_CODE,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    ORDER_ID_PATTERN as ORDER_ID_PATTERN,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    ORDER_TOPIC as ORDER_TOPIC,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    ORDERS_PATH as ORDERS_PATH,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    PIX_IDEMPOTENCY_NAMESPACE as PIX_IDEMPOTENCY_NAMESPACE,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    PROVIDER_NAME as PROVIDER_NAME,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    REFUND_IDEMPOTENCY_NAMESPACE as REFUND_IDEMPOTENCY_NAMESPACE,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    REFUND_RETRYABLE_ERRORS as REFUND_RETRYABLE_ERRORS,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    REFUND_STATUS_MAP as REFUND_STATUS_MAP,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    RETRYABLE_ACTION_ERRORS as RETRYABLE_ACTION_ERRORS,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    STATUS_EVENT_MAP as STATUS_EVENT_MAP,
)
from tempest_integrations.payment.adapters.mercado_pago import STATUS_MAP as STATUS_MAP
from tempest_integrations.payment.adapters.mercado_pago import (
    MercadoPagoCardProvider as MercadoPagoCardProvider,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    MercadoPagoOrderDelivery as MercadoPagoOrderDelivery,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    MercadoPagoPixProvider as MercadoPagoPixProvider,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    _as_optional_str as _as_optional_str,
)
from tempest_integrations.payment.adapters.mercado_pago import _cents as _cents
from tempest_integrations.payment.adapters.mercado_pago import (
    _counted_refund_cents as _counted_refund_cents,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    _error_codes as _error_codes,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    _first_payment as _first_payment,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    _OrdersClient as _OrdersClient,
)
from tempest_integrations.payment.adapters.mercado_pago import _payer as _payer
from tempest_integrations.payment.adapters.mercado_pago import (
    _payment_method as _payment_method,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    _refund_entries as _refund_entries,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    _refund_idempotency_key as _refund_idempotency_key,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    _refund_status as _refund_status,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    _to_card_charge as _to_card_charge,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    _to_pix_charge as _to_pix_charge,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    reference_idempotency_key as reference_idempotency_key,
)

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_delivery import (  # noqa: E501
        make_mercado_pago_webhook_delivery_dependency as make_mercado_pago_webhook_delivery_dependency,  # noqa: E501
    )

_LAZY_ATTRIBUTES: dict[str, str] = {
    "make_mercado_pago_webhook_delivery_dependency": (
        "tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_delivery"
    ),
}
"""The FastAPI edge of this module → where it lives.

Loaded on first access, so charging through an adapter does not import
FastAPI (#1233).
"""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Load the webhook delivery dependency on first access.

        Hidden from type checkers on purpose: a visible ``__getattr__``
        would make every unknown attribute type as ``Any`` instead of an
        error.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The dependency factory.

        Raises:
            AttributeError: For any other name.
        """
        if name not in _LAZY_ATTRIBUTES:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


__all__: list[str] = [
    "AUTHORIZED_STATUS_DETAIL",
    "DEFAULT_ACTION_RETRY_DELAYS",
    "IDEMPOTENCY_KEY_REUSED_CODE",
    "ORDERS_PATH",
    "ORDER_ID_PATTERN",
    "ORDER_TOPIC",
    "PIX_IDEMPOTENCY_NAMESPACE",
    "PROVIDER_NAME",
    "REFUND_IDEMPOTENCY_NAMESPACE",
    "REFUND_RETRYABLE_ERRORS",
    "REFUND_STATUS_MAP",
    "RETRYABLE_ACTION_ERRORS",
    "STATUS_EVENT_MAP",
    "STATUS_MAP",
    "MercadoPagoCardProvider",
    "MercadoPagoOrderDelivery",
    "MercadoPagoPixProvider",
    "make_mercado_pago_webhook_delivery_dependency",
    "reference_idempotency_key",
]

"""Mercado Pago mapped into the canonical Pix and card contracts.

Both adapters talk to the **Orders API** (``/v1/orders``). The Payments API
(``/v1/payments``) is labelled *"Esta API será descontinuada em breve"* on the
provider's dashboard and is not modelled by this package any more; every
behaviour below was observed against the sandbox on 2026-10-09
(``vendor/mercadopago-evidence.md`` section 9) unless its docstring says
otherwise.

What the contracts hide, and is decided here:

- **Money as decimal strings.** Orders states ``total_amount`` as
  ``"19.90"``; the contract states cents. :func:`from_cents` /
  :func:`to_cents` convert at the boundary, exactly.
- **One order, one payment.** An order carries ``transactions.payments``;
  these adapters create orders with a single payment and read the first.
  The order id (``ORD…``) is the charge id; the payment id (``PAY…``) is
  what a partial refund addresses, and is kept in ``raw``.
- **A declined card is HTTP 402.** The body carries the reason in
  ``errors`` and the whole order in ``data``. :class:`MercadoPagoCardProvider`
  reads it as a :attr:`PaymentStatusEnum.FAILED` charge instead of raising.
- **A notification carries no state.** It names the order by ``data.id``,
  the one value the signature covers.
  :func:`make_mercado_pago_webhook_delivery_dependency` verifies it and
  re-reads the order before anything is decided.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from typing import Any, Final, overload

import httpx
from fastapi import Depends

from tempest_fastapi_sdk.exceptions.payment import (
    PixRefundExceedsBalanceException,
    PixRefundReferenceConflictException,
)
from tempest_fastapi_sdk.integrations.payment.base import (
    CardCharge,
    CardChargeRequest,
    PaymentStatusEnum,
    PixCharge,
    PixChargeRequest,
    PixEventTypeEnum,
    PixPayer,
    PixPaymentEvent,
    PixRefund,
    PixRefundStatusEnum,
)
from tempest_fastapi_sdk.integrations.payment.mercado_pago.money import (
    from_cents,
    to_cents,
)
from tempest_fastapi_sdk.integrations.payment.mercado_pago.webhooks import (
    DEFAULT_SIGNATURE_VERSIONS,
    DEFAULT_TOLERANCE_SECONDS,
    MercadoPagoWebhookEvent,
    make_mercado_pago_webhook_dependency,
)
from tempest_fastapi_sdk.utils.http_client import HTTPClient

PROVIDER_NAME: Final[str] = "mercado_pago"
"""Value written into ``provider`` by both adapters."""

ORDERS_PATH: Final[str] = "/v1/orders"
"""Collection path of the Orders API."""

ORDER_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"\A[A-Za-z0-9]+\Z")
"""Shape of an order id (``ORDTST01M4HR…`` in the sandbox).

A notification's ``data.id`` is interpolated into a path only when it
matches, so a value that is not an id never reaches ``/v1/orders/<…>``.
Anchored with ``\\A`` and ``\\Z``, because ``$`` also matches before a
trailing newline.
"""

STATUS_MAP: Final[dict[str, PaymentStatusEnum]] = {
    "created": PaymentStatusEnum.PENDING,
    "action_required": PaymentStatusEnum.PENDING,
    "processing": PaymentStatusEnum.IN_ANALYSIS,
    "processed": PaymentStatusEnum.PAID,
    "canceled": PaymentStatusEnum.CANCELLED,
    "failed": PaymentStatusEnum.FAILED,
    "refunded": PaymentStatusEnum.REFUNDED,
}
"""An order's ``status``, mapped to the canonical state.

The first five are the values the document declares (``OrderStatus``); a
test walks the generated enum and fails on a member missing here.
``failed`` (a declined card) and ``refunded`` were observed in the sandbox
outside that list. Anything else becomes :attr:`PaymentStatusEnum.UNKNOWN`, with
the provider's string kept.

Two states are refined by ``status_detail``: ``action_required`` (see
:data:`AUTHORIZED_STATUS_DETAIL`) and ``canceled`` (see
:data:`EXPIRED_STATUS_DETAIL`).
"""

AUTHORIZED_STATUS_DETAIL: Final[str] = "waiting_capture"
"""``status_detail`` that makes an ``action_required`` order an authorization.

Observed on a card order created with ``capture_mode: manual``. Without it,
``action_required`` waits on the payer (``waiting_transfer`` on a Pix).
"""

EXPIRED_STATUS_DETAIL: Final[str] = "expired"
"""``status_detail`` that makes a ``canceled`` order an expiry.

Observed on 2026-10-10 on a Pix order created with ``expiration_time:
PT60S`` and read after the deadline: the order answered ``canceled`` /
``expired``, its payment ``expired`` / ``expired``. Read as
:attr:`PaymentStatusEnum.EXPIRED`, not :attr:`PaymentStatusEnum.CANCELLED` — nobody
cancelled it, and the two are separate events in the contract.
"""

STATUS_EVENT_MAP: Final[dict[PaymentStatusEnum, PixEventTypeEnum]] = {
    PaymentStatusEnum.PENDING: PixEventTypeEnum.CHARGE_CREATED,
    PaymentStatusEnum.PAID: PixEventTypeEnum.CHARGE_PAID,
    PaymentStatusEnum.EXPIRED: PixEventTypeEnum.CHARGE_EXPIRED,
    PaymentStatusEnum.CANCELLED: PixEventTypeEnum.CHARGE_CANCELLED,
    PaymentStatusEnum.REFUNDED: PixEventTypeEnum.CHARGE_REFUNDED,
}
"""Canonical Pix event read off the re-read order's state.

The event type comes from the API's answer, never from the notification
body, which is unsigned. States without a canonical event —
:attr:`PaymentStatusEnum.FAILED`, :attr:`PaymentStatusEnum.CHARGED_BACK`,
:attr:`PaymentStatusEnum.UNKNOWN` — become :attr:`PixEventTypeEnum.UNKNOWN`; the
state itself is on ``event.charge.status``.
"""

RETRYABLE_ACTION_ERRORS: Final[dict[int, frozenset[str]]] = {
    HTTPStatus.CONFLICT: frozenset(
        {"processor_communication_error", "post_processing_operation_pending"}
    ),
}
"""Answers to an order action that mean "not yet", by HTTP status and code.

Measured on 2026-10-09, right after the order was created:

* cancelling a ``capture_mode: manual`` order answered ``409``
  ``processor_communication_error`` (*"Try again shortly."*) in 3 of 10
  attempts; all 3 cancelled on a retry two seconds later;
* refunding an approved ``automatic_async`` order answered ``409``
  ``post_processing_operation_pending`` in 1 of 10; it refunded on retry.

The ``HTTPClient`` does not retry a ``409`` — it usually means a real
conflict — so the adapter retries these codes, and only these, with
:data:`DEFAULT_ACTION_RETRY_DELAYS`.
"""

REFUND_RETRYABLE_ERRORS: Final[dict[int, frozenset[str]]] = {
    HTTPStatus.UNPROCESSABLE_ENTITY: frozenset({"unprocessable_entity"}),
}
"""Answers worth retrying on a refund only.

Measured on 2026-10-09: refunding an approved card order at once answered
``422 unprocessable_entity`` in 7 of 10 attempts — the order already reads
``processed`` while the asynchronous capture is still finishing — and every
one refunded within about five seconds on retry with the same key. The code
is generic, so a refund that is genuinely invalid also carries it; it then
surfaces after the last delay instead of at once, which is the price of not
failing every immediate refund.
"""

DEFAULT_ACTION_RETRY_DELAYS: Final[tuple[float, ...]] = (1.0, 2.0, 4.0)
"""Seconds to wait before each retry of a :data:`RETRYABLE_ACTION_ERROR`.

Three retries over seven seconds; the measured recoveries all happened by
about five seconds.
"""

REFUND_STATUS_MAP: Final[dict[str, PixRefundStatusEnum]] = {
    "processed": PixRefundStatusEnum.COMPLETED,
}
"""A ``transactions.refunds[].status``, mapped to the canonical refund state.

Only ``processed`` was observed (every refund in the sandbox fixtures, card
and Pix). Anything else becomes :attr:`PixRefundStatusEnum.UNKNOWN` and is
**counted** by :meth:`MercadoPagoPixProvider.get_refunded_cents`: no failed
refund has been observed, so no string is trusted to mean one.
"""

REFUND_IDEMPOTENCY_NAMESPACE: Final[uuid.UUID] = uuid.UUID(
    "6f1b0d2e-4a57-5c3e-9b1d-7d2f0e8a4c61"
)
"""Namespace of the UUID5 a refund's ``X-Idempotency-Key`` is derived from.

Fixed forever: changing it changes every key, and a refund retried across
the change would go out under a new one.
"""

IDEMPOTENCY_KEY_REUSED_CODE: Final[str] = "idempotency_key_already_used"
"""Error code Mercado Pago answers for a key reused with another body.

Measured on the create (2026-10-10, ``vendor/mercadopago-evidence.md``
section 9.6): same key, other body, ``409`` with this code. A refund reusing
its reference for another amount is expected to answer the same way; that
was not measured on the refund route.
"""


ORDER_TOPIC: Final[str] = "order"
"""Notification topic an Orders delivery carries.

The vendored document lists ``order.created`` / ``order.updated`` as
notification actions, and a live delivery a production service received on
2026-11-13 carried ``type=order`` (issue #498).
:meth:`MercadoPagoPixProvider.read_delivery` accepts either the topic or an
``order.``-prefixed action, and still only acts on the signed id.
"""

PIX_IDEMPOTENCY_NAMESPACE: Final[uuid.UUID] = uuid.UUID(
    "df785527-7cac-5f33-aae2-6dd6500fcd9b"
)
"""Namespace :func:`reference_idempotency_key` derives Pix keys under.

``uuid.uuid5(uuid.NAMESPACE_URL,
"https://pypi.org/project/tempest-fastapi-sdk/#mercado-pago-pix-idempotency")``,
written out so the value cannot move: changing it changes the key of every
reference, and a create retried across an upgrade would open a second order.
A test pins it.
"""


def reference_idempotency_key(reference: str) -> str:
    """Derive the ``X-Idempotency-Key`` of a Pix create from its reference.

    The default of :class:`MercadoPagoPixProvider`. The same ``reference``
    always yields the same key, which is what makes
    :attr:`PixChargeRequest.reference` the create's idempotency key: a create
    repeated after a timeout, a double click or a reprocess answers the order
    the first one opened. Measured on 2026-10-10
    (``vendor/mercadopago-evidence.md`` section 9.6): the same key with the
    same body returned the same order.

    A UUID5 rather than the reference itself because the vendored
    specification declares the header ``format: uuid``, and a reference is
    any non-empty string.

    Args:
        reference (str): :attr:`PixChargeRequest.reference`.

    Returns:
        str: A UUID5 under :data:`PIX_IDEMPOTENCY_NAMESPACE`, in canonical
        hyphenated form.
    """
    return str(uuid.uuid5(PIX_IDEMPOTENCY_NAMESPACE, reference))


def _as_optional_str(value: object) -> str | None:
    """Narrow a decoded JSON value to a non-empty string.

    Args:
        value (object): The value as decoded.

    Returns:
        str | None: The value when it is a non-empty string, else ``None``.
    """
    return value if isinstance(value, str) and value else None


def _parse_datetime(value: object) -> datetime | None:
    """Read an ISO 8601 timestamp leniently.

    Args:
        value (object): The field as decoded.

    Returns:
        datetime | None: The timestamp, or ``None`` when absent or malformed
        — a date is cosmetic, and refusing an order over it after the order
        exists would invite a retry that creates another.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _cents(source: Mapping[str, Any], key: str) -> int:
    """Read a decimal-string amount into cents, or refuse it.

    Args:
        source (Mapping[str, Any]): The object carrying the amount.
        key (str): Its key — ``total_amount``, ``amount``.

    Returns:
        int: The amount in cents.

    Raises:
        ValueError: If the amount is absent or not a whole number of cents.
            An unreadable amount is never read as zero: the settlement check
            compares amounts, and a plausible wrong one is how an order is
            released for the wrong price.
    """
    value = source.get(key)
    if value is None or isinstance(value, bool):
        raise ValueError(
            f"Mercado Pago returned no readable {key}: "
            f"{value!r} (id={source.get('id')!r})"
        )
    try:
        return to_cents(value)
    except (ValueError, TypeError, ArithmeticError) as error:
        raise ValueError(
            f"Mercado Pago returned a {key} that cannot be read as cents: "
            f"{value!r} (id={source.get('id')!r}) — {error}"
        ) from error


def _optional_cents(source: Mapping[str, Any], key: str) -> int | None:
    """Read an informational amount into cents, leniently.

    Args:
        source (Mapping[str, Any]): The object carrying the amount.
        key (str): Its key — ``paid_amount``, ``installment_amount``.

    Returns:
        int | None: The amount in cents, or ``None`` when absent or
        unreadable. Unlike :func:`_cents`, this never refuses: these amounts
        are reported, not compared, and refusing an order over one after the
        order exists would invite a retry that creates another.
    """
    try:
        return _cents(source, key)
    except ValueError:
        return None


def _first_payment(order: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return the order's first payment, or an empty mapping.

    Args:
        order (Mapping[str, Any]): The order.

    Returns:
        Mapping[str, Any]: ``transactions.payments[0]``.
    """
    transactions = order.get("transactions")
    if not isinstance(transactions, Mapping):
        return {}
    payments = transactions.get("payments")
    if isinstance(payments, list) and payments and isinstance(payments[0], Mapping):
        return payments[0]
    return {}


def _payment_method(order: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return the first payment's ``payment_method``, or an empty mapping.

    Args:
        order (Mapping[str, Any]): The order.

    Returns:
        Mapping[str, Any]: The payment method object.
    """
    method = _first_payment(order).get("payment_method")
    return method if isinstance(method, Mapping) else {}


def _status(order: Mapping[str, Any]) -> PaymentStatusEnum:
    """Read an order's state into the canonical one.

    Args:
        order (Mapping[str, Any]): The order.

    Returns:
        PaymentStatusEnum: The mapped state; :attr:`PaymentStatusEnum.AUTHORIZED`
        for an ``action_required`` order waiting on capture,
        :attr:`PaymentStatusEnum.EXPIRED` for a ``canceled`` one that expired.
    """
    raw = order.get("status")
    if not isinstance(raw, str):
        return PaymentStatusEnum.UNKNOWN
    if raw == "canceled" and order.get("status_detail") == EXPIRED_STATUS_DETAIL:
        return PaymentStatusEnum.EXPIRED
    if raw == "action_required" and (
        order.get("status_detail") == AUTHORIZED_STATUS_DETAIL
    ):
        return PaymentStatusEnum.AUTHORIZED
    return STATUS_MAP.get(raw, PaymentStatusEnum.UNKNOWN)


def _refunded_cents(order: Mapping[str, Any]) -> int:
    """Sum the processed refunds an order reports.

    Args:
        order (Mapping[str, Any]): The order.

    Returns:
        int: Cents refunded, ``0`` when the order lists none. Observed: an
        order refunded in two steps lists both under
        ``transactions.refunds``, each ``status: processed``.
    """
    transactions = order.get("transactions")
    refunds = transactions.get("refunds") if isinstance(transactions, Mapping) else None
    if not isinstance(refunds, list):
        return 0
    return sum(
        _cents(refund, "amount")
        for refund in refunds
        if isinstance(refund, Mapping) and refund.get("status") == "processed"
    )


def _refund_entries(order: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Return ``transactions.refunds``, or an empty list.

    Args:
        order (Mapping[str, Any]): An order, or a refund action's answer.

    Returns:
        list[Mapping[str, Any]]: The refund entries, in the order listed.
    """
    transactions = order.get("transactions")
    refunds = transactions.get("refunds") if isinstance(transactions, Mapping) else None
    if not isinstance(refunds, list):
        return []
    return [refund for refund in refunds if isinstance(refund, Mapping)]


def _refund_status(entry: Mapping[str, Any]) -> PixRefundStatusEnum:
    """Read a refund entry's state into the canonical one.

    Args:
        entry (Mapping[str, Any]): One ``transactions.refunds`` entry.

    Returns:
        PixRefundStatusEnum: The mapped state, or ``UNKNOWN``.
    """
    raw = entry.get("status")
    if not isinstance(raw, str):
        return PixRefundStatusEnum.UNKNOWN
    return REFUND_STATUS_MAP.get(raw, PixRefundStatusEnum.UNKNOWN)


def _counted_refund_cents(order: Mapping[str, Any]) -> int:
    """Sum every refund the order lists that is not failed.

    Different from :func:`_refunded_cents`, which feeds
    :attr:`CardCharge.refunded_cents` and counts ``processed`` only: this
    one guards against refunding twice, so a refund in a state the SDK does
    not classify counts as money already given back.

    Args:
        order (Mapping[str, Any]): The order.

    Returns:
        int: Cents refunded or in flight.
    """
    return sum(
        _cents(entry, "amount")
        for entry in _refund_entries(order)
        if _refund_status(entry) is not PixRefundStatusEnum.FAILED
    )


def _refund_idempotency_key(charge_id: str, refund_reference: str) -> str:
    """Derive a refund's ``X-Idempotency-Key`` from its reference.

    A UUID5 of the order id and the reference: the same pair always yields
    the same key, so a retry replays the refund instead of applying it
    again, and the key never collides with a create key the service built
    from its own references.

    Args:
        charge_id (str): The order id.
        refund_reference (str): The service's refund reference.

    Returns:
        str: The key.
    """
    return str(
        uuid.uuid5(REFUND_IDEMPOTENCY_NAMESPACE, f"{charge_id}\n{refund_reference}")
    )


def _error_codes(response: httpx.Response) -> set[str]:
    """Collect the ``errors[].code`` values of an error answer.

    Args:
        response (httpx.Response): The provider's answer.

    Returns:
        set[str]: The codes; empty when the body carries none.
    """
    try:
        decoded = response.json()
    except ValueError:
        return set()
    errors = decoded.get("errors") if isinstance(decoded, Mapping) else None
    if not isinstance(errors, list):
        return set()
    return {
        str(error["code"])
        for error in errors
        if isinstance(error, Mapping) and isinstance(error.get("code"), str)
    }


def _payer(payer: PixPayer | None) -> dict[str, Any]:
    """Build the order's ``payer`` block from what the service knows.

    Args:
        payer (PixPayer | None): The canonical payer.

    Returns:
        dict[str, Any]: The block. Measured: an order without a payer
        answers ``400`` (``'$.payer' - minimum 1 properties allowed``), so an
        empty block is sent as-is and the provider says what is missing.

    Only fields the request carries are sent. The full name goes in
    ``first_name`` rather than being split, and ``identification.type`` is
    decided by digit count — 11 is a CPF, 14 a CNPJ.
    """
    block: dict[str, Any] = {}
    if payer is None:
        return block
    if payer.email:
        block["email"] = payer.email
    if payer.name:
        block["first_name"] = payer.name
    if payer.tax_id:
        digits = "".join(ch for ch in payer.tax_id if ch.isdigit())
        identification: dict[str, str] = {"number": digits}
        if len(digits) == 11:
            identification["type"] = "CPF"
        elif len(digits) == 14:
            identification["type"] = "CNPJ"
        block["identification"] = identification
    return block


def _order_id(order: Mapping[str, Any]) -> str:
    """Read an order's id, or refuse the body.

    Args:
        order (Mapping[str, Any]): The order.

    Returns:
        str: The id.

    Raises:
        ValueError: If the body carries no id.
    """
    order_id = _as_optional_str(order.get("id"))
    if order_id is None:
        raise ValueError("Mercado Pago returned an order without an id.")
    return order_id


def _to_pix_charge(order: Mapping[str, Any]) -> PixCharge:
    """Map an order onto the canonical Pix charge.

    Args:
        order (Mapping[str, Any]): The order, as decoded.

    Returns:
        PixCharge: The charge. ``raw`` is the order verbatim.

    Raises:
        ValueError: If the order has no id or no readable ``total_amount`` —
            the only fields refused, so a malformed field the adapter does
            not use cannot fail a create after the order exists.
    """
    method = _payment_method(order)
    raw_status = order.get("status")
    return PixCharge(
        provider=PROVIDER_NAME,
        provider_charge_id=_order_id(order),
        reference=_as_optional_str(order.get("external_reference")) or "",
        amount_cents=_cents(order, "total_amount"),
        currency=_as_optional_str(order.get("currency")) or "BRL",
        status=_status(order),
        provider_status=raw_status if isinstance(raw_status, str) else "",
        br_code=_as_optional_str(method.get("qr_code")),
        qr_code_base64=_as_optional_str(method.get("qr_code_base64")),
        end_to_end_id=_as_optional_str(method.get("e2e_id")),
        expires_at=_parse_datetime(_first_payment(order).get("date_of_expiration")),
        raw=dict(order),
    )


def _to_card_charge(order: Mapping[str, Any]) -> CardCharge:
    """Map an order onto the canonical card charge.

    Args:
        order (Mapping[str, Any]): The order, as decoded.

    Returns:
        CardCharge: The charge. ``raw`` is the order verbatim.
        ``payer_total_cents`` is the payment's ``paid_amount``, not the
        order's ``total_paid_amount``: observed on a 3x Amex order of
        R$ 1.000,00 (2026-10-30), the payment read ``1112.31`` — three
        installments of ``370.77`` — and the order ``1112.30``, the
        installment quote rounded.

    Raises:
        ValueError: If the order has no id or no readable ``total_amount``.
    """
    method = _payment_method(order)
    raw_status = order.get("status")
    installments = method.get("installments")
    return CardCharge(
        provider=PROVIDER_NAME,
        provider_charge_id=_order_id(order),
        reference=_as_optional_str(order.get("external_reference")) or "",
        amount_cents=_cents(order, "total_amount"),
        refunded_cents=_refunded_cents(order),
        currency=_as_optional_str(order.get("currency")) or "BRL",
        status=_status(order),
        provider_status=raw_status if isinstance(raw_status, str) else "",
        status_detail=(
            _as_optional_str(_first_payment(order).get("status_detail"))
            or _as_optional_str(order.get("status_detail"))
        ),
        payment_method_id=_as_optional_str(method.get("id")),
        installments=(
            installments
            if isinstance(installments, int) and not isinstance(installments, bool)
            else None
        ),
        installment_amount_cents=_optional_cents(method, "installment_amount"),
        payer_total_cents=_optional_cents(_first_payment(order), "paid_amount"),
        raw=dict(order),
    )


def _is_retryable(
    response: httpx.Response, retryable: Mapping[int, frozenset[str]]
) -> bool:
    """Tell whether an action answer means "not yet".

    Args:
        response (httpx.Response): The provider's answer.
        retryable (Mapping[int, frozenset[str]]): Error codes worth a retry,
            by HTTP status.

    Returns:
        bool: ``True`` when the status is listed and one of the answer's
        ``errors`` carries a listed code.
    """
    codes = retryable.get(response.status_code)
    if not codes:
        return False
    try:
        decoded = response.json()
    except ValueError:
        return False
    errors = decoded.get("errors") if isinstance(decoded, Mapping) else None
    return isinstance(errors, list) and any(
        isinstance(error, Mapping) and error.get("code") in codes for error in errors
    )


def _order_body(decoded: object) -> Mapping[str, Any]:
    """Narrow a decoded response to the order object.

    Args:
        decoded (object): ``response.json()``.

    Returns:
        Mapping[str, Any]: The order.

    Raises:
        ValueError: If the body is not a JSON object.
    """
    if not isinstance(decoded, Mapping):
        raise ValueError(
            f"Mercado Pago answered an order route with {type(decoded).__name__}, "
            "not a JSON object."
        )
    return decoded


@dataclass(frozen=True, slots=True)
class MercadoPagoOrderDelivery:
    """A verified notification, plus the order re-read because of it.

    Built by :func:`make_mercado_pago_webhook_delivery_dependency`.

    Attributes:
        notification (MercadoPagoWebhookEvent): The verified notification.
        order (dict[str, Any] | None): The order the notification points at,
            as the API answered on the re-read. ``None`` when the delivery is
            not about an order, its ``data.id`` is not an order id, or the
            API answered ``404`` — the dashboard's "simulate notification"
            signs a made-up id, and raising there would make the provider
            retry forever.
    """

    notification: MercadoPagoWebhookEvent
    order: dict[str, Any] | None = None


class _OrdersClient:
    """The transport both adapters share: create, read and act on an order.

    Not a wrapper for its own sake: both adapters need the same idempotency
    rule, the same 402 handling and the same delivery re-read, and keeping
    them in one place keeps the two from drifting.

    Attributes:
        provider_name (str): Always ``"mercado_pago"``.
    """

    provider_name: str = PROVIDER_NAME

    def __init__(
        self,
        http: HTTPClient,
        *,
        idempotency_key: Callable[[str], str] | None = None,
        action_retry_delays: Sequence[float] = DEFAULT_ACTION_RETRY_DELAYS,
    ) -> None:
        """Wrap a transport that already carries the access token.

        Args:
            http (HTTPClient): Built with ``base_url=DEFAULT_BASE_URL`` and
                ``Authorization: Bearer <access token>``.
            idempotency_key (Callable[[str], str] | None): Builds the
                ``X-Idempotency-Key`` for a create from the charge's
                ``reference``. ``None`` takes the adapter's default: on
                :class:`MercadoPagoPixProvider`,
                :func:`reference_idempotency_key`, so two creates for the
                same reference are one order; on
                :class:`MercadoPagoCardProvider`, a fresh UUID4 per call.
                Either way the ``HTTPClient`` reuses the key across its own
                retries (headers are merged once, before the retry loop).
                Measured on 2026-10-10: the same key with the same body
                returned the same order; with another body,
                ``409 idempotency_key_already_used``.
            action_retry_delays (Sequence[float]): Waits, in seconds, before
                retrying a capture, cancel or refund the provider answered
                with one of :data:`RETRYABLE_ACTION_ERRORS` (or, on a refund,
                :data:`REFUND_RETRYABLE_ERRORS`). Empty disables the retry.
        """
        self._http: HTTPClient = http
        self._action_retry_delays: tuple[float, ...] = tuple(action_retry_delays)
        self._idempotency_key: Callable[[str], str] = (
            idempotency_key or self._default_idempotency_key
        )

    def _default_idempotency_key(self, reference: str) -> str:
        """Build the key a create uses when the caller passed no builder.

        A fresh UUID4 per call: the card adapter's default. A declined card
        is retried with a new token under the same reference, and the same
        key with another body answers ``409 idempotency_key_already_used``
        rather than a charge. :class:`MercadoPagoPixProvider` overrides it.

        Args:
            reference (str): The charge's reference, unused here.

        Returns:
            str: A random UUID4.
        """
        return str(uuid.uuid4())

    async def _create(self, body: dict[str, Any], reference: str) -> Mapping[str, Any]:
        """Create an order.

        Args:
            body (dict[str, Any]): The order request.
            reference (str): Fed to the idempotency key builder.

        Returns:
            Mapping[str, Any]: The order — for a ``402`` decline, the order
            under ``data``.

        Raises:
            httpx.HTTPStatusError: For any other non-2xx answer.
            ValueError: If the body is not an order.
        """
        response = await self._http.request(
            "POST",
            ORDERS_PATH,
            headers={"X-Idempotency-Key": self._idempotency_key(reference)},
            json=body,
        )
        if response.status_code == HTTPStatus.PAYMENT_REQUIRED:
            decoded = response.json()
            data = decoded.get("data") if isinstance(decoded, Mapping) else None
            if isinstance(data, Mapping):
                return data
        response.raise_for_status()
        return _order_body(response.json())

    async def _get(self, order_id: str) -> Mapping[str, Any]:
        """Read an order.

        Args:
            order_id (str): The order id.

        Returns:
            Mapping[str, Any]: The order.

        Raises:
            httpx.HTTPStatusError: For any non-2xx answer.
        """
        response = await self._http.request("GET", f"{ORDERS_PATH}/{order_id}")
        response.raise_for_status()
        return _order_body(response.json())

    async def _action(
        self,
        order_id: str,
        action: str,
        body: dict[str, Any] | None = None,
        *,
        retryable: Mapping[int, frozenset[str]] = RETRYABLE_ACTION_ERRORS,
        idempotency_key: str | None = None,
    ) -> Mapping[str, Any]:
        """Post an action (``cancel``, ``capture``, ``refund``) to an order.

        Args:
            order_id (str): The order id.
            action (str): The action path segment.
            body (dict[str, Any] | None): The request body, if any.
            retryable (Mapping[int, frozenset[str]]): Status and error codes
                that mean "not yet" for this action.
            idempotency_key (str | None): The ``X-Idempotency-Key``. ``None``
                draws a fresh UUID4, which only protects this call's own
                retries.

        Returns:
            Mapping[str, Any]: What the provider answered.

        Raises:
            httpx.HTTPStatusError: For any non-2xx answer, including a
                retryable one still answered after the last delay.

        A retryable answer is retried after each delay in
        ``action_retry_delays``, with the **same** idempotency key, so a
        retry cannot apply the action twice. Any other error raises at once.
        """
        headers = {"X-Idempotency-Key": idempotency_key or str(uuid.uuid4())}
        delays = iter(self._action_retry_delays)
        while True:
            response = await self._http.request(
                "POST",
                f"{ORDERS_PATH}/{order_id}/{action}",
                headers=headers,
                json=body,
            )
            delay = next(delays, None)
            if delay is None or not _is_retryable(response, retryable):
                break
            await asyncio.sleep(delay)
        response.raise_for_status()
        return _order_body(response.json())

    async def _refund(
        self, order_id: str, amount_cents: int | None
    ) -> Mapping[str, Any]:
        """Refund an order in full or in part, then read it back.

        A partial refund addresses the order's payment (``PAY…``) with an
        amount; a full one posts no body. The refund answer carries only the
        order's id, status and refunds — measured on card and Pix orders, no
        amount — so the order is read again. The refund has already happened
        when that read runs.

        Args:
            order_id (str): The order id.
            amount_cents (int | None): How much to refund; ``None`` refunds
                what is left.

        Returns:
            Mapping[str, Any]: The order after the refund.

        Raises:
            httpx.HTTPStatusError: For any non-2xx answer — ``409
                cannot_refund_order`` for an order that is not ``processed``,
                such as an unpaid Pix.
            ValueError: If a partial refund is asked of an order with no
                payment to address.
        """
        body: dict[str, Any] | None = None
        if amount_cents is not None:
            payment_id = _as_optional_str(
                _first_payment(await self._get(order_id)).get("id")
            )
            if payment_id is None:
                raise ValueError(f"Order {order_id!r} has no payment to refund.")
            body = {
                "transactions": [
                    {"id": payment_id, "amount": str(from_cents(amount_cents))}
                ]
            }
        await self._action(
            order_id,
            "refund",
            body,
            retryable={**RETRYABLE_ACTION_ERRORS, **REFUND_RETRYABLE_ERRORS},
        )
        return await self._get(order_id)

    async def read_delivery(
        self, notification: MercadoPagoWebhookEvent
    ) -> MercadoPagoOrderDelivery:
        """Re-read the order a verified notification points at.

        Args:
            notification (MercadoPagoWebhookEvent): The verified notification.
                Its ``data_id`` is the one value the signature covers, so it
                is the id used for the read.

        Returns:
            MercadoPagoOrderDelivery: The notification, with the order when
            the delivery is about one and the API knows it.

        Raises:
            httpx.HTTPStatusError: If the read fails with anything but
                ``404``, so the route answers non-2xx and the provider
                retries a question it did not answer.
        """
        action = notification.payload.get("action")
        about_order = notification.topic == ORDER_TOPIC or (
            isinstance(action, str) and action.startswith(f"{ORDER_TOPIC}.")
        )
        data_id = notification.data_id
        if not about_order or not ORDER_ID_PATTERN.fullmatch(data_id):
            return MercadoPagoOrderDelivery(notification=notification)
        try:
            order = await self._get(data_id)
        except httpx.HTTPStatusError as error:
            if error.response.status_code == HTTPStatus.NOT_FOUND:
                return MercadoPagoOrderDelivery(notification=notification)
            raise
        return MercadoPagoOrderDelivery(notification=notification, order=dict(order))


class MercadoPagoPixProvider(_OrdersClient):
    """Mercado Pago Pix as a :class:`~...payment.base.PixProvider`, over Orders.

    A create is idempotent on :attr:`PixChargeRequest.reference` by default,
    as the contract promises and as :class:`OpenPixPixProvider` behaves: the
    ``X-Idempotency-Key`` is :func:`reference_idempotency_key` of the
    reference, so repeating a create answers the order that already exists.
    Through v0.357.0 the default was a fresh UUID4 per call, and a repeated
    create opened a second order with the same ``external_reference``.

    Attributes:
        provider_name (str): Always ``"mercado_pago"``.
    """

    def _default_idempotency_key(self, reference: str) -> str:
        """Derive the create's key from the reference.

        Args:
            reference (str): :attr:`PixChargeRequest.reference`.

        Returns:
            str: :func:`reference_idempotency_key` of the reference.
        """
        return reference_idempotency_key(reference)

    async def create_pix_charge(self, request: PixChargeRequest) -> PixCharge:
        """Create a Pix order.

        ``expires_in`` becomes ``expiration_time`` as an ISO 8601 duration in
        whole seconds (``PT1800S``), which the sandbox accepted. Without it,
        the order expired 24 hours after creation.

        Args:
            request (PixChargeRequest): What to charge, and for whom.

        Returns:
            PixCharge: The created charge, ``PENDING``, with ``br_code`` and
            ``qr_code_base64``.

        Raises:
            httpx.HTTPStatusError: For any non-2xx answer — including ``400``
                for an order without a payer, and ``409``
                ``idempotency_key_already_used`` when the reference was
                already used for a create with another body (another amount,
                payer, description or expiry). That ``409`` is a conflict in
                the caller's data, not a transient failure: the existing
                order is not read back on its behalf, because answering it
                would hand over a charge for an amount nobody asked for.
            ValueError: If the answer is not an order with an id and amount.

        Repeating the create with the same request answers the order the
        first call opened — see :func:`reference_idempotency_key`.
        """
        amount = str(from_cents(request.amount_cents))
        payment: dict[str, Any] = {
            "amount": amount,
            "payment_method": {"id": "pix", "type": "bank_transfer"},
        }
        if request.expires_in is not None:
            payment["expiration_time"] = f"PT{int(request.expires_in.total_seconds())}S"
        body: dict[str, Any] = {
            "type": "online",
            "processing_mode": "automatic",
            "total_amount": amount,
            "external_reference": request.reference,
            "payer": _payer(request.payer),
            "transactions": {"payments": [payment]},
        }
        if request.description is not None:
            body["description"] = request.description
        return _to_pix_charge(await self._create(body, request.reference))

    async def get_pix_charge(self, charge_id: str) -> PixCharge:
        """Read a Pix order back.

        Args:
            charge_id (str): :attr:`PixCharge.provider_charge_id`, the order id.

        Returns:
            PixCharge: The charge as Mercado Pago reports it now.
        """
        return _to_pix_charge(await self._get(charge_id))

    async def cancel_pix_charge(self, charge_id: str) -> PixCharge:
        """Cancel an unpaid Pix order (``POST /v1/orders/{id}/cancel``).

        Args:
            charge_id (str): :attr:`PixCharge.provider_charge_id`.

        Returns:
            PixCharge: The order after cancellation, ``CANCELLED``.
        """
        return _to_pix_charge(await self._action(charge_id, "cancel"))

    @overload
    async def refund_pix_charge(
        self,
        charge_id: str,
        amount_cents: int | None = None,
        *,
        refund_reference: None = None,
    ) -> PixCharge: ...

    @overload
    async def refund_pix_charge(
        self,
        charge_id: str,
        amount_cents: int | None = None,
        *,
        refund_reference: str,
    ) -> PixRefund: ...

    async def refund_pix_charge(
        self,
        charge_id: str,
        amount_cents: int | None = None,
        *,
        refund_reference: str | None = None,
    ) -> PixCharge | PixRefund:
        """Refund a paid Pix order in full or in part.

        Two forms, told apart by ``refund_reference``:

        * **With** it — the :class:`~...payment.base.PixRefundProvider`
          form. The ``X-Idempotency-Key`` is derived from the order id and
          the reference (:func:`_refund_idempotency_key`), so repeating the
          call replays the refund instead of applying it twice. The order is
          read first: asking for more than is left raises
          :class:`~tempest_fastapi_sdk.exceptions.PixRefundExceedsBalanceException`
          — after the request still goes out under the derived key, so a
          retry of a refund that already landed (which is why nothing is
          left) gets the provider's replay instead of the exception. Returns
          a :class:`PixRefund`.
        * **Without** it — the form this method had before the refund
          contract existed, kept unchanged: a fresh key per call (retries of
          that one call are still safe, a second call is a second refund),
          no balance check, and a :class:`PixCharge` back.

        Mercado Pago's refund entries carry no reference of the caller's,
        so the refund this call made is read as the **last** entry of the
        action's answer — in the sandbox fixtures the answer lists every
        refund of the order, oldest first (``pix_refund_rest.json``). That
        a replayed answer is byte-for-byte the first one was measured on the
        create (``vendor/mercadopago-evidence.md`` section 9.6), not on the
        refund route.

        Args:
            charge_id (str): :attr:`PixCharge.provider_charge_id`.
            amount_cents (int | None): How much to refund; ``None`` refunds
                what is left.
            refund_reference (str | None): The refund's idempotency key.

        Returns:
            PixCharge | PixRefund: A :class:`PixRefund` when
            ``refund_reference`` is given; otherwise the order after the
            refund, as before. Observed on 2026-10-10: ``PAID`` with
            ``provider_status`` ``processed`` and the refund under
            ``raw["transactions"]["refunds"]`` after a partial one,
            ``REFUNDED`` after the rest.

        Raises:
            PixRefundExceedsBalanceException: With a reference, when the
                order has less left than asked and Mercado Pago refuses.
            PixRefundReferenceConflictException: With a reference, when
                Mercado Pago answers ``409 idempotency_key_already_used`` —
                the reference went out before with another amount.
            httpx.HTTPStatusError: For any other non-2xx answer — ``409
                cannot_refund_order`` for an unpaid order, which is cancelled,
                not refunded.
            ValueError: If ``amount_cents`` is not positive, or a partial
                refund is asked of an order with no payment to address.
        """
        if amount_cents is not None and amount_cents <= 0:
            raise ValueError(f"amount_cents must be positive: {amount_cents!r}")
        if refund_reference is None:
            return _to_pix_charge(await self._refund(charge_id, amount_cents))
        return await self._idempotent_refund(charge_id, amount_cents, refund_reference)

    async def _idempotent_refund(
        self, charge_id: str, amount_cents: int | None, refund_reference: str
    ) -> PixRefund:
        """Run the keyed refund behind :meth:`refund_pix_charge`.

        Args:
            charge_id (str): The order id.
            amount_cents (int | None): How much to refund; ``None`` refunds
                what is left.
            refund_reference (str): The refund's idempotency key.

        Returns:
            PixRefund: The refund this reference names.

        Raises:
            PixRefundExceedsBalanceException: When the order has less left
                than asked and Mercado Pago refuses.
            PixRefundReferenceConflictException: When the key was used
                before with another body.
            httpx.HTTPStatusError: For any other non-2xx answer.
            ValueError: If a partial refund is asked of an order with no
                payment to address.
        """
        order = await self._get(charge_id)
        refundable = _cents(order, "total_amount") - _counted_refund_cents(order)
        exceeds = refundable <= 0 if amount_cents is None else amount_cents > refundable
        body: dict[str, Any] | None = None
        if amount_cents is not None:
            payment_id = _as_optional_str(_first_payment(order).get("id"))
            if payment_id is None:
                raise ValueError(f"Order {charge_id!r} has no payment to refund.")
            body = {
                "transactions": [
                    {"id": payment_id, "amount": str(from_cents(amount_cents))}
                ]
            }
        try:
            answer = await self._action(
                charge_id,
                "refund",
                body,
                retryable={**RETRYABLE_ACTION_ERRORS, **REFUND_RETRYABLE_ERRORS},
                idempotency_key=_refund_idempotency_key(charge_id, refund_reference),
            )
        except httpx.HTTPStatusError as error:
            if IDEMPOTENCY_KEY_REUSED_CODE in _error_codes(error.response):
                raise PixRefundReferenceConflictException(
                    charge_id, refund_reference=refund_reference
                ) from error
            if exceeds:
                raise PixRefundExceedsBalanceException(
                    charge_id,
                    requested_cents=amount_cents,
                    refundable_cents=max(refundable, 0),
                ) from error
            raise
        entries = _refund_entries(answer)
        if not entries:
            raise ValueError(
                f"Mercado Pago answered the refund of {charge_id!r} without "
                "listing a refund."
            )
        entry = entries[-1]
        raw_status = entry.get("status")
        refunded = _counted_refund_cents(await self._get(charge_id))
        return PixRefund(
            provider=PROVIDER_NAME,
            provider_charge_id=charge_id,
            refund_reference=refund_reference,
            provider_refund_id=_as_optional_str(entry.get("id")),
            amount_cents=_cents(entry, "amount"),
            refunded_cents=refunded,
            status=_refund_status(entry),
            provider_status=raw_status if isinstance(raw_status, str) else "",
            raw=dict(entry),
        )

    async def get_refunded_cents(self, charge_id: str) -> int:
        """Sum the refunds the order lists, failed ones left out.

        Reads ``transactions.refunds`` of ``GET /v1/orders/{id}``. A refund
        in a state :data:`REFUND_STATUS_MAP` does not name counts.

        Args:
            charge_id (str): :attr:`PixCharge.provider_charge_id`.

        Returns:
            int: Cents refunded or in flight; ``0`` with no refund.

        Raises:
            httpx.HTTPStatusError: For any non-2xx answer.
        """
        return _counted_refund_cents(await self._get(charge_id))

    def parse_webhook(self, event: object) -> PixPaymentEvent:
        """Turn a verified, re-read delivery into a canonical Pix event.

        Args:
            event (object): A :class:`MercadoPagoOrderDelivery`.

        Returns:
            PixPaymentEvent: The event, its type read off the re-read order
            (:data:`STATUS_EVENT_MAP`). ``provider_event_name`` and ``raw``
            come from the unsigned body: log them, do not decide on them.

        Raises:
            TypeError: If handed anything else — in particular the bare
                :class:`MercadoPagoWebhookEvent`, which carries no state and
                could only become ``UNKNOWN``, leaving a service that settles
                on ``CHARGE_PAID`` silently stuck.
        """
        if not isinstance(event, MercadoPagoOrderDelivery):
            hint = (
                " Use make_mercado_pago_webhook_delivery_dependency, which "
                "re-reads the order the notification points at."
                if isinstance(event, MercadoPagoWebhookEvent)
                else ""
            )
            raise TypeError(
                "parse_webhook expects a MercadoPagoOrderDelivery, "
                f"got {type(event).__name__}.{hint}"
            )
        notification = event.notification
        action = notification.payload.get("action")
        name = action if isinstance(action, str) and action else notification.topic
        charge: PixCharge | None = None
        event_type = PixEventTypeEnum.UNKNOWN
        if event.order is not None and _payment_method(event.order).get("id") == "pix":
            charge = _to_pix_charge(event.order)
            event_type = STATUS_EVENT_MAP.get(charge.status, PixEventTypeEnum.UNKNOWN)
        return PixPaymentEvent(
            provider=PROVIDER_NAME,
            type=event_type,
            provider_event_name=name,
            charge=charge,
            raw=notification.payload,
        )


class MercadoPagoCardProvider(_OrdersClient):
    """Mercado Pago cards as a :class:`~...payment.base.CardProvider`, over Orders.

    Attributes:
        provider_name (str): Always ``"mercado_pago"``.
    """

    async def create_card_charge(self, request: CardChargeRequest) -> CardCharge:
        """Charge, or only authorize, a tokenized card.

        ``capture=False`` sends ``capture_mode: manual``; the order comes back
        ``action_required`` / ``waiting_capture``
        (:attr:`PaymentStatusEnum.AUTHORIZED`). Otherwise the provider's default
        applies, observed as ``automatic_async``.

        With installments, ``amount_cents`` goes out as both ``total_amount``
        and the payment ``amount``, and the provider adds the interest:
        observed on a 3x Amex order of R$ 1.000,00 (2026-10-30), ``201``
        ``processed`` / ``accredited``, ``installment_amount`` ``370.77``,
        ``paid_amount`` ``1112.31``. A full refund of that order returned
        ``1000.00`` — the price, not what the payer paid.

        Args:
            request (CardChargeRequest): What to charge.

        Returns:
            CardCharge: ``PAID``, ``AUTHORIZED``, or ``FAILED`` with the
            reason in ``status_detail`` — a decline answers HTTP 402 and is
            returned, not raised.

        Raises:
            httpx.HTTPStatusError: For a non-2xx answer other than a decline
                — ``400 invalid_transaction_amount`` for an installment count
                the card does not offer at this amount, among others.
            ValueError: If the answer is not an order.
        """
        amount = str(from_cents(request.amount_cents))
        body: dict[str, Any] = {
            "type": "online",
            "processing_mode": "automatic",
            "total_amount": amount,
            "external_reference": request.reference,
            "payer": _payer(request.payer),
            "transactions": {
                "payments": [
                    {
                        "amount": amount,
                        "payment_method": {
                            "id": request.payment_method_id,
                            "type": "credit_card",
                            "token": request.card_token,
                            "installments": request.installments,
                        },
                    }
                ]
            },
        }
        if not request.capture:
            body["capture_mode"] = "manual"
        if request.description is not None:
            body["description"] = request.description
        return _to_card_charge(await self._create(body, request.reference))

    async def get_card_charge(self, charge_id: str) -> CardCharge:
        """Read a card order back.

        Args:
            charge_id (str): :attr:`CardCharge.provider_charge_id`.

        Returns:
            CardCharge: The charge as Mercado Pago reports it now.
        """
        return _to_card_charge(await self._get(charge_id))

    async def capture_card_charge(self, charge_id: str) -> CardCharge:
        """Capture an authorization, then read the order back.

        ``POST /v1/orders/{id}/capture`` answers only the order's id, status,
        status detail and transactions — measured, no ``total_amount`` — so
        the order is read again to return a whole charge. The capture has
        already happened when that read runs.

        Args:
            charge_id (str): :attr:`CardCharge.provider_charge_id`.

        Returns:
            CardCharge: The order after capture, ``PAID``.
        """
        await self._action(charge_id, "capture")
        return _to_card_charge(await self._get(charge_id))

    async def cancel_card_charge(self, charge_id: str) -> CardCharge:
        """Release an authorization (``POST /v1/orders/{id}/cancel``).

        Args:
            charge_id (str): :attr:`CardCharge.provider_charge_id`.

        Returns:
            CardCharge: The order after cancellation, ``CANCELLED``.
        """
        return _to_card_charge(await self._action(charge_id, "cancel"))

    async def refund_card_charge(
        self, charge_id: str, amount_cents: int | None = None
    ) -> CardCharge:
        """Refund a card order in full or in part, then read it back.

        Args:
            charge_id (str): :attr:`CardCharge.provider_charge_id`.
            amount_cents (int | None): How much to refund; ``None`` refunds
                what is left.

        Returns:
            CardCharge: The order after the refund. Observed: ``PAID`` with
            ``status_detail`` ``partially_refunded`` after a partial one,
            ``REFUNDED`` after the rest.

        Raises:
            httpx.HTTPStatusError: For any non-2xx answer.
            ValueError: If a partial refund is asked of an order with no
                payment to address.
        """
        return _to_card_charge(await self._refund(charge_id, amount_cents))

    @staticmethod
    def charge_from_delivery(delivery: MercadoPagoOrderDelivery) -> CardCharge | None:
        """Read the card charge a re-read delivery carries, if any.

        Args:
            delivery (MercadoPagoOrderDelivery): From
                :func:`make_mercado_pago_webhook_delivery_dependency`.

        Returns:
            CardCharge | None: The charge when the re-read order is a card
            order, else ``None``.
        """
        order = delivery.order
        if order is None or _payment_method(order).get("type") not in {
            "credit_card",
            "debit_card",
        }:
            return None
        return _to_card_charge(order)


def make_mercado_pago_webhook_delivery_dependency(
    secret: str,
    client: MercadoPagoPixProvider | MercadoPagoCardProvider,
    *,
    tolerance_seconds: float | None = DEFAULT_TOLERANCE_SECONDS,
    versions: Sequence[str] = DEFAULT_SIGNATURE_VERSIONS,
) -> Callable[..., Coroutine[Any, Any, MercadoPagoOrderDelivery]]:
    """Build a FastAPI dependency yielding a verified, re-read delivery.

    Args:
        secret (str): The webhook secret from the Mercado Pago dashboard. An
            empty secret rejects every delivery.
        client (MercadoPagoPixProvider | MercadoPagoCardProvider): Either
            adapter; used to re-read the order.
        tolerance_seconds (float | None): Maximum drift between the
            signature's ``ts`` and the clock. Defaults to
            :data:`DEFAULT_TOLERANCE_SECONDS`; ``None`` skips the check.
        versions (Sequence[str]): Hash versions to accept, in preference
            order.

    Returns:
        Callable[..., Coroutine[Any, Any, MercadoPagoOrderDelivery]]: The
        dependency. It refuses an unsigned or badly signed delivery with 401
        before the route runs, and re-reads the order by the signed
        ``data.id``.
    """
    verified = make_mercado_pago_webhook_dependency(
        secret,
        tolerance_seconds=tolerance_seconds,
        versions=versions,
    )

    async def dependency(
        notification: MercadoPagoWebhookEvent = Depends(verified),
    ) -> MercadoPagoOrderDelivery:
        """Re-read the order behind a verified notification.

        Args:
            notification (MercadoPagoWebhookEvent): The verified notification.

        Returns:
            MercadoPagoOrderDelivery: The delivery the adapters read.
        """
        return await client.read_delivery(notification)

    return dependency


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

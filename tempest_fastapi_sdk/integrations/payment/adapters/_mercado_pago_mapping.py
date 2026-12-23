"""Mercado Pago order payloads mapped to and from the canonical payment types.

Split out of :mod:`tempest_fastapi_sdk.integrations.payment.adapters.mercado_pago`,
which re-exports every public name here; import them from there. The
constants (status tables, retryable error codes, idempotency namespaces) and
the pure functions that read an order or build one live here, with no
network and no client state.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from datetime import datetime
from http import HTTPStatus
from typing import Any, Final

import httpx

from tempest_fastapi_sdk.integrations.payment.base import (
    CardCharge,
    PaymentStatusEnum,
    PixCharge,
    PixEventTypeEnum,
    PixPayer,
    PixRefundStatusEnum,
)
from tempest_fastapi_sdk.integrations.payment.mercado_pago.money import to_cents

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


def _paid_short(order: Mapping[str, Any], total_cents: int) -> bool:
    """Tell whether an order's payment says less was paid than it asked.

    Args:
        order (Mapping[str, Any]): The order.
        total_cents (int): Its ``total_amount``, in cents.

    Returns:
        bool: ``True`` when the first payment carries a ``paid_amount`` below
        ``total_cents``, or one that cannot be read as cents — nothing then
        says the order was covered. An order without ``paid_amount`` (every
        unpaid one in the sandbox captures) says neither, and is ``False``.
        The sandbox keeps ``paid_amount`` whole after a partial refund
        (``pix_get_after_partial_refund``), so a refund does not read as a
        short payment.
    """
    payment = _first_payment(order)
    if payment.get("paid_amount") is None:
        return False
    paid = _optional_cents(payment, "paid_amount")
    return paid is None or paid < total_cents


def _to_pix_charge(order: Mapping[str, Any]) -> PixCharge:
    """Map an order onto the canonical Pix charge.

    Args:
        order (Mapping[str, Any]): The order, as decoded.

    Returns:
        PixCharge: The charge. ``raw`` is the order verbatim. A paid order
        whose payment carries a ``paid_amount`` below ``total_amount``, or
        an unreadable one, is :attr:`PaymentStatusEnum.UNKNOWN`: the charge
        only carries the full amount, which a settlement check would accept
        (#1162; up to 1.7.1 it was ``PAID``). Cards are mapped by
        :func:`_to_card_charge`, where installments make ``paid_amount``
        differ from the price on purpose.

    Raises:
        ValueError: If the order has no id or no readable ``total_amount`` —
            the only fields refused, so a malformed field the adapter does
            not use cannot fail a create after the order exists.
    """
    method = _payment_method(order)
    raw_status = order.get("status")
    total_cents = _cents(order, "total_amount")
    status = _status(order)
    if status is PaymentStatusEnum.PAID and _paid_short(order, total_cents):
        status = PaymentStatusEnum.UNKNOWN
    return PixCharge(
        provider=PROVIDER_NAME,
        provider_charge_id=_order_id(order),
        reference=_as_optional_str(order.get("external_reference")) or "",
        amount_cents=total_cents,
        currency=_as_optional_str(order.get("currency")) or "BRL",
        status=status,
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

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

from collections.abc import Awaitable, Callable, Sequence
from typing import Any, overload

import httpx
from fastapi import Depends

from tempest_fastapi_sdk.exceptions.payment import (
    PixRefundExceedsBalanceException,
    PixRefundReferenceConflictException,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_client import (
    MercadoPagoOrderDelivery as MercadoPagoOrderDelivery,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_client import (
    _OrdersClient as _OrdersClient,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    AUTHORIZED_STATUS_DETAIL as AUTHORIZED_STATUS_DETAIL,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    DEFAULT_ACTION_RETRY_DELAYS as DEFAULT_ACTION_RETRY_DELAYS,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    EXPIRED_STATUS_DETAIL as EXPIRED_STATUS_DETAIL,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    IDEMPOTENCY_KEY_REUSED_CODE as IDEMPOTENCY_KEY_REUSED_CODE,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    ORDER_ID_PATTERN as ORDER_ID_PATTERN,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    ORDER_TOPIC as ORDER_TOPIC,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    ORDERS_PATH as ORDERS_PATH,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    PIX_IDEMPOTENCY_NAMESPACE as PIX_IDEMPOTENCY_NAMESPACE,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    PROVIDER_NAME as PROVIDER_NAME,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    REFUND_IDEMPOTENCY_NAMESPACE as REFUND_IDEMPOTENCY_NAMESPACE,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    REFUND_RETRYABLE_ERRORS as REFUND_RETRYABLE_ERRORS,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    REFUND_STATUS_MAP as REFUND_STATUS_MAP,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    RETRYABLE_ACTION_ERRORS as RETRYABLE_ACTION_ERRORS,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    STATUS_EVENT_MAP as STATUS_EVENT_MAP,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    STATUS_MAP as STATUS_MAP,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    _as_optional_str as _as_optional_str,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    _cents as _cents,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    _counted_refund_cents as _counted_refund_cents,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    _error_codes as _error_codes,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    _first_payment as _first_payment,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    _payer as _payer,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    _payment_method as _payment_method,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    _refund_entries as _refund_entries,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    _refund_idempotency_key as _refund_idempotency_key,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    _refund_status as _refund_status,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    _to_card_charge as _to_card_charge,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    _to_pix_charge as _to_pix_charge,
)
from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    reference_idempotency_key as reference_idempotency_key,
)
from tempest_fastapi_sdk.integrations.payment.base import (
    CardCharge,
    CardChargeRequest,
    PixCharge,
    PixChargeRequest,
    PixEventTypeEnum,
    PixPaymentEvent,
    PixRefund,
    _refund_reference,
)
from tempest_fastapi_sdk.integrations.payment.mercado_pago.money import (
    from_cents,
)
from tempest_fastapi_sdk.integrations.payment.mercado_pago.webhooks import (
    DEFAULT_SIGNATURE_VERSIONS,
    DEFAULT_TOLERANCE_SECONDS,
    MercadoPagoWebhookEvent,
    make_mercado_pago_webhook_dependency,
)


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
                Stripped before anything else: the key is derived from the
                stripped text, which is also what :class:`PixRefund` hands
                back, so a retry with either spelling replays the refund.
                Up to 1.7.1 the key came from the padded text, and a refund
                sent with surrounding whitespace before the update gets a
                new key when retried after it (#1161).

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
            ValueError: If ``refund_reference`` is blank or ``amount_cents``
                is not positive (both before any request), or a partial
                refund is asked of an order with no payment to address.
        """
        if refund_reference is not None:
            refund_reference = _refund_reference(refund_reference)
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
) -> Callable[..., Awaitable[MercadoPagoOrderDelivery]]:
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
        Callable[..., Awaitable[MercadoPagoOrderDelivery]]: The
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

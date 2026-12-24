"""The Orders API client shared by the Mercado Pago Pix and card adapters.

Split out of :mod:`tempest_fastapi_sdk.integrations.payment.adapters.mercado_pago`,
which re-exports :class:`MercadoPagoOrderDelivery` (what the client's
webhook re-read returns) and :class:`_OrdersClient`.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any

import httpx

from tempest_fastapi_sdk.integrations.payment.adapters._mercado_pago_mapping import (
    DEFAULT_ACTION_RETRY_DELAYS,
    ORDER_ID_PATTERN,
    ORDER_TOPIC,
    ORDERS_PATH,
    PROVIDER_NAME,
    REFUND_RETRYABLE_ERRORS,
    RETRYABLE_ACTION_ERRORS,
    _as_optional_str,
    _first_payment,
    _is_retryable,
    _order_body,
)
from tempest_fastapi_sdk.integrations.payment.mercado_pago._webhook_event import (
    MercadoPagoWebhookEvent,
)
from tempest_fastapi_sdk.integrations.payment.mercado_pago.money import from_cents
from tempest_fastapi_sdk.utils.http_client import HTTPClient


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

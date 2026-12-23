"""A Pix paid with less than the charge asked for is not ``PAID`` (#1162).

Up to 1.7.1 both adapters reported such a charge ``PAID`` with the charge's
full amount, so a service that checks ``amount_cents`` before releasing an
order passed the check. The bodies here are the captured ones (the OpenPix
specification's ``OPENPIX:CHARGE_COMPLETED`` example, the Mercado Pago
sandbox's ``pix_get_paid``) with only the paid amount changed: no provider
was seen sending a short settlement, so this is a defence, not a replay.
"""

from __future__ import annotations

import copy
from typing import Any

import httpx
import pytest

from tempest_fastapi_sdk.integrations.payment import (
    PaymentStatusEnum,
    PixEventTypeEnum,
)
from tempest_fastapi_sdk.integrations.payment.adapters.mercado_pago import (
    MercadoPagoOrderDelivery,
    MercadoPagoPixProvider,
)
from tempest_fastapi_sdk.integrations.payment.mercado_pago import (
    MercadoPagoEventEnum,
    MercadoPagoWebhookEvent,
)
from tempest_fastapi_sdk.integrations.payment.openpix import (
    OpenPixEventEnum,
    OpenPixWebhookEvent,
)
from tests.integrations.payment.adapters._mercado_pago_adapter_support import (
    Recorder,
    _http,
    fixture,
)
from tests.integrations.payment.adapters._openpix_wire_support import (
    COMPLETED_DELIVERY,
    offline_provider,
)


def _openpix_delivery(
    *, value: object, with_discount: object, paid: object
) -> OpenPixWebhookEvent:
    """The settlement example with the charge's and the Pix's values replaced.

    Args:
        value (object): ``charge.value``.
        with_discount (object): ``charge.valueWithDiscount``; ``None`` drops
            the key.
        paid (object): ``pix.value``; ``None`` drops the ``pix`` object.

    Returns:
        OpenPixWebhookEvent: The verified event ``parse_webhook`` reads.
    """
    payload: dict[str, Any] = copy.deepcopy(COMPLETED_DELIVERY)
    payload["charge"]["value"] = value
    if with_discount is None:
        payload["charge"].pop("valueWithDiscount", None)
    else:
        payload["charge"]["valueWithDiscount"] = with_discount
    if paid is not None:
        payload["pix"] = {"value": paid}
    return OpenPixWebhookEvent(
        event=OpenPixEventEnum.CHARGE_COMPLETED,
        event_name="OPENPIX:CHARGE_COMPLETED",
        payload=payload,
    )


class TestOpenPixDelivery:
    """``parse_webhook`` compares ``pix.value`` with what the charge asked."""

    def test_a_short_pix_is_unknown(self) -> None:
        """The issue's reproduction: R$ 19,90 asked, R$ 0,01 paid."""
        event = offline_provider().parse_webhook(
            _openpix_delivery(value=1990, with_discount=None, paid=1)
        )

        assert event.type is PixEventTypeEnum.UNKNOWN
        assert event.charge is not None
        assert event.charge.status is PaymentStatusEnum.UNKNOWN
        assert event.charge.provider_status == "COMPLETED"
        assert event.charge.amount_cents == 1990

    def test_a_full_pix_is_paid(self) -> None:
        event = offline_provider().parse_webhook(
            _openpix_delivery(value=1990, with_discount=1990, paid=1990)
        )

        assert event.type is PixEventTypeEnum.CHARGE_PAID
        assert event.charge is not None
        assert event.charge.status is PaymentStatusEnum.PAID

    def test_a_discounted_charge_paid_in_full_is_paid(self) -> None:
        """Against ``value`` alone, a discount would read as paid short."""
        event = offline_provider().parse_webhook(
            _openpix_delivery(value=1990, with_discount=1500, paid=1500)
        )

        assert event.type is PixEventTypeEnum.CHARGE_PAID
        assert event.charge is not None
        assert event.charge.status is PaymentStatusEnum.PAID

    def test_short_of_the_discounted_value_is_unknown(self) -> None:
        event = offline_provider().parse_webhook(
            _openpix_delivery(value=1990, with_discount=1500, paid=1499)
        )

        assert event.type is PixEventTypeEnum.UNKNOWN
        assert event.charge is not None
        assert event.charge.status is PaymentStatusEnum.UNKNOWN

    @pytest.mark.parametrize("paid", ["abc", -5, 1.234, True])
    def test_an_unreadable_pix_value_is_unknown(self, paid: object) -> None:
        """Nothing says the charge was covered."""
        event = offline_provider().parse_webhook(
            _openpix_delivery(value=1990, with_discount=1990, paid=paid)
        )

        assert event.type is PixEventTypeEnum.UNKNOWN
        assert event.charge is not None
        assert event.charge.status is PaymentStatusEnum.UNKNOWN

    def test_a_delivery_without_a_pix_is_read_as_before(self) -> None:
        """No paid amount says neither short nor full."""
        event = offline_provider().parse_webhook(
            _openpix_delivery(value=1990, with_discount=1990, paid=None)
        )

        assert event.type is PixEventTypeEnum.CHARGE_PAID
        assert event.charge is not None
        assert event.charge.status is PaymentStatusEnum.PAID

    def test_the_specification_example_is_paid(self) -> None:
        """``pix.value`` equals ``valueWithDiscount`` in every vendored example."""
        event = offline_provider().parse_webhook(
            _openpix_delivery(value=1, with_discount=1, paid=1)
        )

        assert event.type is PixEventTypeEnum.CHARGE_PAID


def _paid_order(paid_amount: object) -> dict[str, Any]:
    """The sandbox's paid Pix order with ``paid_amount`` replaced.

    Args:
        paid_amount (object): The payment's ``paid_amount``; ``None`` drops
            the key.

    Returns:
        dict[str, Any]: The order body.
    """
    _, body = fixture("pix_get_paid")
    order: dict[str, Any] = copy.deepcopy(body)
    payment = order["transactions"]["payments"][0]
    if paid_amount is None:
        payment.pop("paid_amount", None)
    else:
        payment["paid_amount"] = paid_amount
    return order


async def _read(order: dict[str, Any]) -> tuple[PaymentStatusEnum, int]:
    """Read ``order`` back through ``get_pix_charge``.

    Args:
        order (dict[str, Any]): The body the provider answers.

    Returns:
        tuple[PaymentStatusEnum, int]: The charge's status and amount.
    """
    provider = MercadoPagoPixProvider(_http(Recorder(httpx.Response(200, json=order))))
    charge = await provider.get_pix_charge(str(order["id"]))
    return charge.status, charge.amount_cents


class TestMercadoPagoOrder:
    """A paid Pix order compares ``paid_amount`` with ``total_amount``."""

    async def test_a_short_payment_is_unknown(self) -> None:
        """The issue's reproduction: ``19.90`` asked, ``0.01`` paid."""
        assert await _read(_paid_order("0.01")) == (PaymentStatusEnum.UNKNOWN, 1990)

    async def test_the_captured_paid_order_is_paid(self) -> None:
        assert await _read(_paid_order("19.90")) == (PaymentStatusEnum.PAID, 1990)

    async def test_an_order_without_a_paid_amount_is_read_as_before(self) -> None:
        assert await _read(_paid_order(None)) == (PaymentStatusEnum.PAID, 1990)

    @pytest.mark.parametrize("paid", ["abc", "-1.00", "19.901"])
    async def test_an_unreadable_paid_amount_is_unknown(self, paid: str) -> None:
        status, _ = await _read(_paid_order(paid))

        assert status is PaymentStatusEnum.UNKNOWN

    async def test_a_partially_refunded_order_stays_paid(self) -> None:
        """The sandbox keeps ``paid_amount`` whole after a partial refund."""
        _, body = fixture("pix_get_after_partial_refund")

        status, _ = await _read(body)

        assert status is PaymentStatusEnum.PAID

    @pytest.mark.parametrize(
        ("paid", "expected"),
        [("0.01", PixEventTypeEnum.UNKNOWN), ("19.90", PixEventTypeEnum.CHARGE_PAID)],
    )
    def test_a_delivery_of_a_short_payment_is_unknown(
        self, paid: str, expected: PixEventTypeEnum
    ) -> None:
        """The re-read order decides the event, so the same rule applies."""
        order = _paid_order(paid)
        provider = MercadoPagoPixProvider(_http(Recorder(httpx.Response(500))))
        notification = MercadoPagoWebhookEvent(
            topic="order",
            event=MercadoPagoEventEnum.from_value("order"),
            data_id=str(order["id"]),
            payload={"action": "order.processed", "data": {"id": order["id"]}},
        )

        event = provider.parse_webhook(
            MercadoPagoOrderDelivery(notification=notification, order=order)
        )

        assert event.type is expected

"""Mercado Pago webhook deliveries: the order re-read and the signed route.

Split from :mod:`tests.integrations.payment.adapters.test_mercado_pago_adapter`,
whose docstring describes the suite; the shared helpers live in
:mod:`tests.integrations.payment.adapters._mercado_pago_adapter_support`.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.integrations.payment import (
    PaymentStatusEnum,
    PixConfirmationOutcomeEnum,
    PixEventTypeEnum,
    confirm_pix_payment,
)
from tempest_fastapi_sdk.integrations.payment.adapters.mercado_pago import (
    MercadoPagoCardProvider,
    MercadoPagoOrderDelivery,
    MercadoPagoPixProvider,
    make_mercado_pago_webhook_delivery_dependency,
)
from tempest_fastapi_sdk.integrations.payment.mercado_pago import (
    MercadoPagoEventEnum,
    MercadoPagoWebhookEvent,
    sign_manifest,
)
from tempest_fastapi_sdk.utils.retry import RetryPolicy
from tests.integrations.payment.adapters._mercado_pago_adapter_support import (
    SECRET,
    Recorder,
    _http,
    fixture,
    response,
)


def _notification(
    data_id: str, *, topic: str = "order", action: str = "order.updated"
) -> MercadoPagoWebhookEvent:
    """Build a verified notification by hand.

    Args:
        data_id (str): The signed resource id.
        topic (str): The delivery's topic.
        action (str): The body's ``action``.

    Returns:
        MercadoPagoWebhookEvent: The notification.
    """
    return MercadoPagoWebhookEvent(
        topic=topic,
        event=(
            MercadoPagoEventEnum.from_value(topic)
            if MercadoPagoEventEnum.has_value(topic)
            else MercadoPagoEventEnum.UNKNOWN
        ),
        data_id=data_id,
        payload={"action": action, "type": topic, "data": {"id": data_id}},
    )


class TestDelivery:
    """The re-read decides; the body never does."""

    async def test_a_cancelled_pix_is_charge_cancelled(self) -> None:
        """Type from the re-read order."""
        _, order = fixture("pix_get_after_cancel")
        provider = MercadoPagoPixProvider(
            _http(Recorder(response("pix_get_after_cancel")))
        )

        event = provider.parse_webhook(
            await provider.read_delivery(_notification(order["id"]))
        )

        assert event.type is PixEventTypeEnum.CHARGE_CANCELLED
        assert event.charge is not None
        assert event.charge.status is PaymentStatusEnum.CANCELLED
        assert event.provider_event_name == "order.updated"

    async def test_an_expired_pix_is_charge_expired(self) -> None:
        """`canceled` / `expired` is an expiry, not a cancellation."""
        _, order = fixture("pix_get_expired")
        provider = MercadoPagoPixProvider(_http(Recorder(response("pix_get_expired"))))

        event = provider.parse_webhook(
            await provider.read_delivery(_notification(order["id"]))
        )

        assert event.type is PixEventTypeEnum.CHARGE_EXPIRED

    async def test_a_paid_pix_is_charge_paid(self) -> None:
        """Observed paid order."""
        _, order = fixture("pix_get_paid")
        provider = MercadoPagoPixProvider(_http(Recorder(response("pix_get_paid"))))

        event = provider.parse_webhook(
            await provider.read_delivery(_notification(order["id"]))
        )

        assert event.type is PixEventTypeEnum.CHARGE_PAID

    async def test_a_pending_pix_is_charge_created(self) -> None:
        """Waiting for transfer."""
        _, order = fixture("pix_get")
        provider = MercadoPagoPixProvider(_http(Recorder(response("pix_get"))))

        event = provider.parse_webhook(
            await provider.read_delivery(_notification(order["id"]))
        )

        assert event.type is PixEventTypeEnum.CHARGE_CREATED

    async def test_an_action_alone_identifies_an_order_delivery(self) -> None:
        """Topic absent, `order.*` action present: still re-read."""
        provider = MercadoPagoPixProvider(_http(Recorder(response("pix_get"))))

        delivery = await provider.read_delivery(_notification("ORD1", topic="other"))

        assert delivery.order is not None

    async def test_another_resource_is_not_fetched(self) -> None:
        """A payment notification is not an order."""
        recorder = Recorder(response("pix_get"))
        provider = MercadoPagoPixProvider(_http(recorder))

        delivery = await provider.read_delivery(
            _notification("123", topic="payment", action="payment.updated")
        )

        assert recorder.requests == []
        assert provider.parse_webhook(delivery).type is PixEventTypeEnum.UNKNOWN

    async def test_an_id_that_is_not_an_order_id_is_not_fetched(self) -> None:
        """Nothing but `[A-Za-z0-9]+` reaches the path."""
        recorder = Recorder(response("pix_get"))
        provider = MercadoPagoPixProvider(_http(recorder))

        delivery = await provider.read_delivery(_notification("../payments/1"))

        assert recorder.requests == []
        assert delivery.order is None

    async def test_an_id_with_a_trailing_newline_is_not_fetched(self) -> None:
        """``$`` matched before the ``\\n``, which then reached the path (#1023)."""
        recorder = Recorder(response("pix_get"))
        provider = MercadoPagoPixProvider(_http(recorder))

        delivery = await provider.read_delivery(_notification("ORD1\n"))

        assert recorder.requests == []
        assert delivery.order is None

    async def test_a_404_is_an_answer_not_a_failure(self) -> None:
        """The dashboard's simulation signs a made-up id."""
        provider = MercadoPagoPixProvider(
            _http(Recorder(httpx.Response(404, json={"errors": []})))
        )

        delivery = await provider.read_delivery(_notification("ORD1"))

        assert delivery.order is None

    async def test_a_card_order_is_not_a_pix_event(self) -> None:
        """The Pix adapter ignores a card order; the card adapter reads it."""
        provider = MercadoPagoPixProvider(_http(Recorder(response("card_approved"))))

        delivery = await provider.read_delivery(_notification("ORD1"))
        card = MercadoPagoCardProvider.charge_from_delivery(delivery)

        assert provider.parse_webhook(delivery).charge is None
        assert card is not None
        assert card.status is PaymentStatusEnum.PAID

    def test_the_bare_notification_is_refused(self) -> None:
        """It carries no state."""
        provider = MercadoPagoPixProvider(_http(Recorder(response("pix_get"))))

        with pytest.raises(TypeError, match="make_mercado_pago_webhook_delivery"):
            provider.parse_webhook(_notification("ORD1"))

    def test_a_hand_built_delivery_parses(self) -> None:
        """The dataclass is public for tests."""
        provider = MercadoPagoPixProvider(_http(Recorder(response("pix_get"))))

        event = provider.parse_webhook(
            MercadoPagoOrderDelivery(notification=_notification("ORD1"))
        )

        assert event.type is PixEventTypeEnum.UNKNOWN


def _signed(data_id: str, ts: str | None = None) -> dict[str, str]:
    """Sign a delivery the way Mercado Pago does.

    Args:
        data_id (str): The ``data.id`` value.
        ts (str | None): The ``ts`` to sign. ``None`` signs the current
            second, as a live delivery does.

    Returns:
        dict[str, str]: ``x-signature`` and ``x-request-id``.
    """
    ts = ts if ts is not None else str(int(time.time()))
    digest = sign_manifest(
        secret=SECRET, data_id=data_id, request_id="req-1", timestamp=ts
    )
    return {"x-signature": f"ts={ts},v1={digest}", "x-request-id": "req-1"}


def _app(provider: MercadoPagoPixProvider, order_id: str, amount_cents: int) -> FastAPI:
    """Mount the webhook route a service builds.

    Args:
        provider (MercadoPagoPixProvider): The adapter.
        order_id (str): The order the service stored.
        amount_cents (int): What the order costs.

    Returns:
        FastAPI: The app.
    """
    app = FastAPI()
    register_exception_handlers(app)
    dependency = make_mercado_pago_webhook_delivery_dependency(SECRET, provider)

    @app.post("/webhooks/mp")
    async def receive(
        delivery: MercadoPagoOrderDelivery = Depends(dependency),
    ) -> dict[str, Any]:
        """Settle like the recipe's service.

        Args:
            delivery (MercadoPagoOrderDelivery): The re-read delivery.

        Returns:
            dict[str, Any]: What happened.
        """
        event = provider.parse_webhook(delivery)
        if event.type is not PixEventTypeEnum.CHARGE_PAID or event.charge is None:
            return {"settled": None, "type": event.type.value}
        confirmation = await confirm_pix_payment(
            provider,
            order_id,
            reference=event.charge.reference,
            amount_cents=amount_cents,
        )
        return {"settled": confirmation.outcome.value}

    return app


class TestWebhookRoute:
    """Signature, re-read, settlement."""

    def test_a_signed_delivery_is_re_read(self) -> None:
        """A cancelled Pix: re-read, not settled."""
        _, order = fixture("pix_get_after_cancel")
        recorder = Recorder(response("pix_get_after_cancel"))
        app = _app(MercadoPagoPixProvider(_http(recorder)), order["id"], 1990)

        with TestClient(app) as client:
            answer = client.post(
                f"/webhooks/mp?data.id={order['id']}&type=order",
                headers=_signed(order["id"]),
                json={"action": "order.updated", "type": "order"},
            )

        assert answer.status_code == 200
        assert answer.json() == {"settled": None, "type": "charge_cancelled"}
        assert recorder.requests[0].url.path == f"/v1/orders/{order['id']}"

    def test_a_paid_order_settles(self) -> None:
        """`processed` re-read, then confirmed: `paid`."""
        _, order = fixture("pix_get")
        paid = {**order, "status": "processed", "status_detail": "accredited"}
        app = _app(
            MercadoPagoPixProvider(_http(Recorder(httpx.Response(200, json=paid)))),
            order["id"],
            1990,
        )

        with TestClient(app) as client:
            answer = client.post(
                f"/webhooks/mp?data.id={order['id']}&type=order",
                headers=_signed(order["id"]),
                json={"action": "order.updated", "type": "order"},
            )

        assert answer.json() == {"settled": PixConfirmationOutcomeEnum.PAID.value}

    def test_a_bad_signature_is_401_before_any_read(self) -> None:
        """No signature, no re-read."""
        recorder = Recorder(response("pix_get"))
        app = _app(MercadoPagoPixProvider(_http(recorder)), "ORD1", 1990)

        with TestClient(app) as client:
            answer = client.post(
                "/webhooks/mp?data.id=ORD1&type=order",
                headers={"x-signature": "ts=1,v1=00", "x-request-id": "req-1"},
                json={"type": "order"},
            )

        assert answer.status_code == 401
        assert recorder.requests == []

    def test_a_replayed_delivery_is_401_before_any_read(self) -> None:
        """A correctly signed delivery from an hour ago never reaches the read.

        The factory is built without ``tolerance_seconds``; before the
        default window, this replay verified and triggered a re-read.
        """
        recorder = Recorder(response("pix_get"))
        app = _app(MercadoPagoPixProvider(_http(recorder)), "ORD1", 1990)
        an_hour_ago = str(int(time.time()) - 3600)

        with TestClient(app) as client:
            answer = client.post(
                "/webhooks/mp?data.id=ORD1&type=order",
                headers=_signed("ORD1", ts=an_hour_ago),
                json={"type": "order"},
            )

        assert answer.status_code == 401
        assert recorder.requests == []

    def test_a_failed_re_read_is_not_acknowledged(self) -> None:
        """5xx on the re-read: the route fails, the provider retries."""
        app = _app(
            MercadoPagoPixProvider(
                _http(
                    Recorder(httpx.Response(503, json={})), RetryPolicy(max_attempts=1)
                )
            ),
            "ORD1",
            1990,
        )

        with TestClient(app, raise_server_exceptions=False) as client:
            answer = client.post(
                "/webhooks/mp?data.id=ORD1&type=order",
                headers=_signed("ORD1"),
                json={"type": "order"},
            )

        assert answer.status_code == 500

    def test_a_simulated_notification_is_acknowledged(self) -> None:
        """404 on the re-read: 200, nothing settled, no retry loop."""
        app = _app(
            MercadoPagoPixProvider(_http(Recorder(httpx.Response(404, json={})))),
            "ORD1",
            1990,
        )

        with TestClient(app) as client:
            answer = client.post(
                "/webhooks/mp?data.id=ORD9&type=order",
                headers=_signed("ORD9"),
                json={"action": "order.updated", "type": "order"},
            )

        assert answer.status_code == 200
        assert answer.json()["settled"] is None

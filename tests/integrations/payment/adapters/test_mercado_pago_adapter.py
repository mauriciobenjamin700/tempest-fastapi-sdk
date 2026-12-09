"""The Mercado Pago adapters, driven over the wire on bodies the sandbox sent.

Every response here is one Mercado Pago returned to the Orders API on
2026-10-09, redacted into ``fixtures/mercado_pago_orders/`` — ids, tokens,
the QR, URLs and account ids replaced by stable fakes, every key, type and
state kept (``vendor/mercadopago-evidence.md`` section 9). The transport is
an ``httpx.MockTransport``, so what is asserted is the request the adapter
put on the wire and how it read what came back.

This module drives the Pix adapter. The card adapter lives in
``test_mercado_pago_adapter_card.py``; the webhook half, in
``test_mercado_pago_adapter_delivery.py``, mounts a route: the defect this
design avoids — a notification that carries no state, settled on as if it
did — only shows through the dependency a consumer mounts.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest

from tempest_fastapi_sdk.exceptions import PixRefundReferenceConflictException
from tempest_fastapi_sdk.integrations.payment import (
    PaymentStatusEnum,
    PixChargeRequest,
    PixPayer,
    PixRefundStatusEnum,
)
from tempest_fastapi_sdk.integrations.payment.adapters.mercado_pago import (
    PIX_IDEMPOTENCY_NAMESPACE,
    REFUND_IDEMPOTENCY_NAMESPACE,
    MercadoPagoCardProvider,
    MercadoPagoPixProvider,
    reference_idempotency_key,
)
from tempest_fastapi_sdk.utils.retry import RetryPolicy
from tests.integrations.payment.adapters._mercado_pago_adapter_support import (
    BUYER,
    Recorder,
    _body,
    _card,
    _http,
    fixture,
    response,
)


class TestPix:
    """Pix through `/v1/orders`."""

    async def test_the_request_is_an_order_with_one_pix_payment(self) -> None:
        """Decimal strings, `pix`/`bank_transfer`, expiry in seconds."""
        recorder = Recorder(response("pix_create"))
        provider = MercadoPagoPixProvider(_http(recorder))

        await provider.create_pix_charge(
            PixChargeRequest(
                amount_cents=1990,
                reference="tempest-orders-pix",
                description="Pedido 1",
                expires_in=timedelta(minutes=30),
                payer=PixPayer(
                    email="buyer@example.com",
                    name="Maria da Silva",
                    tax_id="123.456.789-09",
                ),
            )
        )

        request = recorder.requests[0]
        body = _body(request)
        assert request.method == "POST"
        assert request.url.path == "/v1/orders"
        assert request.headers["X-Idempotency-Key"]
        assert body["total_amount"] == "19.90"
        assert body["external_reference"] == "tempest-orders-pix"
        assert body["description"] == "Pedido 1"
        assert body["payer"] == {
            "email": "buyer@example.com",
            "first_name": "Maria da Silva",
            "identification": {"number": "12345678909", "type": "CPF"},
        }
        assert body["transactions"]["payments"][0] == {
            "amount": "19.90",
            "expiration_time": "PT1800S",
            "payment_method": {"id": "pix", "type": "bank_transfer"},
        }

    async def test_the_created_order_maps_into_a_pending_charge(self) -> None:
        """QR from the payment method, order id as the charge id."""
        provider = MercadoPagoPixProvider(_http(Recorder(response("pix_create"))))

        charge = await provider.create_pix_charge(
            PixChargeRequest(amount_cents=1990, reference="x", payer=BUYER)
        )

        _, body = fixture("pix_create")
        assert charge.provider == "mercado_pago"
        assert charge.provider_charge_id == body["id"]
        assert charge.reference == "tempest-orders-pix"
        assert charge.amount_cents == 1990
        assert charge.status is PaymentStatusEnum.PENDING
        assert charge.provider_status == "action_required"
        assert charge.br_code is not None
        assert charge.br_code.startswith("000201")
        assert charge.qr_code_base64
        assert charge.qr_code_image_url is None
        assert charge.expires_at is not None
        assert charge.raw["transactions"]["payments"][0]["id"].startswith("PAY")

    async def test_read_and_cancel(self) -> None:
        """`GET` and `POST …/cancel` on the order id."""
        recorder = Recorder(response("pix_get"), response("pix_cancel"))
        provider = MercadoPagoPixProvider(_http(recorder))
        _, created = fixture("pix_create")

        read = await provider.get_pix_charge(created["id"])
        cancelled = await provider.cancel_pix_charge(created["id"])

        assert read.status is PaymentStatusEnum.PENDING
        assert cancelled.status is PaymentStatusEnum.CANCELLED
        assert recorder.requests[0].method == "GET"
        assert recorder.requests[0].url.path == f"/v1/orders/{created['id']}"
        assert recorder.requests[1].method == "POST"
        assert recorder.requests[1].url.path == f"/v1/orders/{created['id']}/cancel"
        assert recorder.requests[1].headers["X-Idempotency-Key"]

    async def test_a_transport_retry_reuses_the_idempotency_key(self) -> None:
        """A create retried after a 500 carries the same key."""
        recorder = Recorder(
            httpx.Response(500, json={"message": "boom"}), response("pix_create")
        )
        provider = MercadoPagoPixProvider(
            _http(recorder, RetryPolicy(max_attempts=2, backoff_initial_seconds=0.0))
        )

        await provider.create_pix_charge(
            PixChargeRequest(amount_cents=1990, reference="x", payer=BUYER)
        )

        keys = {r.headers["X-Idempotency-Key"] for r in recorder.requests}
        assert len(recorder.requests) == 2
        assert len(keys) == 1

    async def test_the_key_follows_the_reference_by_default(self) -> None:
        """Pix default: one key per reference, a UUID5, stable across calls (#754).

        The card adapter keeps one key per call, and a builder passed in wins
        over either default.
        """
        recorder = Recorder(response("pix_create"))
        default = MercadoPagoPixProvider(_http(recorder))
        by_reference = MercadoPagoPixProvider(
            _http(recorder), idempotency_key=lambda reference: reference
        )
        request = PixChargeRequest(amount_cents=1990, reference="order-9", payer=BUYER)
        other = PixChargeRequest(amount_cents=1990, reference="order-10", payer=BUYER)

        await default.create_pix_charge(request)
        await default.create_pix_charge(request)
        await default.create_pix_charge(other)
        await by_reference.create_pix_charge(request)

        keys = [r.headers["X-Idempotency-Key"] for r in recorder.requests]
        assert keys[0] == keys[1] == reference_idempotency_key("order-9")
        assert keys[2] != keys[0]
        assert keys[3] == "order-9"

    def test_the_key_derivation_is_pinned(self) -> None:
        """Moving the namespace would reopen every order across an upgrade."""
        assert (
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                "https://pypi.org/project/tempest-fastapi-sdk/#mercado-pago-pix-idempotency",
            )
            == PIX_IDEMPOTENCY_NAMESPACE
        )
        assert (
            reference_idempotency_key("order-1")
            == "a1c2bf84-4a98-52ab-b269-ee96e863f408"
        )
        assert uuid.UUID(reference_idempotency_key("pedido com espaço")).version == 5

    async def test_a_reused_reference_with_another_body_raises_409(self) -> None:
        """``idempotency_key_already_used`` reaches the caller, nothing re-read."""
        recorder = Recorder(
            httpx.Response(
                409,
                json={
                    "errors": [
                        {
                            "code": "idempotency_key_already_used",
                            "message": "Idempotency key already used.",
                        }
                    ]
                },
            )
        )
        provider = MercadoPagoPixProvider(_http(recorder))

        with pytest.raises(httpx.HTTPStatusError) as raised:
            await provider.create_pix_charge(
                PixChargeRequest(amount_cents=2990, reference="order-9", payer=BUYER)
            )

        assert raised.value.response.status_code == 409
        assert len(recorder.requests) == 1

    async def test_card_creates_get_a_key_per_call(self) -> None:
        """A declined card is retried with a new token under the same reference."""
        recorder = Recorder(response("card_approved"))
        provider = MercadoPagoCardProvider(_http(recorder))
        request = _card(reference="order-9")

        await provider.create_card_charge(request)
        await provider.create_card_charge(request)

        keys = [r.headers["X-Idempotency-Key"] for r in recorder.requests]
        assert keys[0] != keys[1]

    @pytest.mark.parametrize(
        "patch",
        [
            {"transactions": {"payments": [{"date_of_expiration": "garbage"}]}},
            {"transactions": "not-an-object"},
            {"currency": 42},
        ],
        ids=["expiry", "transactions", "currency"],
    )
    async def test_a_malformed_field_it_does_not_need_is_not_fatal(
        self, patch: dict[str, Any]
    ) -> None:
        """The order exists once POST answered; raising would invite a retry."""
        _, body = fixture("pix_create")
        provider = MercadoPagoPixProvider(
            _http(Recorder(httpx.Response(201, json={**body, **patch})))
        )

        charge = await provider.create_pix_charge(
            PixChargeRequest(amount_cents=1990, reference="x", payer=BUYER)
        )

        assert charge.amount_cents == 1990

    async def test_an_unreadable_amount_is_refused(self) -> None:
        """Never a charge of zero."""
        _, body = fixture("pix_create")
        provider = MercadoPagoPixProvider(
            _http(Recorder(httpx.Response(201, json={**body, "total_amount": None})))
        )

        with pytest.raises(ValueError, match="total_amount"):
            await provider.create_pix_charge(
                PixChargeRequest(amount_cents=1990, reference="x", payer=BUYER)
            )

    async def test_an_order_without_payer_surfaces_the_provider_400(self) -> None:
        """Measured: `'$.payer' - minimum 1 properties allowed`."""
        recorder = Recorder(
            httpx.Response(
                400,
                json={"errors": [{"code": "required_properties"}]},
            )
        )
        provider = MercadoPagoPixProvider(_http(recorder))

        with pytest.raises(httpx.HTTPStatusError):
            await provider.create_pix_charge(
                PixChargeRequest(amount_cents=1990, reference="x")
            )

        assert _body(recorder.requests[0])["payer"] == {}

    async def test_a_paid_pix_maps_into_a_paid_charge(self) -> None:
        """Observed: `processed` / `accredited`, with the end-to-end id."""
        provider = MercadoPagoPixProvider(_http(Recorder(response("pix_get_paid"))))
        _, order = fixture("pix_get_paid")

        charge = await provider.get_pix_charge(order["id"])

        assert charge.status is PaymentStatusEnum.PAID
        assert charge.provider_status == "processed"
        assert charge.end_to_end_id == "PIXPRUEBA183442965660"

    async def test_an_expired_pix_is_expired_not_cancelled(self) -> None:
        """Observed: an order past `PT60S` reads `canceled` / `expired`."""
        provider = MercadoPagoPixProvider(_http(Recorder(response("pix_get_expired"))))
        _, order = fixture("pix_get_expired")

        charge = await provider.get_pix_charge(order["id"])

        assert charge.status is PaymentStatusEnum.EXPIRED
        assert charge.provider_status == "canceled"

    async def test_a_partial_refund_addresses_the_payment(self) -> None:
        """Read for the `PAY…`, refund it, read the order back: still `PAID`."""
        recorder = Recorder(
            response("pix_get_paid"),
            response("pix_refund_partial"),
            response("pix_get_after_partial_refund"),
        )
        provider = MercadoPagoPixProvider(_http(recorder))
        _, paid = fixture("pix_get_paid")
        payment_id = paid["transactions"]["payments"][0]["id"]

        charge = await provider.refund_pix_charge(paid["id"], amount_cents=500)

        refund = recorder.requests[1]
        assert [r.method for r in recorder.requests] == ["GET", "POST", "GET"]
        assert refund.url.path == f"/v1/orders/{paid['id']}/refund"
        assert _body(refund) == {"transactions": [{"id": payment_id, "amount": "5.00"}]}
        assert charge.status is PaymentStatusEnum.PAID
        assert charge.amount_cents == 1990
        assert charge.raw["status_detail"] == "partially_refunded"
        assert charge.raw["transactions"]["refunds"][0]["amount"] == "5.00"

    async def test_a_full_refund_posts_no_body_and_reads_refunded(self) -> None:
        """No amount: what is left is refunded."""
        recorder = Recorder(
            response("pix_refund_rest"), response("pix_get_after_refund")
        )
        provider = MercadoPagoPixProvider(_http(recorder))
        _, paid = fixture("pix_get_paid")

        charge = await provider.refund_pix_charge(paid["id"])

        assert [r.method for r in recorder.requests] == ["POST", "GET"]
        assert recorder.requests[0].content == b""
        assert charge.status is PaymentStatusEnum.REFUNDED

    async def test_a_refund_is_retried_on_not_yet_with_the_same_key(self) -> None:
        """Same retry rule as the card refund."""
        not_yet = httpx.Response(
            422, json={"errors": [{"code": "unprocessable_entity"}]}
        )
        recorder = Recorder(
            not_yet, response("pix_refund_rest"), response("pix_get_after_refund")
        )
        provider = MercadoPagoPixProvider(_http(recorder), action_retry_delays=(0.0,))

        charge = await provider.refund_pix_charge("ORD1")

        posts = [r for r in recorder.requests if r.method == "POST"]
        assert len(posts) == 2
        assert len({r.headers["X-Idempotency-Key"] for r in posts}) == 1
        assert charge.status is PaymentStatusEnum.REFUNDED

    async def test_a_keyed_refund_reads_the_sandbox_answer(self) -> None:
        """With a reference: read, refund under a derived key, read back.

        The bodies are the sandbox's (``pix_refund_partial`` and the reads
        around it). The key is a UUID5 of the order id and the reference,
        so it is the same on every call and different from the reference.
        """
        recorder = Recorder(
            response("pix_get_paid"),
            response("pix_refund_partial"),
            response("pix_get_after_partial_refund"),
        )
        provider = MercadoPagoPixProvider(_http(recorder))
        _, paid = fixture("pix_get_paid")

        refund = await provider.refund_pix_charge(
            paid["id"], 500, refund_reference="ticket-1"
        )

        post = recorder.requests[1]
        key = post.headers["X-Idempotency-Key"]
        assert [r.method for r in recorder.requests] == ["GET", "POST", "GET"]
        assert key == str(
            uuid.uuid5(REFUND_IDEMPOTENCY_NAMESPACE, f"{paid['id']}\nticket-1")
        )
        assert refund.amount_cents == 500
        assert refund.refunded_cents == 500
        assert refund.provider_refund_id == "REF00000000000000000000000003"
        assert refund.status is PixRefundStatusEnum.COMPLETED
        assert refund.provider_status == "processed"
        assert refund.end_to_end_id is None
        assert refund.raw["transaction_id"] == "PAY00000000000000000000000002"

    async def test_a_keyed_rest_refund_is_the_last_entry(self) -> None:
        """The answer lists both refunds; the one this call made is the last."""
        recorder = Recorder(
            response("pix_get_after_partial_refund"),
            response("pix_refund_rest"),
            response("pix_get_after_refund"),
        )
        provider = MercadoPagoPixProvider(_http(recorder))

        refund = await provider.refund_pix_charge(
            "ORDTST00000000000000000000000001", refund_reference="ticket-2"
        )

        assert recorder.requests[1].content == b""
        assert refund.amount_cents == 1490
        assert refund.refunded_cents == 1990
        assert refund.provider_refund_id == "REF00000000000000000000000004"

    async def test_get_refunded_cents_sums_the_listed_refunds(self) -> None:
        """Both sandbox refunds count: 5,00 + 14,90."""
        provider = MercadoPagoPixProvider(
            _http(Recorder(response("pix_get_after_refund")))
        )

        assert await provider.get_refunded_cents("ORD1") == 1990

    async def test_an_unknown_refund_status_counts_as_refunded(self) -> None:
        """Only a failed refund is left out; an unclassified one is money gone."""
        _, order = fixture("pix_get_after_partial_refund")
        order["transactions"]["refunds"][0]["status"] = "in_process"
        provider = MercadoPagoPixProvider(
            _http(Recorder(httpx.Response(200, json=order)))
        )

        assert await provider.get_refunded_cents("ORD1") == 500

    async def test_a_reused_key_is_a_reference_conflict(self) -> None:
        """``409 idempotency_key_already_used`` becomes the typed conflict."""
        recorder = Recorder(
            response("pix_get_paid"),
            httpx.Response(
                409, json={"errors": [{"code": "idempotency_key_already_used"}]}
            ),
        )
        provider = MercadoPagoPixProvider(_http(recorder))

        with pytest.raises(PixRefundReferenceConflictException):
            await provider.refund_pix_charge("ORD1", 300, refund_reference="t-1")

    async def test_a_keyed_refund_of_an_unpaid_pix_still_raises_the_409(
        self,
    ) -> None:
        """Not over the balance, so the provider's refusal passes through."""
        recorder = Recorder(response("pix_get"), response("pix_refund_unpaid"))
        provider = MercadoPagoPixProvider(_http(recorder))

        with pytest.raises(httpx.HTTPStatusError) as caught:
            await provider.refund_pix_charge("ORD1", refund_reference="t-1")

        assert caught.value.response.status_code == 409

    async def test_an_unpaid_pix_cannot_be_refunded(self) -> None:
        """Observed: `409 cannot_refund_order`, raised at once."""
        recorder = Recorder(response("pix_refund_unpaid"))
        provider = MercadoPagoPixProvider(_http(recorder))

        with pytest.raises(httpx.HTTPStatusError) as caught:
            await provider.refund_pix_charge("ORD1")

        assert caught.value.response.status_code == 409
        assert len(recorder.requests) == 1

"""The Mercado Pago card adapter, driven over the wire on recorded answers.

Split from :mod:`tests.integrations.payment.adapters.test_mercado_pago_adapter`,
whose docstring describes the suite; the shared helpers live in
:mod:`tests.integrations.payment.adapters._mercado_pago_adapter_support`.
"""

from __future__ import annotations

import httpx
import pytest

from tempest_fastapi_sdk.integrations.payment import PaymentStatusEnum
from tempest_fastapi_sdk.integrations.payment.adapters.mercado_pago import (
    MercadoPagoCardProvider,
)
from tests.integrations.payment.adapters._mercado_pago_adapter_support import (
    Recorder,
    _body,
    _card,
    _http,
    fixture,
    response,
)


class TestCard:
    """Cards through `/v1/orders`."""

    async def test_the_request_carries_the_token_not_the_card(self) -> None:
        """Brand, token, installments; `capture_mode` only when deferring."""
        recorder = Recorder(response("card_approved"))
        provider = MercadoPagoCardProvider(_http(recorder))

        await provider.create_card_charge(_card())

        body = _body(recorder.requests[0])
        assert body["total_amount"] == "100.00"
        assert "capture_mode" not in body
        assert body["transactions"]["payments"][0]["payment_method"] == {
            "id": "visa",
            "type": "credit_card",
            "token": "tok_123",
            "installments": 1,
        }

    async def test_an_approved_card_is_paid(self) -> None:
        """`processed` / `accredited`."""
        provider = MercadoPagoCardProvider(_http(Recorder(response("card_approved"))))

        charge = await provider.create_card_charge(_card())

        assert charge.status is PaymentStatusEnum.PAID
        assert charge.status_detail == "accredited"
        assert charge.amount_cents == 10000
        assert charge.refunded_cents == 0
        assert charge.payment_method_id == "visa"
        assert charge.installments == 1

    async def test_a_decline_is_a_402_returned_not_raised(self) -> None:
        """The order is in `data`; the reason is the payment's detail."""
        provider = MercadoPagoCardProvider(_http(Recorder(response("card_rejected"))))

        charge = await provider.create_card_charge(_card())

        assert fixture("card_rejected")[0] == 402
        assert charge.status is PaymentStatusEnum.FAILED
        assert charge.provider_status == "failed"
        assert charge.status_detail == "rejected_by_issuer"
        assert charge.reference == "tempest-orders-card-rejected"

    async def test_authorize_then_capture(self) -> None:
        """`capture=False` is `manual`; the order waits, then settles."""
        _, manual = fixture("card_manual")
        _, capture = fixture("card_capture")
        read_back = {
            **manual,
            "status": capture["status"],
            "status_detail": capture["status_detail"],
            "transactions": capture["transactions"],
        }
        recorder = Recorder(
            response("card_manual"),
            response("card_capture"),
            httpx.Response(200, json=read_back),
        )
        provider = MercadoPagoCardProvider(_http(recorder))

        authorized = await provider.create_card_charge(_card(capture=False))
        captured = await provider.capture_card_charge(authorized.provider_charge_id)

        assert "total_amount" not in capture
        assert _body(recorder.requests[0])["capture_mode"] == "manual"
        assert authorized.status is PaymentStatusEnum.AUTHORIZED
        assert authorized.status_detail == "waiting_capture"
        assert recorder.requests[1].url.path.endswith("/capture")
        assert recorder.requests[2].method == "GET"
        assert captured.status is PaymentStatusEnum.PAID
        assert captured.amount_cents == 10000

    async def test_cancel_an_authorization(self) -> None:
        """`POST …/cancel` releases the hold."""
        provider = MercadoPagoCardProvider(
            _http(Recorder(response("card_cancel_auth")))
        )

        charge = await provider.cancel_card_charge("ORD1")

        assert charge.status is PaymentStatusEnum.CANCELLED

    async def test_a_transient_409_is_retried_with_the_same_key(self) -> None:
        """Measured 3/10 on an immediate cancel; the retry succeeded."""
        transient = httpx.Response(
            409,
            json={
                "errors": [
                    {
                        "code": "processor_communication_error",
                        "message": "The operation could not be completed. "
                        "Try again shortly.",
                    }
                ]
            },
        )
        recorder = Recorder(transient, response("card_cancel_auth"))
        provider = MercadoPagoCardProvider(
            _http(recorder), action_retry_delays=(0.0, 0.0)
        )

        charge = await provider.cancel_card_charge("ORD1")

        keys = {r.headers["X-Idempotency-Key"] for r in recorder.requests}
        assert charge.status is PaymentStatusEnum.CANCELLED
        assert len(recorder.requests) == 2
        assert len(keys) == 1

    async def test_another_409_is_a_real_conflict(self) -> None:
        """Only the processor code is retried."""
        recorder = Recorder(
            httpx.Response(409, json={"errors": [{"code": "invalid_status"}]}),
            response("card_cancel_auth"),
        )
        provider = MercadoPagoCardProvider(
            _http(recorder), action_retry_delays=(0.0, 0.0)
        )

        with pytest.raises(httpx.HTTPStatusError):
            await provider.cancel_card_charge("ORD1")

        assert len(recorder.requests) == 1

    async def test_the_retry_gives_up_after_the_last_delay(self) -> None:
        """Bounded: delays plus the first attempt, then the 409 surfaces."""
        recorder = Recorder(
            httpx.Response(
                409, json={"errors": [{"code": "processor_communication_error"}]}
            )
        )
        provider = MercadoPagoCardProvider(
            _http(recorder), action_retry_delays=(0.0, 0.0)
        )

        with pytest.raises(httpx.HTTPStatusError):
            await provider.capture_card_charge("ORD1")

        assert len(recorder.requests) == 3

    async def test_an_immediate_refund_422_is_retried(self) -> None:
        """Measured 7/10 right after approval; all refunded within ~5 s."""
        recorder = Recorder(
            httpx.Response(422, json={"errors": [{"code": "unprocessable_entity"}]}),
            response("card_refund_rest"),
            response("card_get_after_refund"),
        )
        provider = MercadoPagoCardProvider(
            _http(recorder), action_retry_delays=(0.0, 0.0)
        )

        charge = await provider.refund_card_charge("ORD1")

        assert charge.status is PaymentStatusEnum.REFUNDED
        assert [r.method for r in recorder.requests] == ["POST", "POST", "GET"]

    async def test_a_422_on_cancel_is_not_retried(self) -> None:
        """The refund-only allowance does not leak into other actions."""
        recorder = Recorder(
            httpx.Response(422, json={"errors": [{"code": "unprocessable_entity"}]}),
            response("card_cancel_auth"),
        )
        provider = MercadoPagoCardProvider(
            _http(recorder), action_retry_delays=(0.0, 0.0)
        )

        with pytest.raises(httpx.HTTPStatusError):
            await provider.cancel_card_charge("ORD1")

        assert len(recorder.requests) == 1

    async def test_partial_refund_addresses_the_payment(self) -> None:
        """Read, refund the `PAY…` id with an amount, read back."""
        _, approved = fixture("card_approved")
        _, refunded = fixture("card_get_after_refund")
        partial_read = {
            **refunded,
            "status": "processed",
            "status_detail": "partially_refunded",
            "transactions": {
                "payments": approved["transactions"]["payments"],
                "refunds": refunded["transactions"]["refunds"][:1],
            },
        }
        recorder = Recorder(
            httpx.Response(200, json=approved),
            response("card_refund_partial"),
            httpx.Response(200, json=partial_read),
        )
        provider = MercadoPagoCardProvider(_http(recorder))

        charge = await provider.refund_card_charge(approved["id"], amount_cents=3000)

        payment_id = approved["transactions"]["payments"][0]["id"]
        refund = recorder.requests[1]
        assert refund.url.path == f"/v1/orders/{approved['id']}/refund"
        assert _body(refund) == {
            "transactions": [{"id": payment_id, "amount": "30.00"}]
        }
        assert charge.status is PaymentStatusEnum.PAID
        assert charge.refunded_cents == 3000

    async def test_full_refund_posts_no_body(self) -> None:
        """No amount: refund what is left, then read back."""
        recorder = Recorder(
            response("card_refund_rest"), response("card_get_after_refund")
        )
        provider = MercadoPagoCardProvider(_http(recorder))

        charge = await provider.refund_card_charge("ORD1")

        assert recorder.requests[0].content in (b"", b"null")
        assert charge.status is PaymentStatusEnum.REFUNDED
        assert charge.refunded_cents == 10000

"""``OpenPixPixProvider`` driven over the wire, on bodies OpenPix really sent.

Every other adapter test in this package answers through
``StubOpenPixClient``, which returns ``CreateChargeResponse(...)`` and
``GetChargeResponse(...)`` **built in Python**. The client's
``_validate(GetChargeResponse, response.json())`` therefore never runs, and
the entire JSON-to-model layer sits outside the suite: the aliases
(``brCode``, ``globalID``, ``correlationID``), the status enum, the type of
``value``, the type of ``expiresIn``. Twelve green tests — the count
``pytest --collect-only`` reports for that module today, where issue #245
says thirteen — are compatible with a charge that cannot be read at all,
which is exactly what shipped in issues #236 and #238.

This module closes that boundary. The transport is an
``httpx.MockTransport``, so every assertion is on bytes: bytes the adapter
put on the wire, or bytes a provider put on it.

The suite is split by theme: this module holds the request and response
bodies, the read-back, the cancel and the identifier in the path;
``test_openpix_adapter_wire_status.py`` holds the raw payload, the unknown
status and the delivery value; ``test_openpix_adapter_wire_webhook.py``
holds the signed delivery. The shared wire is in ``_openpix_wire_support.py``.

None of the payloads are invented:

- ``CAPTURED_CHARGE`` is the body read off ``api.woovi-sandbox.com`` on
  2026-08-29 while reporting #238, pinned verbatim in
  ``tests/integrations/payment/openpix/test_real_payload_shapes.py`` and
  reproduced in ``vendor/openpix-evidence.md`` section 7.
- ``COMPLETED_DELIVERY`` is the ``OPENPIX:CHARGE_COMPLETED`` request-body
  example of ``vendor/openpix-openapi.json``. The document's *response*
  examples are not trustworthy — the one on ``GET /api/v1/charge`` is
  malformed — but the webhook examples are the source
  ``vendor/openpix-evidence.md`` section 7 already reads ``paidAt`` and
  ``expiresIn: integer`` from, and they are the only published bodies for a
  path that has no sandbox capture.

Two tests go further and mount a route, because a status code is a fact
about a service and not about a function: the webhook half signs the raw
bytes and lets ``make_openpix_webhook_dependency`` verify and decode them
before ``parse_webhook`` ever sees an object, and the read half puts
``get_pix_charge`` behind ``register_exception_handlers`` so the answer a
consumer receives is the thing asserted. The stub suite builds the
``OpenPixWebhookEvent`` by hand and never runs either.

Every test here was first written ``xfail(strict=True)``, naming the issue
that owned the fix: the evidence that the defect was reachable through the
class the recipe tells a consumer to use. Issues #239 through #244 closed
in v0.270.0 and the markers came off with them, which is what
``strict=True`` was for — an unexpected pass is a failure, so none of them
could be quietly left behind.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import httpx
import pytest

from tempest_fastapi_sdk.integrations.payment import (
    PaymentStatusEnum,
    PixChargeRequest,
    PixPayer,
)
from tests.integrations.payment.adapters._openpix_wire_support import (
    APP_ID,
    CAPTURED_CHARGE,
    CHARGE_PATH,
    Wire,
    provider_over,
)


class TestTheBodyThatLeavesTheProcess:
    """What ``create_pix_charge`` actually POSTs to ``/api/v1/charge``.

    The stub suite asserts on ``client.created_with``, a ``ChargePayload``
    object — so it cannot see serialization at all. Woovi does not read
    objects; it reads a body, and #236 was a defect purely of that body.
    """

    async def test_the_translation_is_visible_on_the_wire(self) -> None:
        """Cents, seconds and our reference, in OpenPix's own spelling."""
        wire = Wire({"charge": CAPTURED_CHARGE})

        await provider_over(wire).create_pix_charge(
            PixChargeRequest(
                amount_cents=1190,
                reference="order-1042",
                description="Purchase of 100 coins",
                expires_in=timedelta(hours=1),
            )
        )

        assert wire.sent.method == "POST"
        assert wire.sent.url.path == CHARGE_PATH
        assert wire.sent.headers["authorization"] == APP_ID
        assert wire.sent_body == {
            "correlationID": "order-1042",
            "value": 1190,
            "comment": "Purchase of 100 coins",
            "expiresIn": 3600,
        }

    async def test_the_create_asks_for_the_existing_charge(self) -> None:
        """A retried create asks for the first charge, not a second one.

        ``reference`` is the protocol's idempotency key. On OpenPix that is
        ``?return_existing=true``, which Woovi's specification describes as
        making the create idempotent on ``correlationID``. This pins the
        request that leaves the process; the provider's answer to a repeat
        has not been measured against the sandbox.
        """
        wire = Wire({"charge": CAPTURED_CHARGE})

        await provider_over(wire).create_pix_charge(
            PixChargeRequest(amount_cents=500, reference="order-1")
        )

        assert wire.sent.url.params.get("return_existing") == "true"

    async def test_an_array_nobody_informed_stays_off_the_wire(self) -> None:
        """#236, asserted where the consumer meets it.

        ``tests/integrations/payment/openpix/test_request_body_shape.py``
        pins this on ``OpenPixClient.create_charge``. The adapter is a
        second call site with its own ``ChargePayload`` construction, and
        the recipe points consumers at the adapter — so the guarantee has
        to hold here too, or the fix protects the wrong door.
        """
        wire = Wire({"charge": CAPTURED_CHARGE})

        await provider_over(wire).create_pix_charge(
            PixChargeRequest(amount_cents=500, reference="order-2")
        )

        assert "splits" not in wire.sent_body
        assert "additionalInfo" not in wire.sent_body

    async def test_a_field_the_caller_left_alone_is_not_sent_as_null(self) -> None:
        """A request without a description must not claim an empty one."""
        wire = Wire({"charge": CAPTURED_CHARGE})

        await provider_over(wire).create_pix_charge(
            PixChargeRequest(amount_cents=500, reference="order-3")
        )

        assert wire.sent_body == {"correlationID": "order-3", "value": 500}

    async def test_a_payer_without_a_name_is_not_sent(self) -> None:
        """OpenPix requires ``name`` in all three ``oneOf`` variants."""
        wire = Wire({"charge": CAPTURED_CHARGE})

        await provider_over(wire).create_pix_charge(
            PixChargeRequest(
                amount_cents=100,
                reference="order-4",
                payer=PixPayer(tax_id="12345678909"),
            )
        )

        assert "customer" not in wire.sent_body

    async def test_a_full_payer_reaches_the_customer_block(self) -> None:
        """The keys are OpenPix's, not ours: ``taxID``, not ``tax_id``."""
        wire = Wire({"charge": CAPTURED_CHARGE})

        await provider_over(wire).create_pix_charge(
            PixChargeRequest(
                amount_cents=100,
                reference="order-5",
                payer=PixPayer(
                    name="Maria Souza",
                    tax_id="12345678909",
                    email="maria@example.com",
                ),
            )
        )

        assert wire.sent_body["customer"] == {
            "name": "Maria Souza",
            "email": "maria@example.com",
            "taxID": "12345678909",
        }

    async def test_a_payer_known_only_by_name_is_not_sent(self) -> None:
        """The case between the two the stub suite covers.

        ``CustomerPayload.oneOf`` requires ``name`` together with one of
        ``taxID`` / ``email`` / ``phone``. A payer with a name and nothing
        else satisfies none of the three, and the merged model the codegen
        emits does not enforce ``oneOf`` — so the block goes out as
        ``{"name": "Maria Souza"}``, which the document says is invalid.
        Omitting it is the resolution #240 proposes: the charge is still
        openable, only unidentified.
        """
        wire = Wire({"charge": CAPTURED_CHARGE})

        await provider_over(wire).create_pix_charge(
            PixChargeRequest(
                amount_cents=100,
                reference="order-6",
                payer=PixPayer(name="Maria Souza"),
            )
        )

        assert "customer" not in wire.sent_body


class TestTheBodyOpenPixReturns:
    """The half no adapter test reached: ``response.json()`` into a charge."""

    async def test_the_captured_charge_becomes_a_canonical_charge(self) -> None:
        """#238 end to end, through the class the recipe names.

        ``expiresIn`` is the field that shipped broken: the document types
        it ``string`` on ``Charge`` and the API answers ``3600``, so every
        charge read raised ``ValidationError`` until the overlay corrected
        it. Reading it here means the whole body went through
        ``_validate`` — which is the one thing thirteen stubbed tests could
        not show.
        """
        wire = Wire({"charge": CAPTURED_CHARGE})

        charge = await provider_over(wire).create_pix_charge(
            PixChargeRequest(amount_cents=1190, reference="order-1042")
        )

        assert charge.provider == "openpix"
        assert charge.amount_cents == 1190
        assert isinstance(charge.amount_cents, int)
        assert charge.status is PaymentStatusEnum.PENDING
        assert charge.provider_status == "ACTIVE"
        assert charge.br_code == "00020101021226980014br.gov.bcb.pix"
        assert charge.expires_at == datetime(2026, 8, 29, 15, 17, 16, 60000, tzinfo=UTC)

    async def test_the_identifier_answers_when_there_is_no_global_id(self) -> None:
        """The captured body carries no ``globalID``, and still addresses.

        A charge whose ``provider_charge_id`` were empty could never be
        read back or cancelled, so the fallback chain is load-bearing —
        and it runs on aliases only a real body exercises.
        """
        wire = Wire({"charge": CAPTURED_CHARGE})

        charge = await provider_over(wire).get_pix_charge("order-1042")

        assert charge.provider_charge_id == "5400e12faa5b4dd2a1b7f7f0e0a3a0c1"
        assert charge.reference == "f2dc576d-a6db-4677-9cb7-4de54964cc87"

    async def test_the_global_id_wins_when_the_body_carries_one(self) -> None:
        """``globalID`` is typed ``Any`` in the document, so it needs a body."""
        body = {**CAPTURED_CHARGE, "globalID": "Q2hhcmdlOjY4ZDQwOTQz"}
        wire = Wire({"charge": body})

        charge = await provider_over(wire).get_pix_charge("order-1042")

        assert charge.provider_charge_id == "Q2hhcmdlOjY4ZDQwOTQz"

    async def test_the_top_level_brcode_is_read_off_the_wire(self) -> None:
        """OpenPix repeats ``brCode`` beside the charge; both are aliases."""
        body = {**CAPTURED_CHARGE}
        del body["brCode"]
        wire = Wire(
            {
                "charge": body,
                "correlationID": "order-1042",
                "brCode": "00020101021226980014br.gov.bcb.pix-TOP",
            }
        )

        charge = await provider_over(wire).create_pix_charge(
            PixChargeRequest(amount_cents=1190, reference="order-1042")
        )

        assert charge.br_code == "00020101021226980014br.gov.bcb.pix-TOP"

    async def test_a_2xx_carrying_no_charge_is_refused(self) -> None:
        """A body without ``charge`` is refused where it arrives."""
        wire = Wire({"correlationID": "order-7"})

        with pytest.raises(ValueError, match="no charge body"):
            await provider_over(wire).create_pix_charge(
                PixChargeRequest(amount_cents=500, reference="order-7")
            )

    async def test_the_provider_rejection_reaches_the_caller(self) -> None:
        """Woovi's own 400 text, and the exception a service must catch.

        This is the body Woovi answered while #236 was open. A rejected
        charge has to raise: a ``PixCharge`` with empty fields would be a
        charge a payer can never pay.
        """
        wire = Wire(
            {"error": "O array de split precisa ter ao menos um item"},
            status=400,
        )

        with pytest.raises(httpx.HTTPStatusError) as caught:
            await provider_over(wire).create_pix_charge(
                PixChargeRequest(amount_cents=1190, reference="order-8")
            )

        assert caught.value.response.status_code == 400


class TestReadingAChargeBack:
    """``get_pix_charge`` addresses a route and reads a real body."""

    async def test_the_id_addresses_the_charge_route(self) -> None:
        """The identifier is a path segment, not a query parameter."""
        wire = Wire({"charge": CAPTURED_CHARGE})

        await provider_over(wire).get_pix_charge("5400e12faa5b4dd2a1b7f7f0e0a3a0c1")

        assert wire.sent.method == "GET"
        assert wire.sent.url.path == (f"{CHARGE_PATH}/5400e12faa5b4dd2a1b7f7f0e0a3a0c1")
        assert not wire.sent.url.params

    async def test_a_completed_charge_reads_as_paid(self) -> None:
        """The state a service branches on, taken from a real status string."""
        body = {**CAPTURED_CHARGE, "status": "COMPLETED"}
        wire = Wire({"charge": body})

        charge = await provider_over(wire).get_pix_charge("ch_1")

        assert charge.status is PaymentStatusEnum.PAID
        assert charge.provider_status == "COMPLETED"

    async def test_an_expired_charge_reads_as_expired(self) -> None:
        """The third and last state the generated enum declares."""
        body = {**CAPTURED_CHARGE, "status": "EXPIRED"}
        wire = Wire({"charge": body})

        charge = await provider_over(wire).get_pix_charge("ch_1")

        assert charge.status is PaymentStatusEnum.EXPIRED

    async def test_an_answer_without_a_charge_is_refused(self) -> None:
        """``{}`` validates into a ``GetChargeResponse`` with no charge."""
        wire = Wire({})

        with pytest.raises(ValueError, match="no charge"):
            await provider_over(wire).get_pix_charge("ch_1")


class TestCancellingACharge:
    """``cancel_pix_charge`` issues a ``DELETE`` and reports two fields."""

    async def test_the_delete_reaches_the_charge_route(self) -> None:
        """The method matters: a wrong verb here leaves money collectable."""
        wire = Wire({"status": "OK", "id": "ch_global_1"})

        charge = await provider_over(wire).cancel_pix_charge("ch_global_1")

        assert wire.sent.method == "DELETE"
        assert wire.sent.url.path == f"{CHARGE_PATH}/ch_global_1"
        assert charge.status is PaymentStatusEnum.CANCELLED
        assert charge.provider_charge_id == "ch_global_1"
        assert charge.provider_status == "OK"
        assert charge.raw == {"status": "OK", "id": "ch_global_1"}

    async def test_the_answer_carries_no_amount_and_none_is_invented(self) -> None:
        """The route answers two fields; the contract does not guess more."""
        wire = Wire({"status": "OK", "id": "ch_global_1"})

        charge = await provider_over(wire).cancel_pix_charge("ch_global_1")

        assert charge.amount_cents == 0
        assert charge.br_code is None
        assert charge.expires_at is None
        assert len(wire.requests) == 1


class TestTheIdentifierReachesThePathIntact:
    """The ``correlationID`` a consumer chose, arriving where it was sent.

    ``PixChargeRequest.reference`` validates only ``min_length=1``, and
    OpenPix accepts either its own id or the ``correlationID`` on these
    routes — so the identifier in the path is a string the consumer picked.
    Every identifier in the stub suite is ASCII-safe, so nothing measured
    what a reserved character does.
    """

    @staticmethod
    def path_segment(wire: Wire) -> str:
        """Return the charge segment exactly as it went on the wire.

        Args:
            wire (Wire): The handler that recorded the request.

        Returns:
            str: The last path segment of ``raw_path``, still encoded.
            ``httpx.URL.path`` percent-*decodes*, which hides the whole
            defect: a segment that arrived as two segments reads back as
            the original string.
        """
        raw = wire.sent.url.raw_path.decode()
        return raw.removeprefix(f"{CHARGE_PATH}/")

    async def test_an_ascii_safe_identifier_is_unchanged(self) -> None:
        """The common case, pinned so the escaping fix cannot over-reach."""
        wire = Wire({"charge": CAPTURED_CHARGE})

        await provider_over(wire).get_pix_charge("order-1042")

        assert self.path_segment(wire) == "order-1042"

    async def test_a_space_is_encoded_by_the_http_client(self) -> None:
        """Not every character is a problem; httpx already handles this one."""
        wire = Wire({"charge": CAPTURED_CHARGE})

        await provider_over(wire).get_pix_charge("pedido 42")

        assert self.path_segment(wire) == "pedido%2042"

    @pytest.mark.parametrize("identifier", ["order#42", "order/1042", "50%off", "a?b"])
    async def test_a_reserved_character_still_addresses_the_same_charge(
        self, identifier: str
    ) -> None:
        """The read that used to silently answer about another charge.

        Until v0.270.0 ``client.py`` built ``f"/api/v1/charge/{id}"``, so a
        reserved character kept its URL meaning: ``#`` started a fragment
        the client drops (``order#42`` became a request about ``order``),
        ``/`` added a path segment, ``?`` started the query, and ``%``
        opened an escape that was never closed. The generated client's own
        docstring pushed the encoding onto the caller; the adapter is the
        layer the recipe names and it repeated no such warning.

        The emitter now interpolates every path parameter through
        ``_path_param``, so the assertion is ``quote(identifier, safe="")``
        — the only rendering that survives a round trip for all four.

        Args:
            identifier (str): A charge id carrying one reserved character.
        """
        wire = Wire({"charge": CAPTURED_CHARGE})

        await provider_over(wire).get_pix_charge(identifier)

        assert self.path_segment(wire) == quote(identifier, safe="")

    async def test_a_cancellation_never_deletes_a_different_charge(self) -> None:
        """The worst reading of #242, kept as its own test.

        A misaddressed ``GET`` answers about the wrong charge; a
        misaddressed ``DELETE`` **withdraws** one. ``order#42`` and
        ``order`` are both identifiers a consumer can legitimately have
        issued, so this was reachable without anything malicious.
        """
        wire = Wire({"status": "OK", "id": "order#42"})

        await provider_over(wire).cancel_pix_charge("order#42")

        assert self.path_segment(wire) != "order"

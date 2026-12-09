"""``OpenPixPixProvider`` over the wire: raw payloads, unknown statuses, values.

Split from :mod:`tests.integrations.payment.adapters.test_openpix_adapter_wire`,
whose docstring describes the suite; the shared wire lives in
:mod:`tests.integrations.payment.adapters._openpix_wire_support`.
"""

from __future__ import annotations

import httpx
import pytest

from tempest_fastapi_sdk.integrations.payment import PaymentStatusEnum
from tests.integrations.payment.adapters._openpix_wire_support import (
    CAPTURED_CHARGE,
    Wire,
    charge_read_app,
    delivery_event,
    offline_provider,
    provider_over,
)


class TestRawHasOneSpelling:
    """``PixCharge.raw``, which the recipe teaches consumers to read.

    ``docs/recipes/pix-protocol.md`` shows ``charge.raw.get("paymentLinkUrl")``
    as the way to reach a field the contract does not model. Until v0.270.0
    whether that worked depended on which path produced the charge, and
    nothing asserted it on the API path before this module.
    """

    async def test_the_api_path_writes_the_wire_spelling(self) -> None:
        """The exact call the recipe publishes, on a charge read by API.

        ``_to_pix_charge`` used to call ``model_dump(mode="json")`` without
        ``by_alias=True``. Every declared field therefore landed under its
        Python name while every field the specification does not declare
        kept the wire name — so ``raw`` was a mixture, and the one spelling
        a consumer can predict from OpenPix's documentation was the one
        missing. It now dumps ``by_alias=True``.
        """
        body = {**CAPTURED_CHARGE, "paymentLinkUrl": "https://openpix.com/pl_1"}
        wire = Wire({"charge": body})

        charge = await provider_over(wire).get_pix_charge("ch_1")

        assert charge.raw.get("paymentLinkUrl") == "https://openpix.com/pl_1"
        assert "payment_link_url" not in charge.raw

    async def test_a_field_the_specification_omits_survives_validation(self) -> None:
        """The response models are ``extra="allow"``, and it shows here.

        Worth pinning because the adapter's own docstring used to say the
        opposite — that the API path's ``raw`` was the payload *after*
        validation dropped everything undeclared. ``paidAt`` is undeclared
        on ``Charge`` and reaches ``raw`` intact; the docstring was
        corrected in v0.270.0.
        """
        body = {**CAPTURED_CHARGE, "paidAt": "2026-08-29T15:20:00.000Z"}
        wire = Wire({"charge": body})

        charge = await provider_over(wire).get_pix_charge("ch_1")

        assert charge.raw["paidAt"] == "2026-08-29T15:20:00.000Z"

    async def test_paid_at_stays_empty_on_the_api_path(self) -> None:
        """The behaviour is right even where the stated reason is not.

        ``_to_pix_charge`` never reads ``paidAt``, so the typed field is
        empty on a charge read from the API even though the value survived
        into ``raw``. Pinned as the current contract: a service that needs
        the settlement instant reads it from the delivery.
        """
        body = {**CAPTURED_CHARGE, "paidAt": "2026-08-29T15:20:00.000Z"}
        wire = Wire({"charge": body})

        charge = await provider_over(wire).get_pix_charge("ch_1")

        assert charge.paid_at is None


class TestAStatusTheGeneratedEnumDoesNotKnow:
    """One status the enum lacks, on both paths.

    The document declares an enum of three values on ``Charge.status`` and
    leaves ``WebhookCharge.status`` an unconstrained ``string`` — the same
    charge object, two different commitments — so by the source the SDK
    vendors a fourth state is legitimate. Until v0.270.0 the two paths
    answered opposite things and neither was true: the API refused the read
    (a ``500``), the delivery reported ``PENDING``. Both now answer
    :attr:`PaymentStatusEnum.UNKNOWN` and keep the provider's word.
    """

    async def test_the_api_path_does_not_lose_the_provider_value(self) -> None:
        """The value OpenPix sent has to survive somewhere.

        Until v0.270.0 a bare ``pydantic.ValidationError`` escaped
        ``get_pix_charge`` and the app answered ``500
        INTERNAL_SERVER_ERROR``, which told nobody which state arrived.
        #241 settled on the permissive read: the charge comes back and
        ``provider_status`` keeps the provider's own word.
        """
        body = {**CAPTURED_CHARGE, "status": "CANCELLED"}
        wire = Wire({"charge": body})

        charge = await provider_over(wire).get_pix_charge("ch_1")

        assert charge.provider_status == "CANCELLED"

    async def test_the_route_a_service_mounts_does_not_answer_500(self) -> None:
        """The failure mode reproduced where a consumer meets it.

        Reading the charge inside a route with the SDK's own handlers
        installed answered, until v0.270.0::

            500 {"detail":"Internal server error",
                 "code":"INTERNAL_SERVER_ERROR","details":{}}

        The value OpenPix sent was nowhere in it — so a support ticket for
        a state the SDK had not seen before started with no information at
        all. The permissive read #241 settled on answers ``200`` carrying
        ``provider_status``.
        """
        body = {**CAPTURED_CHARGE, "status": "CANCELLED"}
        app = charge_read_app(Wire({"charge": body}))
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://service"
        ) as client:
            response = await client.get("/charges/ch_1")

        assert response.status_code != 500
        assert "CANCELLED" in response.text

    def test_the_delivery_path_does_not_call_an_unknown_status_pending(
        self,
    ) -> None:
        """The silent half, which is the dangerous one.

        The API path at least fails loudly. Here the delivery is accepted,
        ``provider_status`` keeps ``"CANCELLED"``, and ``status`` reads
        ``PENDING`` — a charge reported as awaiting payment that the
        provider just said is not. ``EVENT_MAP`` already answers "I do not
        know" for an unmapped event name; this asserts only that the status
        stops claiming ``PENDING``, whichever value #241 chooses instead.
        """
        event = delivery_event({"status": "CANCELLED", "value": 1990})

        parsed = offline_provider().parse_webhook(event)

        assert parsed.charge is not None
        assert parsed.charge.provider_status == "CANCELLED"
        assert parsed.charge.status is not PaymentStatusEnum.PENDING


class TestTheDeliveryValueIsNotSilentlyZero:
    """``value`` in a delivery, which is what a service credits on.

    ``_from_webhook_payload`` guards ``to_cents`` with
    ``isinstance(value, (int, float))``, a narrower test than the function
    it protects: ``to_cents`` accepts ``str`` on purpose, because its
    documented input is a raw payload. The guard hides from it exactly the
    case it knows how to handle.
    """

    def test_an_integer_value_is_read_as_cents(self) -> None:
        """The path that works, so the failing ones are not about plumbing."""
        event = delivery_event({"status": "COMPLETED", "value": 1990})

        parsed = offline_provider().parse_webhook(event)

        assert parsed.charge is not None
        assert parsed.charge.amount_cents == 1990

    def test_a_numeric_string_value_is_read_as_cents(self) -> None:
        """A settled charge credited as nothing.

        ``to_cents("1990")`` answers ``1990``; the ``isinstance`` guard
        never lets it try. The provider's own document types ``value`` as
        ``string`` on two schemas, so a string here is not hypothetical —
        and JSON has no way to signal which one a delivery will use.
        """
        event = delivery_event({"status": "COMPLETED", "value": "1990"})

        parsed = offline_provider().parse_webhook(event)

        assert parsed.charge is not None
        assert parsed.charge.amount_cents == 1990

    @pytest.mark.parametrize("value", [None, "abc", ""])
    def test_a_value_that_cannot_be_read_is_not_reported_as_zero(
        self, value: object
    ) -> None:
        """Zero is the wrong answer to a value nothing could read.

        ``PixCharge.amount_cents`` is a required ``int``, so there is no
        empty value to fall back to — refusing is the only resolution that
        does not put a plausible number on a settled charge. Contrast the
        fractional and negative cases, which already raise: ``to_cents``
        knows how to refuse, and only the guard stops it being asked.

        Args:
            value (object): A ``value`` no reading turns into cents.
        """
        event = delivery_event({"status": "COMPLETED", "value": value})

        with pytest.raises(ValueError):
            offline_provider().parse_webhook(event)

    def test_a_fractional_value_already_raises(self) -> None:
        """The asymmetry #239 is about, pinned on the side that is right."""
        event = delivery_event({"status": "COMPLETED", "value": 19.9})

        with pytest.raises(ValueError, match="whole number of cents"):
            offline_provider().parse_webhook(event)

    def test_a_negative_value_already_raises(self) -> None:
        """Same guard, other direction, same conclusion."""
        event = delivery_event({"status": "COMPLETED", "value": -1})

        with pytest.raises(ValueError, match="cannot be negative"):
            offline_provider().parse_webhook(event)

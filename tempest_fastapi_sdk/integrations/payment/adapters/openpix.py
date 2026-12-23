"""OpenPix mapped into the canonical Pix contract.

Everything provider-specific about OpenPix that the contract hides is
decided here: cents already being cents, the three charge states, the QR
code arriving as a URL rather than Base64, and the cancellation that
answers with two fields instead of a charge.
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
from datetime import datetime
from typing import Any, Final

import httpx

from tempest_fastapi_sdk.exceptions.payment import (
    PixRefundExceedsBalanceException,
    PixRefundReferenceConflictException,
)
from tempest_fastapi_sdk.exceptions.wallet import PayoutRejectedException
from tempest_fastapi_sdk.integrations.payment.base import (
    PaymentStatusEnum,
    PayoutRequest,
    PayoutResult,
    PayoutStatusEnum,
    PixCharge,
    PixChargeRequest,
    PixEventTypeEnum,
    PixPaymentEvent,
    PixRefund,
    PixRefundStatusEnum,
    _refund_reference,
)
from tempest_fastapi_sdk.integrations.payment.openpix import (
    ChargePayload,
    ChargeRefundPayload,
    ChargeStatus,
    CreatePaymentBodyPixKey,
    CustomerPayload,
    OpenPixClient,
    OpenPixEventEnum,
    OpenPixWebhookEvent,
    PaymentCreatePayloadPixKeyDestinationAliasType,
    PaymentCreatePayloadPixKeyType,
    to_cents,
)
from tempest_fastapi_sdk.utils.http_client import HTTPClient

PROVIDER_NAME: Final[str] = "openpix"
"""Value written into :attr:`PixCharge.provider` by this adapter."""

STATUS_MAP: Final[dict[ChargeStatus, PaymentStatusEnum]] = {
    ChargeStatus.ACTIVE: PaymentStatusEnum.PENDING,
    ChargeStatus.COMPLETED: PaymentStatusEnum.PAID,
    ChargeStatus.EXPIRED: PaymentStatusEnum.EXPIRED,
}
"""Every value of OpenPix's ``ChargeStatus``, mapped to the canonical one.

Exhaustive by construction and kept that way by
``tests/integrations/payment/test_contract.py``, which walks the generated
enum and fails on any member missing here.

What that guard cannot cover is the opposite direction: a state the
*provider* reports and the generated enum does not have. It happens —
the document declares three values on ``Charge.status`` and leaves
``WebhookCharge.status`` an unconstrained string, so OpenPix has not
committed to the list on the path it validates. Both readers below treat a
value missing from this map as :attr:`PaymentStatusEnum.UNKNOWN`, keeping the
provider's own string in ``provider_status``. Falling through to
``PENDING`` would report a charge as awaiting payment on the strength of
not recognizing it.
"""

EVENT_MAP: Final[dict[OpenPixEventEnum, PixEventTypeEnum]] = {
    OpenPixEventEnum.CHARGE_CREATED: PixEventTypeEnum.CHARGE_CREATED,
    OpenPixEventEnum.CHARGE_COMPLETED: PixEventTypeEnum.CHARGE_PAID,
    OpenPixEventEnum.CHARGE_COMPLETED_NOT_SAME_CUSTOMER_PAYER: (
        PixEventTypeEnum.CHARGE_PAID
    ),
    OpenPixEventEnum.CHARGE_EXPIRED: PixEventTypeEnum.CHARGE_EXPIRED,
    OpenPixEventEnum.TRANSACTION_REFUND_RECEIVED: PixEventTypeEnum.CHARGE_REFUNDED,
    OpenPixEventEnum.PIX_TRANSACTION_REFUND_RECEIVED_CONFIRMED: (
        PixEventTypeEnum.CHARGE_REFUNDED
    ),
    OpenPixEventEnum.PIX_TRANSACTION_REFUND_SENT_CONFIRMED: (
        PixEventTypeEnum.CHARGE_REFUNDED
    ),
}
"""OpenPix event names that carry a canonical meaning.

Deliberately partial. OpenPix ships 27 event names covering disputes,
account registration, movements and Pix Automático; only the ones that
describe a charge's lifecycle map here, and everything else becomes
:attr:`PixEventTypeEnum.UNKNOWN` with the original name preserved. Mapping an
account-registration event onto a charge event would be worse than not
mapping it.

``CHARGE_COMPLETED_NOT_SAME_CUSTOMER_PAYER`` is settlement too: the money
arrived, by someone other than the registered customer. Treating it as
anything but paid would leave a settled charge open.
"""


REFUND_STATUS_MAP: Final[dict[str, PixRefundStatusEnum]] = {
    "IN_PROCESSING": PixRefundStatusEnum.PENDING,
    "CONFIRMED": PixRefundStatusEnum.COMPLETED,
    "REJECTED": PixRefundStatusEnum.FAILED,
}
"""Every value of OpenPix's ``ChargeRefundStatus``, mapped to the canonical one.

Keyed by the wire string; ``tests/integrations/payment/test_contract.py``
walks the generated enum and fails on a member missing here.
"""


def _parse_datetime(value: object) -> datetime | None:
    """Read an ISO 8601 timestamp that OpenPix types as a bare string.

    Args:
        value (object): The field as the generated model produced it.

    Returns:
        datetime | None: The parsed timestamp, or ``None`` when the field
        is absent or does not parse. A malformed date is not worth raising
        over here — the charge is still a charge, and refusing it would
        turn a cosmetic field into a failed payment.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _to_status(raw: object) -> PaymentStatusEnum:
    """Read OpenPix's status string into the canonical state.

    Args:
        raw (object): The ``status`` field, from the generated model or
            straight off a webhook body. Typed ``object`` because since
            the v0.270.0 overlay ``Charge.status`` is a plain ``str``: the
            document's three-value ``enum`` is not honoured by the API,
            and a closed enum on a *response* turns an unrecognized state
            into a refused read.

    Returns:
        PaymentStatusEnum: The mapped state, or :attr:`PaymentStatusEnum.UNKNOWN`
        for anything :data:`STATUS_MAP` does not name. The provider's own
        string is kept by the caller in ``provider_status``, so nothing is
        lost by not recognizing it.
    """
    if not isinstance(raw, str) or not raw:
        return PaymentStatusEnum.UNKNOWN
    try:
        return STATUS_MAP[ChargeStatus(raw)]
    except (KeyError, ValueError):
        return PaymentStatusEnum.UNKNOWN


def _webhook_cents(payload: dict[str, Any], value: Any) -> int:
    """Read a webhook charge's ``value`` into cents, or refuse the delivery.

    Args:
        payload (dict[str, Any]): The ``charge`` object, for the error
            message — a rejected delivery is worth naming the charge it
            was about.
        value (Any): The ``value`` field exactly as JSON parsed it.

    Returns:
        int: The amount in cents.

    The message keeps ``to_cents``'s own reason verbatim. "Not a whole
    number of cents" and "cannot be negative" are different mistakes with
    different fixes, and a wrapper that replaces both with one sentence
    tells an operator only that something was wrong.

    Raises:
        ValueError: If the value cannot be read as a whole, non-negative
            number of cents. The guard here used to be
            ``isinstance(value, (int, float))`` with ``else 0`` — narrower
            than :func:`to_cents`, which accepts ``str`` on purpose
            because its documented input is a raw payload. The document
            types ``value`` as a string in two schemas, so ``"1990"`` is a
            body OpenPix can legitimately send, and it arrived as a charge
            *paid for nothing*: no exception, no log, and a divergence
            that surfaces at reconciliation rather than at the call.
            Zero is a number a service credits; "unreadable" is not zero.

    A ``value`` the delivery omits is refused with the rest rather than
    read as ``0``: every example body in the vendored document that
    carries a ``charge`` object carries the field too — 10 of 10,
    measured — so its absence is not a shape the provider documents.

    Refusing makes the webhook route answer non-2xx, which OpenPix
    retries. That is the point: a delivery this SDK cannot read is worth
    retrying, and is not worth booking as a settlement of nothing.
    """
    try:
        return to_cents(value)
    except (ValueError, TypeError) as error:
        reference = payload.get("correlationID") or payload.get("identifier")
        raise ValueError(
            f"OpenPix delivered a charge whose value cannot be read as cents: "
            f"{value!r} (correlationID={reference!r}) — {error}"
        ) from error


def _paid_short(charge: dict[str, Any], delivery: dict[str, Any], due: int) -> bool:
    """Tell whether a delivery's Pix is worth less than the charge asked for.

    Args:
        charge (dict[str, Any]): The delivery's ``charge`` object.
        delivery (dict[str, Any]): The whole delivery, which carries the
            ``pix`` object next to ``charge``.
        due (int): The charge's ``value`` in cents, used when the charge has
            no readable ``valueWithDiscount``.

    Returns:
        bool: ``True`` when ``pix.value`` is below what was due, or cannot be
        read as cents — nothing then says the charge was covered. What was
        due is ``valueWithDiscount`` when present: compared with ``value``,
        a discounted charge paid in full would read as paid short. A
        delivery without ``pix.value`` says neither, and is ``False``. In
        every example of the vendored specification that carries both,
        ``pix.value`` equals ``valueWithDiscount``.
    """
    pix = delivery.get("pix")
    paid = pix.get("value") if isinstance(pix, dict) else None
    if paid is None:
        return False
    with_discount = charge.get("valueWithDiscount")
    if with_discount is not None and not isinstance(with_discount, bool):
        with contextlib.suppress(ValueError, TypeError):
            due = to_cents(with_discount)
    if isinstance(paid, bool):
        return True
    try:
        return to_cents(paid) < due
    except (ValueError, TypeError):
        return True


def _as_optional_str(value: object) -> str | None:
    """Narrow a field the specification types as ``Any`` to a string.

    Args:
        value (object): The field as the generated model produced it.
            OpenPix's specification types ``qrCodeImage``, ``globalID`` and
            ``transactionID`` as untyped, so the generated model carries
            ``Any``.

    Returns:
        str | None: The value when it is a non-empty string, else ``None``.
    """
    return value if isinstance(value, str) and value else None


def _single_attempt(client: OpenPixClient) -> OpenPixClient:
    """Return a client whose requests are sent once, never retried.

    The copy shares the transport's connection pool, headers and circuit
    breaker; only :attr:`HTTPClient.retry_policy` differs. A client that
    already sends once, or one not built over an ``HTTPClient`` (a test
    double), is returned as it is.

    Args:
        client (OpenPixClient): The provider's client.

    Returns:
        OpenPixClient: A client over a single-attempt copy of the transport,
        or ``client`` itself.
    """
    transport: object = getattr(client, "_client", None)
    if (
        not isinstance(transport, HTTPClient)
        or transport.retry_policy.max_attempts == 1
    ):
        return client
    single: HTTPClient = copy.copy(transport)
    single.retry_policy = dataclasses.replace(transport.retry_policy, max_attempts=1)
    return OpenPixClient(single)


class OpenPixPixProvider:
    """OpenPix as a :class:`~...payment.base.PixProvider`.

    Satisfies the protocol structurally — nothing is inherited, matching how
    every other provider seam in the SDK works.

    Attributes:
        provider_name (str): Always ``"openpix"``.
    """

    provider_name: str = PROVIDER_NAME

    def __init__(self, client: OpenPixClient) -> None:
        """Wrap an already-configured OpenPix client.

        Args:
            client (OpenPixClient): The generated client, built over an
                ``HTTPClient`` that already carries the AppID in
                ``Authorization`` and points at the right environment.


        The refund ``POST`` never goes through the transport's retries: see
        :meth:`refund_pix_charge`.
        """
        self._client: OpenPixClient = client
        self._refund_client: OpenPixClient = _single_attempt(client)

    async def create_pix_charge(self, request: PixChargeRequest) -> PixCharge:
        """Create a charge at OpenPix.

        ``amount_cents`` goes across unchanged: OpenPix states ``value`` in
        cents already, and since v0.259.0 the generated model types it as
        ``int``. The response still goes back through ``to_cents``, which
        now narrows nothing and validates everything — a value that is
        negative or not whole means the assumption about the field is
        wrong, and that is worth an error rather than a plausible number.

        ``expires_in`` is sent in seconds, truncated to a whole one: the
        field is an integer count, and ``timedelta.total_seconds()``
        answers a ``float``. OpenPix refuses anything under five minutes
        with a 400; that floor is not re-checked here, because duplicating
        a provider's validation is how the copy drifts from the original.

        The create is idempotent on ``reference``: it goes out with
        ``?return_existing=true``, so a retry after a timeout — when the
        first request may have landed — answers the charge that already
        exists for that ``correlationID``, as Woovi's specification
        describes the parameter (not measured against the sandbox). That
        is the same guarantee the Mercado Pago adapter gives through
        ``X-Idempotency-Key``, and the one the protocol documents for
        :attr:`PixChargeRequest.reference`.

        Args:
            request (PixChargeRequest): What to charge, and for whom.

        Returns:
            PixCharge: The created charge, carrying the copy-and-paste code.

        Raises:
            httpx.HTTPStatusError: For any non-2xx answer from OpenPix.
            ValueError: If OpenPix answers 2xx without a charge body, which
                would otherwise surface later as an attribute error far
                from the call that caused it.
        """
        payload = ChargePayload(
            value=request.amount_cents,
            correlation_id=request.reference,
            comment=request.description,
            expires_in=(
                int(request.expires_in.total_seconds())
                if request.expires_in is not None
                else None
            ),
            customer=self._customer(request),
        )
        response = await self._client.create_charge(body=payload, return_existing=True)
        if response.charge is None:
            raise ValueError("OpenPix accepted the charge but returned no charge body.")
        charge = self._to_pix_charge(response.charge)
        if charge.br_code is None and response.br_code is not None:
            return charge.model_copy(update={"br_code": response.br_code})
        return charge

    async def get_pix_charge(self, charge_id: str) -> PixCharge:
        """Read a charge back from OpenPix.

        Args:
            charge_id (str): The charge's identifier. OpenPix accepts its
                own id or the ``correlationID`` on this route, so either
                works.

        Returns:
            PixCharge: The charge as OpenPix currently reports it.

        Raises:
            httpx.HTTPStatusError: For any non-2xx answer from OpenPix.
            ValueError: If the answer carries no charge body.
        """
        response = await self._client.get_charge(charge_id)
        if response.charge is None:
            raise ValueError(f"OpenPix returned no charge for {charge_id!r}.")
        return self._to_pix_charge(response.charge)

    async def cancel_pix_charge(self, charge_id: str) -> PixCharge:
        """Withdraw an unpaid charge.

        OpenPix answers this route with ``{"status": ..., "id": ...}`` and
        nothing else — no amount, no code, no timestamps. The charge that
        comes back therefore has those fields empty rather than refetched:
        a second round-trip the caller did not ask for would hide latency
        and could fail on its own after the cancellation already happened.

        Args:
            charge_id (str): The charge's identifier.

        Returns:
            PixCharge: The cancelled charge, with only what OpenPix
            reported plus the amount the caller cannot recover from this
            call, which is ``0``.

        Raises:
            httpx.HTTPStatusError: For any non-2xx answer from OpenPix.
        """
        response = await self._client.delete_charge(charge_id)
        return PixCharge(
            provider=PROVIDER_NAME,
            provider_charge_id=response.id or charge_id,
            reference="",
            amount_cents=0,
            status=PaymentStatusEnum.CANCELLED,
            provider_status=response.status or "",
            raw=response.model_dump(mode="json"),
        )

    async def refund_pix_charge(
        self,
        charge_id: str,
        amount_cents: int | None = None,
        *,
        refund_reference: str,
    ) -> PixRefund:
        """Refund a paid charge, idempotently on ``refund_reference``.

        OpenPix keys a charge refund by a ``correlationID`` of the caller's
        and lists the charge's refunds with it
        (``GET /api/v1/charge/{id}/refund``), so idempotency is checked here
        rather than trusted to the provider: the charge's refunds are read
        first, and a refund already carrying ``refund_reference`` is
        answered as it is, without a second ``POST``. Whether OpenPix itself
        refuses a repeated refund ``correlationID`` is not documented in its
        specification and was not measured; what is guaranteed is the read
        before the write, and the read after a failed write: when the
        ``POST`` raises, the refunds are read again and a refund carrying
        the reference is answered instead of the error — the answer was
        lost, not the refund. Two calls racing on the same reference can
        still both reach the ``POST``; the recipe serializes per reference.

        The ``POST`` itself is sent exactly once. ``HTTPClient`` retries every
        method on a read timeout and on 429/5xx, so with the default policy a
        refund whose answer was lost reached OpenPix three times with the same
        body before the read-back ran, and the read-back then answered success
        over the duplicates. The write therefore goes through a copy of the
        transport with ``max_attempts=1`` (same connection pool, same circuit
        breaker); the reads keep the transport's retries, and the read after
        the failed write is what recovers a lost answer.

        The charge is read first because the refund route is addressed by
        the charge's ``correlationID`` (the route's ``id`` parameter, per
        the specification) while :attr:`PixCharge.provider_charge_id` is
        OpenPix's own id. The amount always goes out explicit — what is
        left, for a full refund — so a retry carries the same body.

        Args:
            charge_id (str): :attr:`PixCharge.provider_charge_id`.
            amount_cents (int | None): How much to refund; ``None`` refunds
                what is left.
            refund_reference (str): The refund's ``correlationID``. Stripped
                before anything else, so ``" ticket-7 "`` and ``"ticket-7"``
                find the same refund.

        Returns:
            PixRefund: The refund — the existing one when the reference was
            already used on this charge.

        Raises:
            PixRefundExceedsBalanceException: When the charge has less left
                than asked, counting every refund not ``REJECTED``.
            PixRefundReferenceConflictException: When the reference names an
                existing refund of another amount.
            httpx.HTTPStatusError: For any non-2xx answer from OpenPix.
            ValueError: If ``refund_reference`` is blank or ``amount_cents``
                is not positive (both before any request), or the charge
                cannot be read.
        """
        refund_reference = _refund_reference(refund_reference)
        if amount_cents is not None and amount_cents <= 0:
            raise ValueError(f"amount_cents must be positive: {amount_cents!r}")
        response = await self._client.get_charge(charge_id)
        charge = response.charge
        if charge is None or not charge.correlation_id:
            raise ValueError(f"OpenPix returned no charge for {charge_id!r}.")
        correlation_id = charge.correlation_id
        total = to_cents(charge.value) if charge.value else 0
        refunds = await self._refunds(correlation_id)
        existing = self._find_refund(charge_id, refunds, refund_reference, amount_cents)
        if existing is not None:
            return existing
        refundable = total - self._counted_cents(refunds)
        amount = refundable if amount_cents is None else amount_cents
        if amount <= 0 or amount > refundable:
            raise PixRefundExceedsBalanceException(
                charge_id,
                requested_cents=amount_cents,
                refundable_cents=max(refundable, 0),
            )
        try:
            created = await self._refund_client.refund_charge(
                correlation_id,
                body=ChargeRefundPayload(correlation_id=refund_reference, value=amount),
            )
        except (httpx.HTTPError, ValueError):
            landed = self._find_refund(
                charge_id,
                await self._refunds(correlation_id),
                refund_reference,
                amount,
            )
            if landed is None:
                raise
            return landed
        refund = (
            created.refund.model_dump(mode="json", by_alias=True)
            if created.refund is not None
            else {"correlationID": refund_reference, "value": amount}
        )
        return self._to_refund(
            charge_id,
            refund,
            refund_reference,
            refunded_cents=total - refundable + amount,
        )

    async def get_refunded_cents(self, charge_id: str) -> int:
        """Sum the charge's refunds that are not ``REJECTED``.

        Args:
            charge_id (str): :attr:`PixCharge.provider_charge_id`.

        Returns:
            int: Cents refunded or in flight; ``0`` with no refund.

        Raises:
            httpx.HTTPStatusError: For any non-2xx answer from OpenPix.
            ValueError: If the charge cannot be read.
        """
        response = await self._client.get_charge(charge_id)
        charge = response.charge
        if charge is None or not charge.correlation_id:
            raise ValueError(f"OpenPix returned no charge for {charge_id!r}.")
        return self._counted_cents(await self._refunds(charge.correlation_id))

    async def _refunds(self, correlation_id: str) -> list[dict[str, Any]]:
        """List a charge's refunds in their wire spelling.

        Args:
            correlation_id (str): The charge's ``correlationID``.

        Returns:
            list[dict[str, Any]]: Each refund dumped ``by_alias``.
        """
        listed = await self._client.list_charge_refunds(correlation_id)
        return [
            refund.model_dump(mode="json", by_alias=True) for refund in listed.refunds
        ]

    @staticmethod
    def _refund_status(refund: dict[str, Any]) -> PixRefundStatusEnum:
        """Read a refund's ``status`` into the canonical state.

        Args:
            refund (dict[str, Any]): A refund in wire spelling.

        Returns:
            PixRefundStatusEnum: The mapped state, or ``UNKNOWN``.
        """
        raw = refund.get("status")
        if not isinstance(raw, str):
            return PixRefundStatusEnum.UNKNOWN
        return REFUND_STATUS_MAP.get(raw, PixRefundStatusEnum.UNKNOWN)

    @classmethod
    def _counted_cents(cls, refunds: list[dict[str, Any]]) -> int:
        """Sum the refunds that are not failed.

        Args:
            refunds (list[dict[str, Any]]): Refunds in wire spelling.

        Returns:
            int: Cents refunded or in flight.
        """
        return sum(
            to_cents(refund.get("value") or 0)
            for refund in refunds
            if cls._refund_status(refund) is not PixRefundStatusEnum.FAILED
        )

    @classmethod
    def _find_refund(
        cls,
        charge_id: str,
        refunds: list[dict[str, Any]],
        refund_reference: str,
        amount_cents: int | None,
    ) -> PixRefund | None:
        """Return the refund already carrying ``refund_reference``, if any.

        Args:
            charge_id (str): The charge, for the result and the error.
            refunds (list[dict[str, Any]]): The charge's refunds.
            refund_reference (str): The reference being looked up.
            amount_cents (int | None): The amount asked for; ``None`` accepts
                whatever the existing refund gave back.

        Returns:
            PixRefund | None: The existing refund, or ``None``.

        Raises:
            PixRefundReferenceConflictException: When it exists with another
                amount.
        """
        for refund in refunds:
            if refund.get("correlationID") != refund_reference:
                continue
            if amount_cents is not None and to_cents(refund.get("value") or 0) != (
                amount_cents
            ):
                raise PixRefundReferenceConflictException(
                    charge_id, refund_reference=refund_reference
                )
            return cls._to_refund(
                charge_id,
                refund,
                refund_reference,
                refunded_cents=cls._counted_cents(refunds),
            )
        return None

    @classmethod
    def _to_refund(
        cls,
        charge_id: str,
        refund: dict[str, Any],
        refund_reference: str,
        *,
        refunded_cents: int,
    ) -> PixRefund:
        """Map an OpenPix refund onto the canonical shape.

        Args:
            charge_id (str): The charge the refund belongs to.
            refund (dict[str, Any]): The refund in wire spelling.
            refund_reference (str): The reference it was made with.
            refunded_cents (int): The charge's refunded total with it.

        Returns:
            PixRefund: The canonical refund.
        """
        raw_status = refund.get("status")
        return PixRefund(
            provider=PROVIDER_NAME,
            provider_charge_id=charge_id,
            refund_reference=refund_reference,
            provider_refund_id=_as_optional_str(refund.get("refundId")),
            amount_cents=to_cents(refund.get("value") or 0),
            refunded_cents=refunded_cents,
            status=cls._refund_status(refund),
            provider_status=raw_status if isinstance(raw_status, str) else "",
            end_to_end_id=_as_optional_str(refund.get("endToEndId")),
            raw=refund,
        )

    def parse_webhook(self, event: object) -> PixPaymentEvent:
        """Turn a verified OpenPix delivery into a canonical event.

        Args:
            event (object): An
                :class:`~...payment.openpix.OpenPixWebhookEvent`, as
                produced by ``make_openpix_webhook_dependency``. Typed
                ``object`` because the protocol cannot name a per-provider
                type.

        Returns:
            PixPaymentEvent: The canonical event. Its ``charge`` is filled
            only when the delivery carried a ``charge`` object; the raw body
            is always kept. A settlement whose ``pix.value`` is below what
            the charge asked for (``valueWithDiscount``, else ``value``), or
            cannot be read, is :attr:`PixEventTypeEnum.UNKNOWN` with the
            charge :attr:`PaymentStatusEnum.UNKNOWN`: ``amount_cents`` is the
            charge's, which a settlement check would accept (#1162; up to
            1.7.1 it was ``CHARGE_PAID``).

        Raises:
            TypeError: If handed something other than an
                ``OpenPixWebhookEvent``. Signature verification is not
                optional, so accepting a bare dict here would let an
                unverified body through the front door.
        """
        if not isinstance(event, OpenPixWebhookEvent):
            raise TypeError(
                "parse_webhook expects the verified OpenPixWebhookEvent, "
                f"got {type(event).__name__}."
            )
        payload = event.payload.get("charge")
        event_type = (
            EVENT_MAP.get(event.event, PixEventTypeEnum.UNKNOWN)
            if event.event is not None
            else PixEventTypeEnum.UNKNOWN
        )
        charge: PixCharge | None = None
        if isinstance(payload, dict):
            charge = self._from_webhook_payload(payload)
            if charge.status is PaymentStatusEnum.PAID and _paid_short(
                payload, event.payload, charge.amount_cents
            ):
                charge = charge.model_copy(update={"status": PaymentStatusEnum.UNKNOWN})
                if event_type is PixEventTypeEnum.CHARGE_PAID:
                    event_type = PixEventTypeEnum.UNKNOWN
        return PixPaymentEvent(
            provider=PROVIDER_NAME,
            type=event_type,
            provider_event_name=event.event_name,
            charge=charge,
            raw=event.payload,
        )

    @staticmethod
    def _customer(request: PixChargeRequest) -> CustomerPayload | None:
        """Build OpenPix's customer block, when there is enough to build it.

        Args:
            request (PixChargeRequest): The canonical request.

        Returns:
            CustomerPayload | None: The customer, or ``None`` when the
            payer does not satisfy any variant the provider accepts.

        ``CustomerPayload`` is a ``oneOf`` of three variants, and the
        document requires ``name`` in all three plus one of ``taxID``,
        ``email`` or ``phone``::

            CustomerPayload.oneOf[0] required = ['name', 'taxID']
            CustomerPayload.oneOf[1] required = ['name', 'email']
            CustomerPayload.oneOf[2] required = ['name', 'phone']

        So ``name`` is necessary in all three and sufficient in none, and
        a block carrying only a name is a claim no variant accepts. The
        generated model cannot refuse it — the emitter records that it
        merges ``oneOf`` into one model and does not enforce "exactly one
        variant" — and every field of :class:`PixPayer` is optional, so
        the check has to live here.

        A payer who does not reach any variant is omitted rather than
        padded: inventing a contact detail to satisfy the schema would put
        made-up data on the payer's receipt, and the charge is valid
        without a customer block at all.
        """
        payer = request.payer
        if payer is None or not payer.name:
            return None
        if not (payer.tax_id or payer.email or payer.phone):
            return None
        return CustomerPayload(
            name=payer.name,
            email=payer.email,
            phone=payer.phone,
            tax_id=payer.tax_id,
        )

    @staticmethod
    def _to_pix_charge(charge: Any) -> PixCharge:
        """Map a generated ``Charge`` onto the canonical shape.

        ``raw`` is dumped ``by_alias=True``, so it carries the wire's own
        spelling — ``paymentLinkUrl``, not ``payment_link_url``. The two
        paths used to disagree: this one dumped declared fields in
        ``snake_case`` while the webhook path kept the raw dictionary, so
        ``raw["paymentLinkUrl"]`` — the very lookup the recipe teaches —
        answered the link on a delivery and ``None`` on every charge read
        back from the API. Worse, this path produced a *mixture*: a field
        the specification does not declare survives under ``extra="allow"``
        and kept the wire spelling while its declared neighbours did not.

        The provider's spelling is the one a consumer can predict from the
        provider's own documentation, so it is the one ``raw`` uses.

        Args:
            charge (Any): The generated ``Charge`` model.

        Returns:
            PixCharge: The canonical charge.
        """
        status = charge.status
        return PixCharge(
            provider=PROVIDER_NAME,
            provider_charge_id=(
                _as_optional_str(charge.global_id)
                or charge.identifier
                or charge.correlation_id
                or ""
            ),
            reference=charge.correlation_id or "",
            amount_cents=to_cents(charge.value) if charge.value else 0,
            status=_to_status(status),
            provider_status=status if isinstance(status, str) else "",
            br_code=charge.br_code,
            qr_code_image_url=_as_optional_str(charge.qr_code_image),
            expires_at=_parse_datetime(charge.expires_date),
            raw=charge.model_dump(mode="json", by_alias=True),
        )

    @staticmethod
    def _from_webhook_payload(payload: dict[str, Any]) -> PixCharge:
        """Map the ``charge`` object of a webhook delivery.

        Read straight from the dictionary rather than through the generated
        model: the delivery is the one place where OpenPix's undocumented
        fields survive, and validating here would drop them before ``raw``
        could keep them. ``paidAt`` is exactly such a field — it appears in
        the specification's webhook examples but not in the ``Charge``
        schema, so the API path can never fill :attr:`PixCharge.paid_at` and
        this one can.

        Args:
            payload (dict[str, Any]): The ``charge`` object as delivered.

        Returns:
            PixCharge: The canonical charge.

        Raises:
            ValueError: If ``value`` cannot be read as cents. A delivery
                is the settlement notice a service credits from, so an
                unreadable amount is refused rather than reported as zero
                — see :func:`_webhook_cents`. This is deliberately a
                different posture from :func:`_parse_datetime`, which
                swallows a malformed timestamp: a wrong date is cosmetic
                and a wrong amount is money.
        """
        raw_status = payload.get("status")
        return PixCharge(
            provider=PROVIDER_NAME,
            provider_charge_id=(
                _as_optional_str(payload.get("globalID"))
                or _as_optional_str(payload.get("identifier"))
                or _as_optional_str(payload.get("correlationID"))
                or ""
            ),
            reference=_as_optional_str(payload.get("correlationID")) or "",
            amount_cents=_webhook_cents(payload, payload.get("value")),
            status=_to_status(raw_status),
            provider_status=raw_status if isinstance(raw_status, str) else "",
            br_code=_as_optional_str(payload.get("brCode")),
            qr_code_image_url=_as_optional_str(payload.get("qrCodeImage")),
            expires_at=_parse_datetime(payload.get("expiresDate")),
            paid_at=_parse_datetime(payload.get("paidAt")),
            raw=payload,
        )


PAYOUT_REJECTED_STATUSES: Final[frozenset[str]] = frozenset({"DENIED", "FAILED"})
"""Payment states that mean the money did not leave.

From OpenPix's ``PaymentStatusEnum`` (``CREATED``, ``FAILED``, ``CONFIRMED``,
``DENIED``). Only these two let the wallet give the debit back; every other
state is treated as money possibly in flight.
"""


PAYOUT_REJECTED_HTTP_STATUSES: Final[frozenset[int]] = frozenset(
    {400, 401, 402, 403, 404, 405, 406, 411, 413, 414, 415, 422, 431}
)
"""HTTP statuses that prove the payout was refused before anything was paid.

Each one is about the request itself — malformed, unauthenticated, not
allowed, too large, not processable — so the payment was never created.
Every other ``4xx`` propagates unchanged and the wallet keeps the debit:
``408`` (the request was cut, maybe after it was forwarded), ``409`` (a
conflict with the state, which may be the payment itself), ``425`` (a
possible replay of something already sent), ``429`` (does not say nothing
was done), and anything this list does not name. The same table as
``tempest-rust-sdk`` 0.3.0 (decision D136).
"""

PAYOUT_ALREADY_SENT_WORDS: Final[tuple[str, ...]] = (
    "correlation",
    "already",
    "duplicat",
    "duplicad",
    "já ",
)
"""Words that make a refusal read as "this payout exists already".

Compared against the lowercased ``error`` field of the answer (or its text,
when the body is not JSON). OpenPix documents only ``200`` and ``400`` on
``POST /api/v1/payment``, and neither what it answers to a repeated
``correlationID`` nor the text of that error, so the list errs on the side
of keeping the debit: a ``400`` that mentions any of them is not read as a
refusal. Ported from ``tempest-rust-sdk``'s ``ALREADY_SENT_WORDS``.
"""


def _payout_refused(response: httpx.Response) -> bool:
    """Tell whether a non-2xx payout answer proves nothing was paid.

    Args:
        response (httpx.Response): OpenPix's answer.

    Returns:
        bool: ``True`` only for a status in
        :data:`PAYOUT_REJECTED_HTTP_STATUSES` whose message does not hint,
        through :data:`PAYOUT_ALREADY_SENT_WORDS`, that the payment exists.
    """
    if response.status_code not in PAYOUT_REJECTED_HTTP_STATUSES:
        return False
    message = response.text
    try:
        decoded = response.json()
    except ValueError:
        decoded = None
    if isinstance(decoded, dict) and isinstance(decoded.get("error"), str):
        message = decoded["error"]
    lowered = message.lower()
    return not any(word in lowered for word in PAYOUT_ALREADY_SENT_WORDS)


class OpenPixPayoutProvider:
    """OpenPix as a :class:`~...payment.base.PayoutProvider`.

    Sends with ``autoApprove: true``: one call creates and approves the
    payment. The two-step form (create, then ``approve``) leaves a window
    in which a payment exists but is not approved, and a crash inside that
    window is a payout nobody knows whether to retry. Reading the answer
    depends on v0.304.0's overlay fix, which lets ``Payment.status`` carry
    the ``"APPROVED"`` that the ``autoApproved`` response documents.

    Error mapping (the contract the wallet relies on):

    * a status in :data:`PAYOUT_REJECTED_HTTP_STATUSES` whose message does
      not say the payment exists, or a payment answered ``DENIED``/``FAILED``
      -> :class:`~tempest_fastapi_sdk.exceptions.PayoutRejectedException`;
    * anything else that goes wrong — any other ``4xx`` (``408``, ``409``,
      ``425``, ``429``...), a ``400`` naming a repeated ``correlationID``,
      HTTP 5xx, timeout, connection error, a body that does not validate —
      propagates unchanged, because the payment may have been made. Up to
      1.7.1 every ``4xx`` was a refusal, and the wallet gave back the
      balance of a payout that may have left (#1160).

    Attributes:
        provider_name (str): Always ``"openpix"``.
    """

    provider_name: str = PROVIDER_NAME

    def __init__(self, http: HTTPClient) -> None:
        """Build the provider over a transport that never re-sends.

        Takes the ``HTTPClient`` rather than an ``OpenPixClient`` so it
        can check the one setting that decides whether a payout can be
        paid twice. ``HTTPClient`` retries every method, ``POST``
        included, on HTTP 429/5xx and on a read timeout — measured with
        the default policy: one ``POST`` answered ``500`` goes out three
        times. For a payout that is the worst case: the first request may
        have created the payment, and the retry gets an answer the adapter
        would report as a refusal, so the wallet would give back money
        that already left.

        Args:
            http (HTTPClient): Transport carrying the AppID, pointed at the
                right environment, built with
                ``retry_policy=RetryPolicy(max_attempts=1)``.

        Raises:
            ValueError: If ``http`` would retry a request.
        """
        if http.retry_policy.max_attempts != 1:
            raise ValueError(
                "OpenPixPayoutProvider needs an HTTPClient that never retries: "
                "build it with retry_policy=RetryPolicy(max_attempts=1). "
                "A retried payout POST can pay the same withdrawal twice."
            )
        self._client: OpenPixClient = OpenPixClient(http)

    async def transfer_to_pix_key(self, request: PayoutRequest, /) -> PayoutResult:
        """Create and approve a Pix-key payment in one call.

        Args:
            request (PayoutRequest): The transfer.

        Returns:
            PayoutResult: ``CONFIRMED`` when OpenPix says so, ``PENDING``
            for ``CREATED``, ``APPROVED`` or a state this mapping does not
            know; the raw value stays in ``provider_status``.

        Raises:
            PayoutRejectedException: On a status in
                :data:`PAYOUT_REJECTED_HTTP_STATUSES` that does not say the
                payment exists, or a ``DENIED`` / ``FAILED`` payment.
            httpx.HTTPStatusError: On any other non-2xx answer: the payment
                may exist, and the wallet keeps the debit.
        """
        body = CreatePaymentBodyPixKey(
            type=PaymentCreatePayloadPixKeyType.PIX_KEY,
            value=request.amount_cents,
            destination_alias=request.pix_key,
            destination_alias_type=PaymentCreatePayloadPixKeyDestinationAliasType(
                str(request.pix_key_type).upper()
            ),
            correlation_id=request.correlation_id,
            comment=request.comment,
            auto_approve=True,
        )
        try:
            response = await self._client.create_payment(body=body)
        except httpx.HTTPStatusError as exc:
            if _payout_refused(exc.response):
                raise PayoutRejectedException(
                    f"OpenPix refused the payout ({exc.response.status_code})",
                ) from exc
            raise
        raw_status = (
            str(response.payment.status)
            if response.payment is not None and response.payment.status
            else None
        )
        if raw_status in PAYOUT_REJECTED_STATUSES:
            raise PayoutRejectedException(f"OpenPix answered {raw_status}")
        return PayoutResult(
            correlation_id=request.correlation_id,
            status=(
                PayoutStatusEnum.CONFIRMED
                if raw_status == "CONFIRMED"
                else PayoutStatusEnum.PENDING
            ),
            provider=self.provider_name,
            provider_status=raw_status,
        )


__all__: list[str] = [
    "EVENT_MAP",
    "PAYOUT_ALREADY_SENT_WORDS",
    "PAYOUT_REJECTED_HTTP_STATUSES",
    "PAYOUT_REJECTED_STATUSES",
    "PROVIDER_NAME",
    "REFUND_STATUS_MAP",
    "STATUS_MAP",
    "OpenPixPayoutProvider",
    "OpenPixPixProvider",
]

"""OpenPix webhook and charge fields read into canonical values.

Split out of :mod:`tempest_fastapi_sdk.integrations.payment.adapters.openpix`
to keep that module under the line ceiling. Pure functions over decoded
fields: no network and no client state.
"""

from __future__ import annotations

import contextlib
from datetime import datetime
from typing import Any

from tempest_fastapi_sdk.integrations.payment.openpix import to_cents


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

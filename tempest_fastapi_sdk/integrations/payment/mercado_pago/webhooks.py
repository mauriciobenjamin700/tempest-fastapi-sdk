"""Verifying that a notification really came from Mercado Pago.

The vendored specification does not describe the signature at all — it has no
``webhooks`` section and no security scheme covering notifications, which is
checkable —

```bash
grep -c "x-signature" vendor/mercadopago-openapi.yaml   # 0
```

So the algorithm here is **ported from Mercado Pago's own validator**:
``mercadopago/sdk-nodejs``, ``src/utils/webhook/index.ts`` at commit
``99857f33`` (2026-08-03), the module their documentation points integrators
at. Every rule below comes from that file or from its test suite, and each is
pinned by a test here, so a change upstream shows up as a failure rather than
as deliveries that quietly stop verifying.

The rules, in the order they bite:

- **The ``data.id`` is signed in lowercase.** Ids of the Orders API are
  uppercase (``ORD01M7B5HWREYRJCAPJ61QTF1SRW``), and the provider signs the
  manifest with the id lowercased. This is the one rule that does **not**
  come from the upstream file at ``99857f33``: their validator lowercased
  the id when it shipped (``d06d5e42``, 2026-05-13) and stopped doing so in
  ``ac20999a`` (2026-06-17, *"preserve data.id case"*). A live delivery
  says otherwise — every real Orders notification a production service
  received on 2026-11-13 failed against the id as delivered and verified
  against it lowercased (issues #498 and #753). Numeric ids are unchanged
  by lowercasing, so the rule is applied to every id.
  :attr:`MercadoPagoWebhookEvent.data_id` keeps the id as delivered, which
  is the spelling ``GET /v1/orders/{id}`` answers to.
- **The manifest omits absent pairs.** It is not a fixed template. Present
  values are joined with ``;`` and the whole string ends with one:
  ``id:<data.id>;request-id:<x-request-id>;ts:<ts>;``. A delivery without
  ``data.id`` signs ``request-id:...;ts:...;`` — with no empty ``id:`` in it.
  Until v0.250.0 this module rendered a fixed template, so every such
  delivery failed verification.
- **A whitespace-only value is an absent value.** Upstream trims and treats
  the empty result as missing, which changes which pairs the manifest has.
- **Header keys are case-insensitive.** ``TS=`` and ``V1=`` parse.
- **Several hash versions can travel in one header.** ``ts=..,v1=..,v2=..``
  is valid; the verifier takes the first version it supports, so a provider
  migration to ``v2`` is a parameter change rather than a release.
- **The timestamp must be all digits.** Anything else is a malformed header,
  not a mismatch to investigate.
- **HMAC-SHA256, hex, compared in constant time.**

!!! warning "One live topic observed, not every topic"
    What is measured in this package: the manifest strings, byte for byte,
    and the digests, against vectors computed by ``openssl dgst -sha256
    -hmac`` — a different implementation than Python's :mod:`hmac`.

    What a consumer observed in production (issue #498, 2026-11-13): live
    ``order`` deliveries, whose signature verifies only with the ``data.id``
    lowercased. Other topics have not been run through
    :func:`verify_signature` against a live delivery here; report a
    rejection.

!!! warning "QR Code notifications are not signed"
    Upstream states it outright: those deliveries carry no signature and will
    always fail verification. Do not route them through this module — gate
    them some other way.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from fastapi import Request

from tempest_fastapi_sdk.exceptions import UnauthorizedException
from tempest_fastapi_sdk.integrations.payment.mercado_pago.events import (
    MercadoPagoEventEnum,
)
from tempest_fastapi_sdk.utils._constant_time import constant_time_equal

MERCADO_PAGO_SIGNATURE_HEADER: Final[str] = "x-signature"
"""Header carrying the timestamp and the HMAC, as ``ts=...,v1=...``."""

MERCADO_PAGO_REQUEST_ID_HEADER: Final[str] = "x-request-id"
"""Header whose value is part of the signed manifest."""

MERCADO_PAGO_DATA_ID_QUERY: Final[str] = "data.id"
"""Query-string parameter carrying the resource id, part of the manifest."""

DEFAULT_SIGNATURE_VERSIONS: Final[tuple[str, ...]] = ("v1",)
"""Hash versions accepted by default, in preference order.

Upstream defaults to ``['v1']`` and iterates in order, so a header carrying
both ``v1`` and ``v2`` verifies against whichever the caller lists first.
Passing ``("v2", "v1")`` is how an integrator adopts a new version before
this package ships one.
"""

DEFAULT_TOLERANCE_SECONDS: Final[float] = 300.0
"""Maximum drift, in seconds, between a delivery's ``ts`` and the clock.

Five minutes, the value the Stripe verifier in this package uses. Upstream
leaves the window opt-in, which means a delivery captured off the wire
verifies forever: the signature covers a timestamp nobody checks. This
package turns it on by default; pass ``tolerance_seconds=None`` to keep the
upstream behaviour, or a larger number when a delivery legitimately arrives
late.
"""


@dataclass(frozen=True, slots=True)
class MercadoPagoWebhookEvent:
    """A verified Mercado Pago notification.

    A dataclass rather than a ``BaseSchema``: this is the value handed to a
    route, not a wire DTO. ``BaseSchema`` sets ``use_enum_values=True``,
    which would store :attr:`event` as a bare ``str`` — and then
    ``event.event is MercadoPagoEventEnum.PAYMENT`` would be silently ``False``
    on every delivery.

    Attributes:
        topic (str): The notification type exactly as delivered.
        event (MercadoPagoEventEnum | None): The parsed topic.
            :attr:`MercadoPagoEventEnum.UNKNOWN` when Mercado Pago sent one this
            SDK version does not name, ``None`` when the delivery carried no
            topic at all.
        data_id (str): The resource id the notification points at, read
            from the ``data.id`` query parameter — the value the signature
            covers. Kept as delivered, uppercase for an order
            (``ORD01...``), even though the signature covers it lowercased:
            it is what you re-read from the API before acting, and
            ``GET /v1/orders/{id}`` answers to the delivered spelling.
        payload (dict[str, Any]): The decoded body. **Not covered by the
            signature**: the manifest signs ``data.id``, ``x-request-id``
            and ``ts``, never the body.
        body (bytes): The raw body, byte-for-byte, for logging or a second
            verification.
    """

    topic: str
    event: MercadoPagoEventEnum | None = None
    data_id: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    body: bytes = b""


@dataclass(frozen=True, slots=True)
class SignatureHeader:
    """The parsed ``x-signature`` value.

    Attributes:
        timestamp (str): The ``ts`` component, or ``""`` when the header
            carried none.
        hashes (Mapping[str, str]): Every ``vN`` component, keyed by the
            lowercase version. A header may carry more than one.
    """

    timestamp: str = ""
    hashes: Mapping[str, str] = field(default_factory=dict)

    def digest(
        self,
        versions: Sequence[str] = DEFAULT_SIGNATURE_VERSIONS,
    ) -> str:
        """Pick the digest for the first version present.

        Args:
            versions (Sequence[str]): Versions to try, in preference order.

        Returns:
            str: The hex digest, or ``""`` when the header carries none of
            them — which is what a provider migration to an unsupported
            version looks like from here.
        """
        for version in versions:
            found = self.hashes.get(version.lower())
            if found:
                return found
        return ""


def _normalize(value: str | None) -> str:
    """Trim a header or query value, treating a blank one as absent.

    Args:
        value (str | None): The raw value, possibly None or whitespace.

    Returns:
        str: The trimmed value, or ``""`` when there is nothing in it.

    Upstream normalizes before building the manifest, and the difference is
    not cosmetic: a value of ``"   "`` decides whether its pair appears in
    the signed string at all.
    """
    return value.strip() if value else ""


_MILLISECOND_FLOOR: Final[int] = 10**12
"""Above this, a timestamp is milliseconds rather than seconds.

``10**12`` seconds is the year 33658; ``10**12`` milliseconds is 2001. No
epoch value in between is ambiguous, which is what makes the magnitude a
safe discriminator.
"""


def _timestamp_seconds(timestamp: str) -> float:
    """Read the ``ts`` component as seconds since the epoch.

    Args:
        timestamp (str): The all-digit ``ts`` value.

    Returns:
        float: Seconds since the epoch.

    Upstream treats ``ts`` as seconds, and their own issue #458 was this
    exact confusion: comparing a seconds timestamp against a milliseconds
    clock rejected every valid delivery. Their test suite then pins a
    13-digit constant into the HMAC while using a 10-digit one for the
    tolerance check, so the provider's own artifacts disagree about the
    unit. Rather than pick one and reject the other, the unit is read off
    the magnitude.
    """
    value = int(timestamp)
    return value / 1000 if value >= _MILLISECOND_FLOOR else float(value)


def parse_signature_header(header: str) -> SignatureHeader:
    """Split ``ts=...,v1=...`` into its components.

    Args:
        header (str): The ``x-signature`` value.

    Returns:
        SignatureHeader: The timestamp and every version hash present. A
        malformed header yields empty components rather than an exception:
        it means an untrusted caller, not a bug.

    Keys are lowercased and values trimmed, matching upstream — ``TS=`` and
    ``V1=`` parse. Unknown keys are ignored, so a component the provider
    adds later does not break parsing.
    """
    timestamp = ""
    hashes: dict[str, str] = {}
    for part in header.split(","):
        key, separator, value = part.strip().partition("=")
        if not separator:
            continue
        name = key.strip().lower()
        found = value.strip()
        if not name or not found:
            continue
        if name == "ts":
            timestamp = found
        elif len(name) > 1 and name[0] == "v" and name[1:].isdigit():
            hashes[name] = found
    return SignatureHeader(timestamp=timestamp, hashes=hashes)


def build_manifest(
    *,
    data_id: str = "",
    request_id: str = "",
    timestamp: str,
) -> str:
    """Build the string Mercado Pago signs, omitting the pairs it omits.

    Args:
        data_id (str): The ``data.id`` query parameter of the delivery, in
            any case — it enters the manifest lowercased.
        request_id (str): The ``x-request-id`` header.
        timestamp (str): The ``ts`` component of ``x-signature``.

    Returns:
        str: The manifest — present pairs joined by ``;``, always ending in
        ``;``. With everything present that is
        ``id:<data_id>;request-id:<request_id>;ts:<ts>;``; with no
        ``data.id`` it is ``request-id:<request_id>;ts:<ts>;``, and the
        empty ``id:`` is **not** there.

    The omission rule is the reason this function exists instead of a
    format string: a fixed template turns an absent ``data.id`` into
    ``id:;``, which hashes to something the provider never signed. Ported
    from ``mercadopago/sdk-nodejs``, ``src/utils/webhook/index.ts``
    (``buildManifest``) at commit ``99857f33``.

    The ``data.id`` is lowercased, which that commit no longer does. Live
    Orders deliveries are signed over the lowercased id (``ORD01...`` arrives,
    ``ord01...`` is signed), so a manifest with the id as delivered rejected
    every one of them; the module docstring has the history.
    """
    parts: list[str] = []
    if _normalize(data_id):
        parts.append(f"id:{_normalize(data_id).lower()}")
    if _normalize(request_id):
        parts.append(f"request-id:{_normalize(request_id)}")
    parts.append(f"ts:{timestamp}")
    return ";".join(parts) + ";"


def sign_manifest(
    *,
    secret: str,
    data_id: str = "",
    request_id: str = "",
    timestamp: str,
) -> str:
    """Compute the HMAC-SHA256 digest of one delivery's manifest.

    Args:
        secret (str): The webhook secret from the Mercado Pago dashboard.
        data_id (str): The ``data.id`` query parameter of the delivery.
        request_id (str): The ``x-request-id`` header.
        timestamp (str): The ``ts`` component of ``x-signature``.

    Returns:
        str: The lowercase hex digest.

    Exposed publicly because a test — yours or this package's — needs to
    produce a valid signature without duplicating the manifest rules. The
    ``data_id`` is lowercased by :func:`build_manifest`, as the provider
    does, so passing the id exactly as a delivery carries it signs what the
    provider would sign.
    """
    manifest = build_manifest(
        data_id=data_id,
        request_id=request_id,
        timestamp=timestamp,
    )
    return hmac.new(
        secret.encode("utf-8"), manifest.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def verify_signature(
    *,
    secret: str,
    signature_header: str,
    data_id: str = "",
    request_id: str = "",
    versions: Sequence[str] = DEFAULT_SIGNATURE_VERSIONS,
    tolerance_seconds: float | None = DEFAULT_TOLERANCE_SECONDS,
    now: Callable[[], float] | None = None,
) -> bool:
    """Check a delivery's signature.

    Args:
        secret (str): The webhook secret from the dashboard.
        signature_header (str): The raw ``x-signature`` value.
        data_id (str): The ``data.id`` query parameter, as delivered —
            it is lowercased into the manifest, never by the caller. Absent
            for the topics that carry none, and then it is left out of the
            manifest.
        request_id (str): The ``x-request-id`` header, same rule.
        versions (Sequence[str]): Hash versions to accept, in preference
            order. Defaults to :data:`DEFAULT_SIGNATURE_VERSIONS`.
        tolerance_seconds (float | None): Maximum drift between ``ts`` and
            the clock. Defaults to :data:`DEFAULT_TOLERANCE_SECONDS`;
            ``None`` skips the check, as upstream does.
        now (Callable[[], float] | None): Clock for the tolerance check, in
            **seconds** since the epoch. Defaults to :func:`time.time`;
            override it in tests, never in production. The ``ts`` it is
            compared against is read as seconds or milliseconds by
            magnitude, because the provider's own artifacts disagree about
            the unit.

    Returns:
        bool: Whether the delivery verifies. Comparison goes through
        :func:`hmac.compare_digest`, so it does not leak the correct digest
        one byte at a time through timing.

    A ``False`` here covers every rejection: no secret, a malformed header,
    a timestamp that is not all digits, no hash for a supported version, a
    digest that does not match, or drift past ``tolerance_seconds``. The
    reason is deliberately not returned — a route that branches on *why* a
    signature failed tends to grow a path that accepts one of them.

    An empty ``secret`` always returns ``False``. Treating "no secret
    configured" as "everything is valid" is how an unauthenticated endpoint
    ships to production believing it is protected.

    !!! warning "Turning the tolerance off"
        With ``tolerance_seconds=None`` a delivery captured off the wire
        verifies forever: the signature covers a timestamp nobody is
        checking. Upstream ships it that way; this package does not.
    """
    if not secret:
        return False
    parsed = parse_signature_header(signature_header)
    if not parsed.timestamp or not parsed.timestamp.isdigit():
        return False
    digest = parsed.digest(versions)
    if not digest:
        return False
    expected = sign_manifest(
        secret=secret,
        data_id=data_id,
        request_id=request_id,
        timestamp=parsed.timestamp,
    )
    if not constant_time_equal(expected, digest):
        return False
    if tolerance_seconds is None:
        return True
    clock = now or time.time
    return abs(clock() - _timestamp_seconds(parsed.timestamp)) <= tolerance_seconds


def make_mercado_pago_webhook_dependency(
    secret: str,
    *,
    tolerance_seconds: float | None = DEFAULT_TOLERANCE_SECONDS,
    versions: Sequence[str] = DEFAULT_SIGNATURE_VERSIONS,
    error_message: str = "Invalid Mercado Pago webhook signature",
) -> Callable[..., Coroutine[Any, Any, MercadoPagoWebhookEvent]]:
    """Build a FastAPI dependency yielding a verified notification.

    Args:
        secret (str): The webhook secret from the Mercado Pago dashboard.
            An empty secret rejects every delivery, as
            :func:`verify_signature` does.
        tolerance_seconds (float | None): Maximum drift between ``ts`` and
            the clock, forwarded to :func:`verify_signature`. Defaults to
            :data:`DEFAULT_TOLERANCE_SECONDS`; ``None`` skips the check, as
            upstream does.
        versions (Sequence[str]): Hash versions to accept, in preference
            order. Defaults to :data:`DEFAULT_SIGNATURE_VERSIONS`.
        error_message (str): Message on the raised
            :class:`UnauthorizedException`.

    Returns:
        Callable[..., Coroutine[Any, Any, MercadoPagoWebhookEvent]]: An
        async dependency that reads ``data.id`` from the query string and
        ``x-signature`` / ``x-request-id`` from the headers, verifies them,
        and returns a :class:`MercadoPagoWebhookEvent`.

    Raises:
        UnauthorizedException: Raised by the returned dependency when
            ``x-signature`` is missing or the delivery does not verify —
            including a ``data.id`` or ``x-request-id`` absent from the
            request while the signature covered it. The route handler is
            never called.

    The signature covers ``data.id``, ``x-request-id`` and ``ts`` — **not
    the body**. ``data_id`` on the returned event is therefore the one
    value the provider vouched for; ``payload`` and ``topic`` came along
    unsigned. Re-read the resource from the API by ``data_id`` before
    acting on it.

    A body that is **not JSON** does not fail the request: the delivery
    verified, and rejecting it would discard a notification the provider
    considers sent. ``payload`` stays empty and ``body`` carries the bytes.
    The topic is read from the body's ``type``, falling back to the
    ``type`` query parameter Mercado Pago also appends; a topic this SDK
    version does not name becomes :attr:`MercadoPagoEventEnum.UNKNOWN` rather
    than an error, so a provider release does not become an outage here.
    """

    async def dependency(request: Request) -> MercadoPagoWebhookEvent:
        """Verify and parse the inbound notification.

        Args:
            request (Request): The inbound request.

        Returns:
            MercadoPagoWebhookEvent: The verified, decoded notification.

        Raises:
            UnauthorizedException: If the signature is absent or invalid.
        """
        signature = request.headers.get(MERCADO_PAGO_SIGNATURE_HEADER, "")
        data_id = _normalize(request.query_params.get(MERCADO_PAGO_DATA_ID_QUERY))
        request_id = request.headers.get(MERCADO_PAGO_REQUEST_ID_HEADER, "")
        if not signature or not verify_signature(
            secret=secret,
            signature_header=signature,
            data_id=data_id,
            request_id=request_id,
            versions=versions,
            tolerance_seconds=tolerance_seconds,
        ):
            raise UnauthorizedException(error_message)

        body = await request.body()
        payload: dict[str, Any] = {}
        try:
            decoded = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            decoded = None
        if isinstance(decoded, dict):
            payload = decoded

        topic = _normalize(
            str(payload.get("type") or request.query_params.get("type") or "")
        )
        event: MercadoPagoEventEnum | None = None
        if topic:
            event = (
                MercadoPagoEventEnum.from_value(topic)
                if MercadoPagoEventEnum.has_value(topic)
                else MercadoPagoEventEnum.UNKNOWN
            )
        return MercadoPagoWebhookEvent(
            topic=topic,
            event=event,
            data_id=data_id,
            payload=payload,
            body=body,
        )

    return dependency


__all__: list[str] = [
    "DEFAULT_SIGNATURE_VERSIONS",
    "DEFAULT_TOLERANCE_SECONDS",
    "MERCADO_PAGO_DATA_ID_QUERY",
    "MERCADO_PAGO_REQUEST_ID_HEADER",
    "MERCADO_PAGO_SIGNATURE_HEADER",
    "MercadoPagoWebhookEvent",
    "SignatureHeader",
    "build_manifest",
    "make_mercado_pago_webhook_dependency",
    "parse_signature_header",
    "sign_manifest",
    "verify_signature",
]

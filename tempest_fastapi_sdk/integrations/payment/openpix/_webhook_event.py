"""The verified OpenPix delivery, without the web framework that verifies it.

Split out of :mod:`tempest_fastapi_sdk.integrations.payment.openpix.webhooks`,
which re-exports it: that module declares a FastAPI dependency, and the
payment adapter reads the event without needing one (#1233).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from tempest_fastapi_sdk.integrations.payment.openpix.events import (
    OpenPixEventEnum,
)


@dataclass(frozen=True, slots=True)
class OpenPixWebhookEvent:
    """A verified OpenPix webhook delivery.

    A dataclass rather than a :class:`BaseSchema`: this is the value handed
    to a route, not a wire DTO. ``BaseSchema`` sets ``use_enum_values=True``,
    which would store :attr:`event` as a bare ``str`` — and then the obvious
    ``event.event is OpenPixEventEnum.CHARGE_COMPLETED`` is **always false**,
    silently, on every delivery. It also skips re-validating a payload that
    was just parsed from JSON.

    Attributes:
        event_name (str): The ``event`` field exactly as delivered, kept
            even when it is not a known value.
        event (OpenPixEventEnum | None): The parsed event, or ``None`` when
            OpenPix sent something this SDK version does not know.
        payload (dict[str, Any]): The whole decoded body. Deliberately not
            modelled here — the 358 generated schemas live in the consuming
            service, so the caller validates the branch they care about
            (``ChargeSchema.model_validate(event.payload["charge"])``).
        body (bytes): The raw body, byte-for-byte as received, for logging
            or a second verification.
    """

    event_name: str
    event: OpenPixEventEnum | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    body: bytes = b""


__all__: list[str] = ["OpenPixWebhookEvent"]

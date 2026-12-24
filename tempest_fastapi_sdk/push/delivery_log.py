"""The seam between a push fan-out and whoever keeps a record of it.

:class:`~tempest_fastapi_sdk.push.DeviceService` hands its result to a
:class:`PushDeliveryLog` when one is configured. The SDK's implementation is
:class:`~tempest_fastapi_sdk.notifications.NotificationDeliveryLog`, one
table shared by every notification channel; the protocol lives here so the
push module does not depend on it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Mapping
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pydantic import JsonValue

    from tempest_fastapi_sdk.db.user_id import UserId
    from tempest_fastapi_sdk.push.schemas import PushFanoutResult


class PushDeliveryLog(Protocol):
    """Keeps what a fan-out did, device by device.

    An implementation writes on a connection of its own: it runs inside the
    caller's request, and a failed insert must neither roll the caller's
    transaction back nor join it.
    """

    def record_push(
        self,
        user_id: UserId,
        result: PushFanoutResult,
        /,
        *,
        kind: str | None = None,
        source: Mapping[str, JsonValue] | None = None,
    ) -> Awaitable[None]:
        """Record one fan-out.

        Args:
            user_id (UserId): The recipient.
            result (PushFanoutResult): What happened to each device. Empty
                when there was no device to deliver to, which is also worth
                recording.
            kind (str | None): The flow that sent it.
            source (Mapping[str, JsonValue] | None): What triggered it.

        Returns:
            Awaitable[None]: Completes when the record is written.
        """
        ...


__all__: list[str] = ["PushDeliveryLog"]

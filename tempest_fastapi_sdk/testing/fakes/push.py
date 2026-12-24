"""Push delivery that reaches nobody's phone.

The failure mode this replaces is not a slow test: it is a notification
arriving on a real device during development. And the branch worth testing —
a token that FCM has retired — is unreachable on purpose against the real
service, so here it is one call.
"""

from __future__ import annotations

from dataclasses import dataclass

from tempest_fastapi_sdk.push.schemas import (
    PushDevice,
    PushPayloadSchema,
    PushPlatformEnum,
)
from tempest_fastapi_sdk.testing.fakes._control import _Steerable


@dataclass(frozen=True, slots=True)
class SentPush:
    """One delivery this dispatcher accepted.

    Attributes:
        device (PushDevice): Where it would have gone.
        payload (PushPayloadSchema): What it would have carried.
        message_id (str | None): The id :meth:`FakePushDispatcher.send`
            returned for it.
    """

    device: PushDevice
    payload: PushPayloadSchema
    message_id: str | None = None


class FakePushDispatcher(_Steerable):
    """A ``PushDispatcher`` that appends to a list.

    Example:

        >>> from tempest_fastapi_sdk.push import PushPlatformEnum
        >>> dispatcher = FakePushDispatcher(platforms={PushPlatformEnum.WEB.value})
        >>> dispatcher.platforms
        frozenset({'web'})

    Attributes:
        platforms (frozenset[str]): Which platform values this dispatcher
            claims, matching the real dispatchers' attribute.
        sent (list[SentPush]): Deliveries accepted, in order.
        calls (list[str]): Methods that ran, in order.
    """

    def __init__(self, *, platforms: set[str] | None = None) -> None:
        """Start with nothing sent.

        Args:
            platforms (set[str] | None): Platform values to claim. Defaults
                to every platform the SDK models, so a fan-out over a mixed
                fleet is exercised without registering three fakes.
        """
        super().__init__()
        claimed = platforms or {platform.value for platform in PushPlatformEnum}
        self.platforms: frozenset[str] = frozenset(claimed)
        self.sent: list[SentPush] = []

    async def send(self, device: PushDevice, payload: PushPayloadSchema) -> str | None:
        """Record a delivery instead of performing one.

        Args:
            device (PushDevice): The target device.
            payload (PushPayloadSchema): The notification.

        Returns:
            str | None: A message id, unique within this fake (``fake-1``,
            ``fake-2``...), as FCM would issue.

        Raises:
            BaseException: Whatever :meth:`fail_next` queued — queue
                :class:`~tempest_fastapi_sdk.push.PushDeviceGoneError` to
                exercise the path that prunes a dead token.
        """
        self._record("send")
        message_id = f"fake-{len(self.sent) + 1}"
        self.sent.append(
            SentPush(device=device, payload=payload, message_id=message_id)
        )
        return message_id

    def sent_to(self, token: str) -> list[SentPush]:
        """Every delivery aimed at one device token.

        Args:
            token (str): The device token to filter by.

        Returns:
            list[SentPush]: Matching deliveries, in order. Empty when the
            token was never targeted — which is a passing assertion about
            nothing being sent, not an error.
        """
        return [item for item in self.sent if item.device.token == token]

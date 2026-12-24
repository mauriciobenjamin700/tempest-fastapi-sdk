"""Register devices, fan a notification out to them, prune the dead ones.

This is where web and mobile stop being two APIs. The caller says "notify
this user"; the service reads the user's devices, routes each one to the
transport that claims its platform, and deletes exactly the devices the
provider disowned — HTTP 404/410 on Web Push, ``UnregisteredError`` on
FCM. One rule, two vocabularies.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Generic, TypeVar, cast

from sqlalchemy.exc import SQLAlchemyError

from tempest_fastapi_sdk.api.redaction import redact_database_errors
from tempest_fastapi_sdk.db.device_token_model import BaseDeviceTokenModel
from tempest_fastapi_sdk.db.repository import BaseRepository
from tempest_fastapi_sdk.db.transaction import in_transaction
from tempest_fastapi_sdk.db.user_id import UserIdT
from tempest_fastapi_sdk.push.dispatcher import (
    PushDeviceGoneError,
    PushDispatcher,
    PushError,
    PushErrorCodeEnum,
)
from tempest_fastapi_sdk.push.schemas import (
    DeviceRegistrationSchema,
    PushDevice,
    PushFanoutResult,
    PushPayloadSchema,
    PushPlatformEnum,
    PushResult,
    mask_push_token,
)
from tempest_fastapi_sdk.push.transports.webpush import WebPushTransport
from tempest_fastapi_sdk.utils.datetime import utcnow
from tempest_fastapi_sdk.webpush.service import _refuse_undeliverable_endpoint

if TYPE_CHECKING:
    from pydantic import JsonValue

    from tempest_fastapi_sdk.push.delivery_log import PushDeliveryLog

logger = logging.getLogger(__name__)

DeviceModelT = TypeVar("DeviceModelT", bound=BaseDeviceTokenModel)


class DeviceService(Generic[DeviceModelT, UserIdT]):
    """Store devices and deliver notifications to a user's whole fleet.

    Generic over the concrete device model so it returns the project's own
    rows. Pair a :class:`BaseRepository` bound to that model with the
    transports the service actually wired: web only, mobile only, or both.

    Generic parameters:
        DeviceModelT: The concrete :class:`BaseDeviceTokenModel` subclass.
        UserIdT: The user primary key's type. ``UUID`` when omitted; write
            ``DeviceService[DeviceModel, int]`` for an integer key.

    Attributes:
        repository (BaseRepository[DeviceModelT]): Data access for the
            device table.
        transports (tuple[PushDispatcher, ...]): The configured transports,
            in the order they were given.
        delivery_log (PushDeliveryLog | None): Keeps what each fan-out did.
    """

    def __init__(
        self,
        repository: BaseRepository[DeviceModelT],
        transports: Iterable[PushDispatcher],
        *,
        delivery_log: PushDeliveryLog | None = None,
    ) -> None:
        """Initialize the service.

        Args:
            repository (BaseRepository[DeviceModelT]): Repository bound to
                the concrete device model.
            transports (Iterable[PushDispatcher]): Transports to route by
                platform. When two transports claim the same platform, the
                first one wins.
            delivery_log (PushDeliveryLog | None): Where :meth:`notify_user`
                records its result, such as a
                :class:`~tempest_fastapi_sdk.notifications.NotificationDeliveryLog`.
                ``None`` records nothing.
        """
        self.repository: BaseRepository[DeviceModelT] = repository
        self.transports: tuple[PushDispatcher, ...] = tuple(transports)
        self.delivery_log: PushDeliveryLog | None = delivery_log
        self._by_platform: dict[str, PushDispatcher] = {}
        for transport in self.transports:
            for platform in transport.platforms:
                self._by_platform.setdefault(platform, transport)

    def transport_for(self, platform: str) -> PushDispatcher | None:
        """Return the transport that delivers to ``platform``.

        Args:
            platform (str): A :class:`PushPlatformEnum` value.

        Returns:
            PushDispatcher | None: The transport, or ``None`` when the
            service wired none for that platform.
        """
        return self._by_platform.get(platform)

    async def register(
        self,
        user_id: UserIdT,
        registration: DeviceRegistrationSchema,
        *,
        transfer_ownership: bool = False,
    ) -> DeviceModelT:
        """Persist a device, idempotently keyed by ``token``.

        The same owner re-registering updates the existing row instead of
        creating a duplicate, and refreshes ``last_seen_at``.

        A token already registered to **another** account is left
        untouched (#632): knowing a token must not be enough to take a
        device from its owner. The row comes back unchanged and the
        routers answer exactly as for a new registration, so the call
        cannot tell whether the token belongs to someone else — the same
        rule :meth:`unregister` follows. A handset that changes hands is
        handled by the client: it unregisters on sign-out, before the next
        account registers; otherwise the previous account keeps the
        device.

        A ``web`` registration is checked first by the dispatcher of the
        :class:`~tempest_fastapi_sdk.push.WebPushTransport` that delivers
        to it (:meth:`~tempest_fastapi_sdk.webpush.WebPushDispatcher.check_endpoint`):
        an endpoint it would refuse raises
        :class:`~tempest_fastapi_sdk.exceptions.PushEndpointNotPublicException`
        and is not stored. A custom web transport is not consulted, and
        mobile tokens, which are not URLs, are never checked.

        Args:
            user_id (UserIdT): The user that owns the device.
            registration (DeviceRegistrationSchema): What the client sent.
            transfer_ownership (bool): Move a token registered to another
                account to ``user_id``. Off by default and never turned on
                by :func:`make_push_router` unless asked.

        Returns:
            DeviceModelT: The persisted row — created, updated, or, for a
            token of another account, the stored row unchanged. Never echo
            it to the requester.

        Raises:
            PushEndpointNotPublicException: When the web endpoint would be
                refused by the web transport's dispatcher (HTTP ``422``).
        """
        platform = (
            registration.platform.value
            if isinstance(registration.platform, PushPlatformEnum)
            else str(registration.platform)
        )
        web_transport = self.transport_for(PushPlatformEnum.WEB.value)
        if platform == PushPlatformEnum.WEB.value and isinstance(
            web_transport, WebPushTransport
        ):
            await _refuse_undeliverable_endpoint(
                web_transport.dispatcher, registration.token
            )
        existing = await self.repository.get_or_none({"token": registration.token})
        if existing is not None:
            if existing.user_id != user_id and not transfer_ownership:
                return existing
            existing.user_id = cast(Any, user_id)
            existing.platform = platform
            existing.p256dh = registration.p256dh
            existing.auth = registration.auth
            existing.expiration_time = registration.expiration_time
            existing.app_version = registration.app_version
            existing.last_seen_at = utcnow()
            return await self.repository.update(existing)

        row = self.repository.model(
            user_id=user_id,
            token=registration.token,
            platform=platform,
            p256dh=registration.p256dh,
            auth=registration.auth,
            expiration_time=registration.expiration_time,
            app_version=registration.app_version,
            last_seen_at=utcnow(),
        )
        return await self.repository.add(row)

    async def unregister(self, token: str, *, user_id: UserIdT | None = None) -> bool:
        """Remove the device with ``token``, if present.

        Idempotent: unregistering an unknown token is a no-op, and so is
        losing the row to another request that deleted it first.

        With ``user_id`` the delete is scoped to that owner: a row holding
        ``token`` that belongs to someone else is left untouched and the
        call answers ``False``, exactly as for an unknown token, so the
        caller cannot learn whether the token is registered to another
        account. Every request-driven path must pass it — the device token
        is a credential, and any authenticated account that learned one
        could otherwise cut another user's notifications. ``None`` keeps
        the unscoped delete for internal maintenance, such as pruning a
        token the transport disowned.

        Args:
            token (str): The device token / endpoint to drop.
            user_id (UserIdT | None): The owner the row must belong to.
                ``None`` deletes regardless of owner.

        Returns:
            bool: ``True`` when this call deleted a row, ``False`` when
            there was none to delete (unknown token, one owned by another
            user, or one another request deleted meanwhile).
        """
        filters: dict[str, Any] = {"token": token}
        if user_id is not None:
            filters["user_id"] = user_id
        existing = await self.repository.get_or_none(filters)
        if existing is None:
            return False
        try:
            await self.repository.delete(existing.id)
        except self.repository.not_found_exception:
            return False
        return True

    async def list_for_user(self, user_id: UserIdT) -> list[DeviceModelT]:
        """Return every stored device for a user.

        Args:
            user_id (UserIdT): The user whose devices to list.

        Returns:
            list[DeviceModelT]: The user's devices (``[]`` when none).
        """
        return await self.repository.list(filters={"user_id": user_id})

    async def notify_user(
        self,
        user_id: UserIdT,
        payload: PushPayloadSchema,
        *,
        exclude_tokens: Iterable[str] = (),
        platforms: Iterable[PushPlatformEnum | str] = (),
        kind: str | None = None,
        source: Mapping[str, JsonValue] | None = None,
        log_deliveries: bool = True,
    ) -> PushFanoutResult:
        """Deliver ``payload`` to every device the user registered.

        Deliveries run concurrently and **independently**: one device
        failing never stops the others, and the returned result says which
        devices took the notification, which were deleted, and which merely
        failed. Devices the provider disowned are removed from the store
        before returning, so dead rows never accumulate.

        With a ``delivery_log``, the result is recorded after the sends. A
        log that fails is reported in the application log and changes
        nothing else: the notifications already went out. Call this
        **after** the commit of whatever it announces: the log writes on a
        connection of its own, and a transaction still holding the
        recipient's row keeps this call waiting for the log's
        ``write_timeout``.

        A dead device that cannot be removed is reported in the application
        log and tried again on the next call. Inside a
        :func:`~tempest_fastapi_sdk.db.transaction` block the database error
        is raised instead, because it already undid the block.

        Args:
            user_id (UserIdT): The recipient.
            payload (PushPayloadSchema): The notification to deliver.
            exclude_tokens (Iterable[str]): Devices to skip entirely —
                typically the device that caused the event, which must not
                notify itself. Excluded devices are never contacted and
                never pruned.
            platforms (Iterable[PushPlatformEnum | str]): When non-empty,
                restrict the fan-out to these platforms (a web-only
                announcement, for instance). Empty means every platform.
            kind (str | None): The flow this push belongs to, for the log.
            source (Mapping[str, JsonValue] | None): What triggered it, for
                the log.
            log_deliveries (bool): ``False`` when the caller records the
                returned result itself.

        Returns:
            PushFanoutResult: One entry per targeted device, plus the
            devices no configured transport could reach.
        """
        result = await self._fan_out(user_id, payload, exclude_tokens, platforms)
        if self.delivery_log is not None and log_deliveries:
            try:
                await self.delivery_log.record_push(
                    user_id, result, kind=kind, source=source
                )
            except Exception as error:
                logger.error(
                    "Push deliveries of a fan-out were not recorded",
                    exc_info=redact_database_errors(error),
                )
        return result

    async def _fan_out(
        self,
        user_id: UserIdT,
        payload: PushPayloadSchema,
        exclude_tokens: Iterable[str],
        platforms: Iterable[PushPlatformEnum | str],
    ) -> PushFanoutResult:
        """Send to every targeted device and prune the disowned ones.

        Args:
            user_id (UserIdT): The recipient.
            payload (PushPayloadSchema): The notification to deliver.
            exclude_tokens (Iterable[str]): Devices to skip entirely.
            platforms (Iterable[PushPlatformEnum | str]): Platforms to
                restrict to; empty means every one.

        Returns:
            PushFanoutResult: What happened to each device.
        """
        rows = await self.list_for_user(user_id)
        excluded = set(exclude_tokens)
        wanted = {
            platform.value if isinstance(platform, PushPlatformEnum) else str(platform)
            for platform in platforms
        }
        targets = [
            row
            for row in rows
            if row.token not in excluded and (not wanted or row.platform in wanted)
        ]
        if not targets:
            return PushFanoutResult()

        deliverable: list[DeviceModelT] = []
        skipped: list[str] = []
        for row in targets:
            if self.transport_for(row.platform) is None:
                skipped.append(f"{row.platform}/{mask_push_token(row.token)}")
                continue
            deliverable.append(row)

        results = await asyncio.gather(
            *(self._deliver(row, payload) for row in deliverable)
        )
        gone = [
            row.token
            for row, result in zip(deliverable, results, strict=True)
            if result.pruned
        ]
        for token in gone:
            await self._prune(token)
        return PushFanoutResult(results=tuple(results), skipped=tuple(skipped))

    async def _prune(self, token: str) -> None:
        """Remove a disowned device without losing the fan-out's result.

        Args:
            token (str): The device's token.

        Raises:
            SQLAlchemyError: Only inside a ``transaction()`` block, whose
                work the failed statement took with it.
        """
        try:
            await self.unregister(token)
        except SQLAlchemyError as error:
            if in_transaction(self.repository.session):
                raise
            logger.error(
                "Push device %s was not removed",
                mask_push_token(token),
                exc_info=redact_database_errors(error),
            )

    async def _deliver(
        self, row: DeviceModelT, payload: PushPayloadSchema
    ) -> PushResult:
        """Deliver to one device and classify the outcome.

        A transport is expected to raise only :class:`PushError`, but one
        that lets anything else through (the bundled ``FCMTransport`` did,
        with ``google.auth``'s ``RefreshError``, until #1042) must still
        cost only its own device: the exception is logged with its
        traceback and the device is reported as failed, never pruned.

        Args:
            row (DeviceModelT): The stored device.
            payload (PushPayloadSchema): The notification to deliver.

        Returns:
            PushResult: Delivered, pruned, or failed — never an exception,
            because one device must not abort the fan-out.
        """
        device = self.to_device(row)
        transport = self._by_platform[row.platform]
        try:
            message_id = await transport.send(device, payload)
        except PushDeviceGoneError as error:
            logger.info(
                "Pruning push device %s (error_code=%s, status_code=%s)",
                device.masked_token,
                error.error_code,
                error.status_code,
            )
            return PushResult(
                platform=device.platform,
                masked_token=device.masked_token,
                delivered=False,
                pruned=True,
                error_code=error.error_code,
                status_code=error.status_code,
            )
        except PushError as error:
            logger.warning(
                "Push delivery failed for %s: %s", device.masked_token, error
            )
            return PushResult(
                platform=device.platform,
                masked_token=device.masked_token,
                delivered=False,
                error=str(error),
                error_code=error.error_code,
                status_code=error.status_code,
            )
        except Exception as error:
            logger.exception(
                "Push transport raised an unexpected error for %s",
                device.masked_token,
            )
            return PushResult(
                platform=device.platform,
                masked_token=device.masked_token,
                delivered=False,
                error=f"Push delivery failed for {device.masked_token}: "
                f"{type(error).__name__}",
                error_code=PushErrorCodeEnum.UNEXPECTED_ERROR.value,
            )
        return PushResult(
            platform=device.platform,
            masked_token=device.masked_token,
            delivered=True,
            message_id=message_id if isinstance(message_id, str) else None,
        )

    @staticmethod
    def to_device(row: BaseDeviceTokenModel) -> PushDevice:
        """Map a stored row onto the transport-facing device value.

        Args:
            row (BaseDeviceTokenModel): The persisted device.

        Returns:
            PushDevice: The same device as the transports see it.
        """
        return PushDevice(
            platform=PushPlatformEnum(row.platform),
            token=row.token,
            p256dh=row.p256dh,
            auth=row.auth,
            expiration_time=row.expiration_time,
        )


__all__: list[str] = [
    "DeviceService",
]

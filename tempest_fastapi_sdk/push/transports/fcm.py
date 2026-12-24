"""FCM transport — the mobile half of the unified module.

Delivers through ``firebase_admin.messaging``, reusing the credential and
the optional ``[firebase]`` extra that
:class:`tempest_fastapi_sdk.auth.FirebaseAuth` already loads. One service
account, one initialized app, two features.

Like every optional dependency in the SDK, ``firebase_admin`` is imported
inside the constructor, so ``import tempest_fastapi_sdk.push`` works with
the extra absent and only building an :class:`FCMTransport` needs it.
"""

from __future__ import annotations

import asyncio
import logging
import warnings
from typing import Any

from tempest_fastapi_sdk.auth.firebase import FirebaseAuth, FirebaseCredentialError
from tempest_fastapi_sdk.exceptions import IntegrationDisabledException
from tempest_fastapi_sdk.push.dispatcher import (
    PushDeviceGoneError,
    PushError,
    PushErrorCodeEnum,
)
from tempest_fastapi_sdk.push.schemas import (
    PushDevice,
    PushPayloadSchema,
    PushPlatformEnum,
)

logger = logging.getLogger(__name__)

_FCM_ERROR_TYPE: str = "type.googleapis.com/google.firebase.fcm.v1.FcmError"
"""``@type`` of the detail that carries FCM's own ``errorCode``."""

_MALFORMED_TOKEN_MESSAGE: str = "not a valid fcm registration token"
"""Part of the message FCM answers when the token itself is malformed.

The full sentence is "The registration token is not a valid FCM
registration token" (firebase-admin-java#1064). The structured alternative,
a ``fieldViolations`` entry on ``message.token``, is deliberately not used:
FCM has answered it for valid tokens when the payload was the problem
(firebase-admin-node#1224), and pruning on it would delete live devices.
"""


def _status_of(error: BaseException) -> int | None:
    """Read the HTTP status FCM answered with, when there was an answer.

    Args:
        error (BaseException): What ``messaging.send`` raised.

    Returns:
        int | None: The status, or ``None`` when no response came back.
    """
    status = getattr(getattr(error, "http_response", None), "status_code", None)
    return status if isinstance(status, int) else None


def _error_code_of(error: BaseException) -> str:
    """Name the failure in the provider's own vocabulary.

    FCM puts the precise code (``UNREGISTERED``, ``QUOTA_EXCEEDED``) in the
    ``details`` of the body and a generic RPC status (``NOT_FOUND``,
    ``RESOURCE_EXHAUSTED``) outside it; the exception only exposes the
    second as ``code``.

    Args:
        error (BaseException): What ``messaging.send`` raised.

    Returns:
        str: The FCM code when the body has one, else the exception's
        ``code``; ``NETWORK_ERROR`` when no response came back, and
        ``INVALID_ARGUMENT`` for the ``ValueError`` ``firebase-admin``
        raises before sending.
    """
    if isinstance(error, ValueError):
        return "INVALID_ARGUMENT"
    response = getattr(error, "http_response", None)
    if response is None:
        return PushErrorCodeEnum.NETWORK_ERROR.value
    try:
        details = response.json()["error"]["details"]
        for detail in details:
            if detail.get("@type") == _FCM_ERROR_TYPE:
                return str(detail["errorCode"])
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return str(getattr(error, "code", PushErrorCodeEnum.UNEXPECTED_ERROR.value))


def _require_firebase_messaging() -> tuple[Any, Any, Any]:
    """Import ``firebase_admin.messaging`` lazily.

    Returns:
        tuple[Any, Any, Any]: The ``firebase_admin`` module, its
        ``messaging`` submodule and its ``exceptions`` submodule.

    Raises:
        ImportError: When the optional ``[firebase]`` extra is missing.
    """
    try:
        import firebase_admin
        from firebase_admin import exceptions, messaging
    except ImportError as exc:
        raise ImportError(
            "FCM push requires the optional [firebase] extra. "
            "Install with: pip install tempest-fastapi-sdk[firebase]",
        ) from exc
    return firebase_admin, messaging, exceptions


class FCMTransport:
    """Deliver unified payloads to iOS and Android through FCM.

    The transport does not own a credential of its own. Pass the
    :class:`~tempest_fastapi_sdk.auth.FirebaseAuth` the service already
    built for ID token verification and both features share one
    initialized app; pass ``app`` to target a specific
    ``firebase_admin.App``; pass neither and the default app is used, so a
    service that calls ``firebase_admin.initialize_app()`` itself still
    works.

    Built on a :class:`~tempest_fastapi_sdk.auth.FirebaseAuth` whose
    integration is switched off (``FIREBASE_ENABLED=false``, so
    ``enabled=False``), the transport claims **no** platform and logs one
    warning when it is built: a
    :class:`~tempest_fastapi_sdk.push.DeviceService` routing through it
    skips every mobile device (reported in ``PushFanoutResult.skipped``)
    instead of failing the fan-out. Calling :meth:`send` on it directly
    raises ``IntegrationDisabledException``.

    Attributes:
        platforms (frozenset[str]): ``{"ios", "android"}``, or empty when
            the Firebase integration is switched off.
        dry_run (bool): When ``True``, FCM validates the message and
            reports the result without waking any device. Useful to prove
            wiring in staging without notifying real users.
    """

    platforms: frozenset[str] = frozenset(
        {PushPlatformEnum.IOS.value, PushPlatformEnum.ANDROID.value}
    )

    def __init__(
        self,
        *,
        auth: FirebaseAuth | None = None,
        app: Any | None = None,
        dry_run: bool = False,
    ) -> None:
        """Initialize the transport.

        Args:
            auth (FirebaseAuth | None): An authenticator whose initialized
                Firebase app should be reused. Takes precedence over
                ``app``.
            app (Any | None): An explicit ``firebase_admin.App``.
            dry_run (bool): Send messages in FCM's validate-only mode.

        Raises:
            ImportError: When the optional ``[firebase]`` extra is missing
                (not checked when ``auth`` is disabled).
            FirebaseCredentialError: When neither ``auth`` nor ``app`` was
                given and no default Firebase app has been initialized.
        """
        self.dry_run: bool = dry_run
        self.enabled: bool = auth is None or auth.enabled
        if not self.enabled:
            self.platforms = frozenset()
            self._messaging: Any = None
            self._exceptions: Any = None
            self._app: Any = None
            logger.warning(
                "FCM transport built with the Firebase integration switched "
                "off: mobile pushes are discarded",
                extra={"integration": "firebase"},
            )
            return
        firebase_admin, messaging, exceptions = _require_firebase_messaging()
        self._messaging = messaging
        self._exceptions = exceptions
        if auth is not None:
            self._app = auth.app
        elif app is not None:
            self._app = app
        else:
            try:
                self._app = firebase_admin.get_app()
            except ValueError as error:
                raise FirebaseCredentialError(
                    "No Firebase app is initialized: pass auth=FirebaseAuth(...), "
                    "pass app=, or call firebase_admin.initialize_app() first"
                ) from error

    def _build_message(self, device: PushDevice, payload: PushPayloadSchema) -> Any:
        """Map the unified payload onto an FCM message.

        Two measured details drive this mapping (``firebase-admin``
        7.5.0):

        * ``Message.token`` is marked deprecated in favour of ``fid``,
          but the two are **different wire fields** — ``token=`` encodes
          ``{"token": ...}`` and ``fid=`` encodes ``{"fid": ...}``. An FCM
          registration token belongs in ``token``, so that is what is used
          here and the per-message ``DeprecationWarning`` is suppressed
          rather than obeyed. ``tests/push/test_fcm.py`` asserts the
          serialized message still carries a ``token`` field.
        * ``data`` values must be strings. The payload schema already
          narrows the type, so nothing is coerced silently here.

        Args:
            device (PushDevice): The mobile device to deliver to.
            payload (PushPayloadSchema): The notification to deliver.

        Returns:
            Any: A ``firebase_admin.messaging.Message``.
        """
        messaging = self._messaging
        notification = None
        if payload.title or payload.body or payload.image:
            notification = messaging.Notification(
                title=payload.title,
                body=payload.body,
                image=payload.image,
            )
        android = None
        apns = None
        if payload.tag:
            android = messaging.AndroidConfig(collapse_key=payload.tag)
            apns = messaging.APNSConfig(headers={"apns-collapse-id": payload.tag})
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            return messaging.Message(
                token=device.token,
                notification=notification,
                data=dict(payload.data),
                android=android,
                apns=apns,
            )

    async def send(self, device: PushDevice, payload: PushPayloadSchema) -> str | None:
        """Deliver ``payload`` to a mobile device.

        ``messaging.send`` is a blocking HTTP call, so it runs in a worker
        thread, matching the SDK's async-first convention.

        Three answers mean "this device is gone": ``UnregisteredError``
        (the app was uninstalled or the token was rotated),
        ``SenderIdMismatchError`` (the token belongs to another project)
        and an ``InvalidArgumentError`` whose message says the registration
        token is not a valid one. Every other ``InvalidArgumentError`` keeps
        the device: FCM raises the same type for a malformed payload, and
        pruning on the type would delete an entire user's fleet the first
        time a notification body is wrong. A bad token FCM words any other
        way costs one failed attempt per fan-out until the client
        re-registers, which is the cheaper mistake.

        A credential Google refuses (``google.auth.exceptions.GoogleAuthError``:
        ``RefreshError`` for ``invalid_grant``, a revoked key or a skewed
        clock, ``TransportError`` when the token endpoint is unreachable)
        is the service's fault, not the device's: it becomes a
        :class:`PushError` and the token is kept. Before #1042 it escaped
        untyped and ``DeviceService.notify_user`` lost every device of the
        user, Web Push ones included. ``google-auth`` is a dependency of
        ``firebase-admin``, so the ``[firebase]`` extra that built this
        transport already installed it.

        Args:
            device (PushDevice): The mobile device to deliver to.
            payload (PushPayloadSchema): The notification to deliver.

        Returns:
            str | None: The message name FCM issued
            (``projects/<project>/messages/<id>``).

        Raises:
            IntegrationDisabledException: When the transport was built on a
                disabled ``FirebaseAuth``. A ``DeviceService`` never routes
                here in that case, because the transport claims no platform.
            PushDeviceGoneError: When FCM disowns the token.
            PushError: For any other delivery failure, a refused service
                account credential included.
        """
        if not self.enabled:
            raise IntegrationDisabledException("firebase")
        from google.auth.exceptions import GoogleAuthError, TransportError

        messaging = self._messaging
        message = self._build_message(device, payload)
        try:
            message_id = await asyncio.to_thread(
                messaging.send, message, self.dry_run, self._app
            )
        except (messaging.UnregisteredError, messaging.SenderIdMismatchError) as error:
            raise PushDeviceGoneError(
                f"FCM disowned {device.masked_token}",
                masked_token=device.masked_token,
                status_code=_status_of(error),
                error_code=_error_code_of(error),
            ) from error
        except GoogleAuthError as error:
            raise PushError(
                f"FCM credential refused while sending to {device.masked_token}: "
                f"{type(error).__name__}",
                masked_token=device.masked_token,
                error_code=(
                    PushErrorCodeEnum.NETWORK_ERROR.value
                    if isinstance(error, TransportError)
                    else PushErrorCodeEnum.CREDENTIAL_REFUSED.value
                ),
            ) from error
        except self._exceptions.InvalidArgumentError as error:
            gone = _MALFORMED_TOKEN_MESSAGE in str(error).lower()
            raise (PushDeviceGoneError if gone else PushError)(
                f"FCM delivery failed for {device.masked_token}: "
                f"{type(error).__name__}",
                masked_token=device.masked_token,
                status_code=_status_of(error),
                error_code=_error_code_of(error),
            ) from error
        except (self._exceptions.FirebaseError, ValueError) as error:
            raise PushError(
                f"FCM delivery failed for {device.masked_token}: "
                f"{type(error).__name__}",
                masked_token=device.masked_token,
                status_code=_status_of(error),
                error_code=_error_code_of(error),
            ) from error
        return str(message_id)


__all__: list[str] = [
    "FCMTransport",
]

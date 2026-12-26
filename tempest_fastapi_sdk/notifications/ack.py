"""The signed URL with which a client says it received a notification.

``delivered`` in the delivery log means the channel took the message: the
event entered the stream, or the push service accepted it. Only the client
knows whether it arrived. So the payload carries a URL, and the app or the
service worker calls it on arrival.

A service worker has no access token, so the URL is its own proof:

* **Key.** ``HMAC-SHA256(secret, label)``, with a label of this feature and
  never the raw secret, so the application secret can be reused and a
  signature made for another purpose does not verify here.
* **What the MAC covers.** The notification, the channel and the expiry, as
  a JSON array, so no value can lend characters to its neighbour.
* **What it grants.** Marking one notification received on one channel until
  it expires. It reads nothing.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import timedelta
from typing import TYPE_CHECKING, Final
from urllib.parse import quote
from uuid import UUID

from tempest_fastapi_sdk.utils._constant_time import constant_time_equal

if TYPE_CHECKING:
    from tempest_fastapi_sdk.notifications.schemas import NotificationMessage

DEFAULT_ACK_FIELD: Final[str] = "ack_url"
"""Name of the URL inside the payload's ``data``."""

DEFAULT_ACK_TTL: Final[timedelta] = timedelta(days=7)
"""How long an acknowledgement URL works.

Longer than a session on purpose: a phone that was off gets its push when it
comes back, and the URL inside it was signed when the push was sent."""

RESERVED_PAYLOAD_FIELDS: Final[frozenset[str]] = frozenset(
    {"kind", "notification_id", "url"}
)
"""What the push channel already writes in ``data``."""

_KEY_DERIVATION_LABEL: Final[bytes] = b"tempest-fastapi-sdk.notification-ack.v1"
"""Binds the key to this use of the application secret."""


class NotificationAckSigner:
    """Issue and check acknowledgement URLs.

    Give the same configuration to the channels, which put the URL in the
    payload, and to
    :func:`~tempest_fastapi_sdk.notifications.make_notifications_router`,
    which checks it. A worker that delivers needs the same ``secret`` as the
    API that answers. Changing the secret refuses every URL already sent.

    A channel of the project uses it too, with :meth:`data_for`.

    Attributes:
        url_prefix (str): Where the router answers, as the client reaches it.
        ttl (timedelta): How long a URL works.
        field (str): Name of the URL inside the payload's ``data``.
    """

    def __init__(
        self,
        secret: str | bytes,
        *,
        url_prefix: str = "/api/notifications",
        ttl: timedelta = DEFAULT_ACK_TTL,
        field: str = DEFAULT_ACK_FIELD,
    ) -> None:
        """Initialize the signer.

        Only the key derived for this use is kept, not ``secret``.

        Args:
            secret (str | bytes): The application secret. Strings are
                encoded as UTF-8.
            url_prefix (str): The router's address as the client reaches it.
                The default matches the router's default ``prefix`` and works
                when the page and the API share an origin; otherwise pass the
                full one, ``https://api.example.com/api/notifications``.
            ttl (timedelta): How long a URL works, at least one second.
            field (str): Name of the URL inside the payload's ``data``.

        Raises:
            ValueError: When ``secret`` is empty or only whitespace (an
                empty key makes every URL forgeable), ``ttl`` is under a
                second, or ``field`` is empty or a name the push payload
                already uses.
        """
        material: bytes = secret.encode("utf-8") if isinstance(secret, str) else secret
        if not material.strip():
            raise ValueError("secret must not be empty")
        if ttl < timedelta(seconds=1):
            raise ValueError("ttl must be at least one second")
        if not field or field in RESERVED_PAYLOAD_FIELDS:
            raise ValueError(
                f"field must be a name other than {sorted(RESERVED_PAYLOAD_FIELDS)}, "
                f"got {field!r}"
            )
        self.url_prefix: str = url_prefix.rstrip("/")
        self.ttl: timedelta = ttl
        self.field: str = field
        self._key: bytes = hmac.new(
            material, _KEY_DERIVATION_LABEL, hashlib.sha256
        ).digest()

    def __repr__(self) -> str:
        """Describe the signer without its key.

        Returns:
            str: The class, the prefix, the lifetime and the field.
        """
        return (
            f"{type(self).__name__}(url_prefix={self.url_prefix!r}, "
            f"ttl={self.ttl!r}, field={self.field!r})"
        )

    def _signature(self, notification_id: str, channel: str, expires: str) -> str:
        """Sign the three values, as the text that goes in the URL.

        Args:
            notification_id (str): The notification.
            channel (str): The channel.
            expires (str): Expiry, in Unix seconds.

        Returns:
            str: The whole HMAC-SHA256, URL-safe base64 without padding.
        """
        message: bytes = json.dumps([notification_id, channel, expires]).encode()
        digest: bytes = hmac.new(self._key, message, hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    def url(self, notification_id: UUID, channel: str) -> str:
        """Return the URL that confirms one notification on one channel.

        Args:
            notification_id (UUID): The notification.
            channel (str): The channel it goes out on.

        Returns:
            str: ``{url_prefix}/{id}/deliveries/{channel}/ack?exp=&sig=``.
        """
        expires: str = str(int(time.time() + self.ttl.total_seconds()))
        signature: str = self._signature(str(notification_id), channel, expires)
        return (
            f"{self.url_prefix}/{notification_id}/deliveries/"
            f"{quote(channel, safe='')}/ack?exp={expires}&sig={signature}"
        )

    def data_for(
        self, notification: NotificationMessage, channel: str
    ) -> dict[str, str]:
        """Return a notification's ``data`` with its URL in :attr:`field`.

        A value the sender put under the same name is replaced. A signal
        gets no URL: its record carries no notification id, so there would
        be nothing to mark.

        Args:
            notification (NotificationMessage): What is being delivered.
            channel (str): The channel delivering it.

        Returns:
            dict[str, str]: A new mapping; the notification is not changed.
        """
        if notification.is_signal:
            return dict(notification.data)
        return {**notification.data, self.field: self.url(notification.id, channel)}

    def verify(
        self, notification_id: str, channel: str, expires: str, signature: str
    ) -> bool:
        """Return whether a URL is one of ours and still works.

        Takes the raw text of the request. The signature is checked first,
        in constant time, and nothing is parsed before it: what follows only
        ever sees values this class wrote.

        Args:
            notification_id (str): From the path.
            channel (str): From the path, decoded.
            expires (str): The ``exp`` parameter.
            signature (str): The ``sig`` parameter.

        Returns:
            bool: ``False`` for anything altered, malformed or expired.
            Never raises.
        """
        expected: str = self._signature(notification_id, channel, expires)
        if not constant_time_equal(expected, signature):
            return False
        return time.time() < int(expires)


__all__: list[str] = [
    "DEFAULT_ACK_FIELD",
    "DEFAULT_ACK_TTL",
    "RESERVED_PAYLOAD_FIELDS",
    "NotificationAckSigner",
]

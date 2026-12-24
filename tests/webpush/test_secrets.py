"""What a subscriber hands over stays out of the ``repr`` and of the log.

The push endpoint is a capability URL (whoever has it can post to the device)
and ``auth`` is the client's authentication secret. Both go through the SDK's
own names here, so the re-export is what is being checked.
"""

from __future__ import annotations

import logging

import pytest

pytest.importorskip("pywebpush")

from tempest_fastapi_sdk.webpush import (
    WebPushDispatcher,
    WebPushEndpointRefusedError,
    WebPushKeysSchema,
    WebPushSubscriptionSchema,
)

ENDPOINT: str = "https://fcm.googleapis.com/fcm/send/device-token"
"""An endpoint whose last segment is the device's capability."""


def _subscription(endpoint: str) -> WebPushSubscriptionSchema:
    """Build a subscription for ``endpoint``.

    Args:
        endpoint (str): The push endpoint.

    Returns:
        WebPushSubscriptionSchema: The subscription.
    """
    return WebPushSubscriptionSchema(
        endpoint=endpoint,
        keys=WebPushKeysSchema(p256dh="public-point", auth="auth-secret"),
    )


def test_the_repr_hides_the_endpoint_and_the_auth_secret() -> None:
    subscription = _subscription(ENDPOINT)
    for text in (repr(subscription), str(subscription), repr([subscription])):
        assert "device-token" not in text
        assert "auth-secret" not in text
        assert "public-point" in text
    assert subscription.model_dump(by_alias=True)["endpoint"] == ENDPOINT
    assert subscription.keys.auth == "auth-secret"


async def test_credentials_in_the_endpoint_are_not_in_the_message() -> None:
    dispatcher = WebPushDispatcher(
        "private", vapid_subject="mailto:ops@example.com", allow_private_networks=True
    )
    with pytest.raises(WebPushEndpointRefusedError) as caught:
        await dispatcher.check_endpoint("https://user:hunter2@push.example/x")
    assert "hunter2" not in str(caught.value)
    assert "push.example/" in str(caught.value)


async def test_credentials_in_the_endpoint_are_not_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def resolver(host: str) -> list[str]:
        """Fail like a host that does not exist.

        Args:
            host (str): The hostname being resolved.

        Raises:
            OSError: Always.
        """
        raise OSError("no such host")

    dispatcher = WebPushDispatcher(
        "private", vapid_subject="mailto:ops@example.com", resolver=resolver
    )
    endpoint = "https://user:hunter2@push.example/device-token"
    with caplog.at_level(logging.DEBUG):
        gone = await dispatcher.send_many([_subscription(endpoint)], "x")

    assert gone == []
    assert "Web Push send failed for push.example/" in caplog.text
    assert "hunter2" not in caplog.text
    assert "device-token" not in caplog.text

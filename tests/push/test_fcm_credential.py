"""A refused FCM credential costs only the mobile devices (#1042).

Before the fix, ``google.auth.exceptions.RefreshError`` (``invalid_grant``,
a revoked key, a skewed clock) escaped ``FCMTransport.send`` untyped, then
``DeviceService._deliver``, and the ``asyncio.gather`` in ``notify_user``
lost every device of the user, Web Push ones included. The credential here
is a real service account whose ``token_uri`` points at a loopback server
answering ``400 invalid_grant``, so the real ``google-auth`` refresh runs and
nothing reaches Google.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

firebase_admin = pytest.importorskip(
    "firebase_admin", reason="needs the optional [firebase] extra"
)

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from firebase_admin import credentials  # noqa: E402

from tempest_fastapi_sdk.push import (  # noqa: E402
    FCMTransport,
    PushDevice,
    PushDeviceGoneError,
    PushError,
    PushPayloadSchema,
    PushPlatformEnum,
)
from tests._seed import seed_users  # noqa: E402
from tests.push.test_service import (  # noqa: E402
    _DeviceUser,
    _RecordingTransport,
    _register_fleet,
    _service,
)


class _InvalidGrantHandler(BaseHTTPRequestHandler):
    """OAuth token endpoint that refuses every grant."""

    def do_POST(self) -> None:
        """Answer ``400 {"error": "invalid_grant"}``."""
        self.rfile.read(int(self.headers.get("content-length", "0")))
        body = json.dumps(
            {"error": "invalid_grant", "error_description": "revoked"}
        ).encode()
        self.send_response(400)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Keep the test output quiet.

        Args:
            format (str): The log format.
            *args (Any): The format arguments.
        """


@pytest.fixture(scope="module")
def refused_app() -> Iterator[Any]:
    """Yield a Firebase app whose credential the token endpoint refuses.

    Yields:
        Any: A ``firebase_admin.App`` bound to the refusing credential.
    """
    server = HTTPServer(("127.0.0.1", 0), _InvalidGrantHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    credential = credentials.Certificate(
        {
            "type": "service_account",
            "project_id": "tempest-test",
            "private_key_id": "test-key",
            "private_key": pem,
            "client_email": "push@tempest-test.iam.gserviceaccount.com",
            "client_id": "1",
            "token_uri": f"http://127.0.0.1:{server.server_port}/token",
        }
    )
    app = firebase_admin.initialize_app(credential, name=f"refused-{uuid4().hex}")
    yield app
    firebase_admin.delete_app(app)
    server.shutdown()
    server.server_close()


class TestRefusedCredential:
    async def test_send_raises_a_push_error_not_a_prune(self, refused_app: Any) -> None:
        """The refusal is typed, and the token is not blamed for it."""
        device = PushDevice(platform=PushPlatformEnum.ANDROID, token="fcm-token-1")

        with pytest.raises(PushError) as error:
            await FCMTransport(app=refused_app).send(
                device, PushPayloadSchema(title="hi")
            )

        assert not isinstance(error.value, PushDeviceGoneError)
        assert "RefreshError" in str(error.value)
        assert "fcm-token-1" not in str(error.value)

    async def test_web_devices_still_receive_and_mobile_rows_are_kept(
        self, session: AsyncSession, refused_app: Any
    ) -> None:
        """``notify_user`` reports the mobile failures and delivers the web one."""
        web = _RecordingTransport({"web"})
        service = _service(session, web, FCMTransport(app=refused_app))
        (user_id,) = await seed_users(session, _DeviceUser, 1)
        await _register_fleet(service, user_id)

        result = await service.notify_user(user_id, PushPayloadSchema(title="hi"))

        assert web.sent == ["https://push.example/web-1"]
        assert result.delivered == 1
        assert len(result.failed) == 2
        errors = [entry.error or "" for entry in result.results if not entry.delivered]
        assert len(errors) == 2
        assert all("RefreshError" in error for error in errors)
        assert result.pruned == ()
        assert len(await service.list_for_user(user_id)) == 3


class _ExplodingTransport:
    """Transport that breaks the contract by raising a non-``PushError``.

    Attributes:
        platforms (frozenset[str]): The mobile platforms.
    """

    platforms: frozenset[str] = frozenset({"ios", "android"})

    async def send(self, device: PushDevice, payload: PushPayloadSchema) -> None:
        """Fail with an exception no transport should let through.

        Args:
            device (PushDevice): The target device.
            payload (PushPayloadSchema): The notification.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("transport bug")


class TestContractBreakingTransport:
    async def test_costs_only_its_own_devices(self, session: AsyncSession) -> None:
        """Any exception from a transport stays with the device it hit."""
        web = _RecordingTransport({"web"})
        service = _service(session, web, _ExplodingTransport())
        (user_id,) = await seed_users(session, _DeviceUser, 1)
        await _register_fleet(service, user_id)

        result = await service.notify_user(user_id, PushPayloadSchema(title="hi"))

        assert web.sent == ["https://push.example/web-1"]
        assert result.delivered == 1
        assert len(result.failed) == 2
        errors = [entry.error or "" for entry in result.results if not entry.delivered]
        assert len(errors) == 2
        assert all("RuntimeError" in error for error in errors)
        assert len(await service.list_for_user(user_id)) == 3

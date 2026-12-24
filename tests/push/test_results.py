"""What the provider answered survives to ``PushResult`` (#1192).

The FCM half runs the real ``firebase-admin`` HTTP client against a
loopback server standing in for both Google endpoints, because the question
is whether the library keeps what the body says: ``InvalidArgumentError`` is
the same type for a malformed token and for a malformed payload, and only
the server's sentence tells them apart. The bodies are the ones reported in
firebase-admin-java#1064 (malformed token) and firebase-admin-node#1224
(payload problem on a valid token).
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
from firebase_admin import credentials, messaging  # noqa: E402

from tempest_fastapi_sdk.push import (  # noqa: E402
    DeviceRegistrationSchema,
    DeviceService,
    FCMTransport,
    PushDevice,
    PushDeviceGoneError,
    PushError,
    PushErrorCodeEnum,
    PushPayloadSchema,
    PushPlatformEnum,
    PushResult,
    WebPushTransport,
)
from tempest_fastapi_sdk.testing.fakes import FakePushDispatcher  # noqa: E402
from tempest_fastapi_sdk.webpush import WebPushGoneError  # noqa: E402
from tempest_fastapi_sdk.webpush.dispatcher import (  # noqa: E402
    WebPushConfigurationError,
    WebPushEndpointRefusedError,
    WebPushError,
)
from tests._seed import seed_users  # noqa: E402
from tests.push.test_service import _DeviceUser, _service  # noqa: E402
from tests.push.test_transports import WEB_DEVICE, _StubWebPushDispatcher  # noqa: E402

FCM_ERROR: str = "type.googleapis.com/google.firebase.fcm.v1.FcmError"
MESSAGE_ID: str = "projects/tempest-test/messages/0:1500415314455276"


def _refusal(
    code: int, message: str, status: str, *details: dict[str, Any]
) -> tuple[int, dict[str, Any]]:
    """Build an FCM v1 error answer.

    Args:
        code (int): HTTP status.
        message (str): The server's sentence.
        status (str): The RPC status name.
        *details (dict[str, Any]): Entries of ``error.details``.

    Returns:
        tuple[int, dict[str, Any]]: Status and JSON body.
    """
    return code, {
        "error": {
            "code": code,
            "message": message,
            "status": status,
            "details": list(details),
        }
    }


def _fcm(code: str) -> dict[str, Any]:
    """Build the detail that carries FCM's own code.

    Args:
        code (str): The FCM error code.

    Returns:
        dict[str, Any]: One ``details`` entry.
    """
    return {"@type": FCM_ERROR, "errorCode": code}


ACCEPTED: tuple[int, dict[str, Any]] = (200, {"name": MESSAGE_ID})
MALFORMED_TOKEN = _refusal(
    400,
    "The registration token is not a valid FCM registration token",
    "INVALID_ARGUMENT",
    _fcm("INVALID_ARGUMENT"),
)
INVALID_PAYLOAD = _refusal(
    400,
    "Request contains an invalid argument.",
    "INVALID_ARGUMENT",
    _fcm("INVALID_ARGUMENT"),
    {
        "@type": "type.googleapis.com/google.rpc.BadRequest",
        "fieldViolations": [
            {"field": "message.token", "description": "Invalid registration token"}
        ],
    },
)
UNREGISTERED = _refusal(
    404, "Requested entity was not found.", "NOT_FOUND", _fcm("UNREGISTERED")
)
UNAUTHENTICATED = _refusal(
    401, "Request had invalid authentication credentials.", "UNAUTHENTICATED"
)


class _FcmServer(HTTPServer):
    """Loopback stand-in for the OAuth token and FCM send endpoints.

    Attributes:
        answer (tuple[int, dict[str, Any]]): What ``messages:send`` answers.
    """

    answer: tuple[int, dict[str, Any]] = ACCEPTED


class _FcmHandler(BaseHTTPRequestHandler):
    """Grant every token request; answer every send as configured."""

    def do_POST(self) -> None:
        """Answer the token endpoint or the send endpoint."""
        self.rfile.read(int(self.headers.get("content-length", "0")))
        server = self.server
        assert isinstance(server, _FcmServer)
        status, body = (
            (200, {"access_token": "x", "expires_in": 3600, "token_type": "Bearer"})
            if self.path == "/token"
            else server.answer
        )
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: Any) -> None:
        """Keep the test output quiet.

        Args:
            format (str): The log format.
            *args (Any): The format arguments.
        """


@pytest.fixture
def fcm_server() -> Iterator[_FcmServer]:
    """Yield the running loopback server.

    Yields:
        _FcmServer: The server; set ``answer`` to choose the outcome.
    """
    server = _FcmServer(("127.0.0.1", 0), _FcmHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def fcm(fcm_server: _FcmServer, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Yield an ``FCMTransport`` whose HTTP goes to the loopback server.

    Args:
        fcm_server (_FcmServer): The server.
        monkeypatch (pytest.MonkeyPatch): Points the FCM URL at it.

    Yields:
        Any: The transport.
    """
    base = f"http://127.0.0.1:{fcm_server.server_port}"
    monkeypatch.setattr(
        messaging._MessagingService, "FCM_URL", base + "/v1/projects/{0}/messages:send"
    )
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    app = firebase_admin.initialize_app(
        credentials.Certificate(
            {
                "type": "service_account",
                "project_id": "tempest-test",
                "private_key_id": "test-key",
                "private_key": key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                ).decode(),
                "client_email": "push@tempest-test.iam.gserviceaccount.com",
                "client_id": "1",
                "token_uri": f"{base}/token",
            }
        ),
        name=f"results-{uuid4().hex}",
    )
    yield FCMTransport(app=app)
    firebase_admin.delete_app(app)


async def _send_to_one_phone(
    session: AsyncSession, transport: Any
) -> tuple[PushResult, int]:
    """Notify a user with one phone and count what is left of the fleet.

    Args:
        session (AsyncSession): The test session.
        transport (Any): The transport under test.

    Returns:
        tuple[PushResult, int]: The one result, and the devices still
        stored afterwards.
    """
    service: DeviceService[Any] = _service(session, transport)
    (user_id,) = await seed_users(session, _DeviceUser, 1)
    await service.register(
        user_id,
        DeviceRegistrationSchema(token="phone-1", platform=PushPlatformEnum.ANDROID),
    )
    outcome = await service.notify_user(user_id, PushPayloadSchema(title="hi"))
    (result,) = outcome.results
    return result, len(await service.list_for_user(user_id))


class TestFcmOutcomes:
    async def test_accepted_keeps_the_message_id(
        self, session: AsyncSession, fcm: Any
    ) -> None:
        """The name FCM issues reaches the caller."""
        result, left = await _send_to_one_phone(session, fcm)

        assert result.delivered is True
        assert result.message_id == MESSAGE_ID
        assert (result.error_code, result.status_code) == (None, None)
        assert left == 1

    @pytest.mark.parametrize(
        ("answer", "code", "status", "pruned"),
        [
            (UNREGISTERED, "UNREGISTERED", 404, True),
            (MALFORMED_TOKEN, "INVALID_ARGUMENT", 400, True),
            (INVALID_PAYLOAD, "INVALID_ARGUMENT", 400, False),
            (UNAUTHENTICATED, "UNAUTHENTICATED", 401, False),
        ],
        ids=["dead-token", "malformed-token", "invalid-payload", "refused-credential"],
    )
    async def test_refusals(
        self,
        session: AsyncSession,
        fcm: Any,
        fcm_server: _FcmServer,
        answer: tuple[int, dict[str, Any]],
        code: str,
        status: int,
        pruned: bool,
    ) -> None:
        """Each refusal is told apart, and only a dead token is removed."""
        fcm_server.answer = answer

        result, left = await _send_to_one_phone(session, fcm)

        assert result.delivered is False
        assert result.message_id is None
        assert (result.error_code, result.status_code) == (code, status)
        assert result.pruned is pruned
        assert left == (0 if pruned else 1)

    async def test_no_answer_is_a_network_error(
        self,
        session: AsyncSession,
        fcm: Any,
        fcm_server: _FcmServer,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The token was granted, then the send endpoint refused to connect."""
        with HTTPServer(("127.0.0.1", 0), _FcmHandler) as closed:
            port = closed.server_port
        monkeypatch.setattr(
            messaging._MessagingService, "FCM_URL", f"http://127.0.0.1:{port}/{{0}}"
        )

        result, left = await _send_to_one_phone(session, fcm)

        assert result.error_code == PushErrorCodeEnum.NETWORK_ERROR
        assert result.status_code is None
        assert left == 1


class TestWebPushOutcomes:
    @pytest.mark.parametrize(
        ("error", "code", "status"),
        [
            (WebPushGoneError("gone", status_code=410), None, 410),
            (WebPushGoneError("bad keys"), "UNUSABLE_KEYS", None),
            (WebPushError("too large", status_code=413), None, 413),
            (WebPushError("vapid", status_code=403), None, 403),
            (WebPushError("timeout"), "NETWORK_ERROR", None),
            (WebPushConfigurationError("sub"), "CREDENTIAL_REFUSED", None),
            (
                WebPushEndpointRefusedError("private", permanent=True),
                "ENDPOINT_REFUSED",
                None,
            ),
            (
                WebPushEndpointRefusedError("private", permanent=False),
                "ENDPOINT_REFUSED",
                None,
            ),
        ],
    )
    async def test_status_and_code(
        self, error: WebPushError, code: str | None, status: int | None
    ) -> None:
        """An answer keeps its status; silence gets a code of the SDK."""
        transport = WebPushTransport(_StubWebPushDispatcher(error))

        with pytest.raises(PushError) as raised:
            await transport.send(WEB_DEVICE, PushPayloadSchema(title="Hi"))

        assert (raised.value.error_code, raised.value.status_code) == (code, status)

    async def test_missing_keys(self) -> None:
        """A web row without its keys is named, not just refused."""
        device = PushDevice(platform=PushPlatformEnum.WEB, token="https://push.example")

        with pytest.raises(PushError) as raised:
            await WebPushTransport(_StubWebPushDispatcher()).send(
                device, PushPayloadSchema(title="Hi")
            )

        assert raised.value.error_code == PushErrorCodeEnum.UNUSABLE_KEYS


class _SilentTransport:
    """A third-party transport written before ``send`` returned an id."""

    platforms: frozenset[str] = frozenset({"ios", "android"})

    async def send(self, device: PushDevice, payload: PushPayloadSchema) -> None:
        """Accept the delivery and return nothing.

        Args:
            device (PushDevice): The target device.
            payload (PushPayloadSchema): The notification.
        """


class _BrokenTransport(_SilentTransport):
    """A transport that lets an untyped exception through."""

    async def send(self, device: PushDevice, payload: PushPayloadSchema) -> None:
        """Fail outside the contract.

        Args:
            device (PushDevice): The target device.
            payload (PushPayloadSchema): The notification.

        Raises:
            KeyError: Always.
        """
        raise KeyError("boom")


class TestOtherTransports:
    async def test_returning_none_still_counts_as_delivered(
        self, session: AsyncSession
    ) -> None:
        """No id is a transport that issues none, not a failure."""
        result, _ = await _send_to_one_phone(session, _SilentTransport())

        assert result.delivered is True
        assert result.message_id is None

    async def test_an_untyped_exception_is_named(self, session: AsyncSession) -> None:
        """It costs one device and says the transport broke its contract."""
        result, left = await _send_to_one_phone(session, _BrokenTransport())

        assert result.error_code == PushErrorCodeEnum.UNEXPECTED_ERROR
        assert left == 1

    async def test_the_fake_issues_ids_and_carries_codes(
        self, session: AsyncSession
    ) -> None:
        """The fake reports the same fields the real transports do."""
        fake = FakePushDispatcher()
        accepted, _ = await _send_to_one_phone(session, fake)
        fake.fail_next(
            PushDeviceGoneError("gone", status_code=404, error_code="UNREGISTERED")
        )
        device = PushDevice(platform=PushPlatformEnum.IOS, token="phone-1")

        with pytest.raises(PushDeviceGoneError) as raised:
            await fake.send(device, PushPayloadSchema(title="hi"))

        assert accepted.message_id == fake.sent[0].message_id == "fake-1"
        assert raised.value.error_code == "UNREGISTERED"

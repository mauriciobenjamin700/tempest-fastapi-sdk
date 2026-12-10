"""Tests for ``make_sentry_before_send``.

The end-to-end class runs the real ``sentry-sdk`` with stack-frame
variables on and reads the event off a transport, so what is asserted is
what would have left the process.
"""

from collections.abc import Callable, Iterator
from typing import ClassVar

import pytest
import sentry_sdk
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from tempest_fastapi_sdk.core import (
    SENTRY_FILTERED,
    RedactionPolicy,
    make_sentry_before_send,
)

JWT: str = (
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ."
    "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
)


class TestCallback:
    """The callback on hand-built events."""

    def test_returns_same_event(self) -> None:
        """
        Cenário: evento com uma mensagem carregando Bearer
        Esperado: volta o mesmo dict, com o marcador do Sentry
        """
        event: dict[str, object] = {"message": f"Authorization: Bearer {JWT}"}

        result = make_sentry_before_send()(event, {})

        assert result is event
        assert event["message"] == f"Authorization: {SENTRY_FILTERED}"

    def test_secret_keys_in_default_policy(self) -> None:
        """
        Cenário: secret key da RevenueCat e da Stripe num breadcrumb
        Esperado: as duas viram [Filtered]
        """
        event: dict[str, object] = {
            "breadcrumbs": {
                "values": [{"message": "sk_AbCdEf1234567890 and sk_live_51AbCdEf0123"}]
            }
        }

        make_sentry_before_send()(event, {})

        assert event["breadcrumbs"] == {
            "values": [{"message": f"{SENTRY_FILTERED} and {SENTRY_FILTERED}"}]
        }

    def test_meta_is_left_alone(self) -> None:
        """
        Cenário: _meta do sentry-sdk 2.x anotando uma variável chamada token
        Esperado: a anotação continua dict; a variável em si é redigida
        """
        annotation = {"": {"rem": [["!config", "s"]]}}
        event: dict[str, object] = {
            "extra": {"token": "abc"},
            "_meta": {"extra": {"token": annotation}},
        }

        make_sentry_before_send()(event, {})

        assert event["extra"] == {"token": SENTRY_FILTERED}
        assert event["_meta"] == {"extra": {"token": annotation}}

    def test_custom_policy(self) -> None:
        """
        Cenário: política com chave extra e marcador próprio
        Esperado: a política passada é a que roda
        """
        before_send = make_sentry_before_send(
            RedactionPolicy(extra_keys={"cpf"}, replacement="***")
        )
        event: dict[str, object] = {"extra": {"cpf": "123", "jwt": JWT}}

        before_send(event, {})

        assert event["extra"] == {"cpf": "***", "jwt": "***"}


class _Capture(Transport):
    """A transport that keeps the event payloads instead of sending them."""

    events: ClassVar[list[dict[str, object]]] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        """Keep every event item of ``envelope``.

        Args:
            envelope (Envelope): What the client would have sent.
        """
        for item in envelope.items:
            if item.type == "event" and item.payload.json is not None:
                _Capture.events.append(item.payload.json)


@pytest.fixture
def capture_sentry() -> Iterator[Callable[[bool], dict[str, object]]]:
    """Run a request handler failure through a real Sentry client.

    Stack-frame variables are left at ``sentry-sdk``'s default, which
    collects them in 2.x and 3.x alike.

    Yields:
        Callable[[bool], dict[str, object]]: Takes whether to install the
        callback and returns the event the transport received.
    """

    def run(redact: bool) -> dict[str, object]:
        _Capture.events.clear()
        sentry_sdk.init(
            dsn="http://key@localhost/1",
            transport=_Capture,
            auto_enabling_integrations=False,
            before_send=make_sentry_before_send() if redact else None,
        )

        def handler() -> None:
            scope = {
                "type": "http",
                "headers": [
                    (b"host", b"api.example.com"),
                    (b"authorization", f"Bearer {JWT}".encode()),
                ],
                "state": {"a": {"b": "ok"}},
            }
            raise RuntimeError(f"failed for {scope['type']}")

        try:
            handler()
        except RuntimeError:
            sentry_sdk.capture_exception()
        sentry_sdk.flush()
        assert len(_Capture.events) == 1
        return _Capture.events[0]

    yield run
    sentry_sdk.get_client().close()
    sentry_sdk.init(auto_enabling_integrations=False)


def _handler_vars(event: dict[str, object]) -> dict[str, object]:
    """Return the ``vars`` of the frame that raised.

    Args:
        event (dict[str, object]): The event as sent.

    Returns:
        dict[str, object]: The innermost frame's variables.
    """
    exception = event["exception"]
    assert isinstance(exception, dict)
    frames = exception["values"][0]["stacktrace"]["frames"]
    variables = frames[-1]["vars"]
    assert isinstance(variables, dict)
    return variables


class TestRealSentry:
    """What ``sentry-sdk`` sends with and without the callback."""

    def test_without_callback_token_leaks(
        self, capture_sentry: Callable[[bool], dict[str, object]]
    ) -> None:
        """
        Cenário: headers do ASGI nos vars do frame, sem before_send
        Esperado: o JWT sai em texto puro — o vazamento que justifica o callback
        """
        event = capture_sentry(False)

        assert JWT in str(_handler_vars(event))

    def test_with_callback_token_filtered(
        self, capture_sentry: Callable[[bool], dict[str, object]]
    ) -> None:
        """
        Cenário: o mesmo erro com make_sentry_before_send
        Esperado: o JWT some, o nome do header e o host ficam, o dict
            aninhado continua dict
        """
        event = capture_sentry(True)

        variables = _handler_vars(event)
        scope = variables["scope"]
        assert isinstance(scope, dict)
        assert JWT not in str(event)
        assert scope["headers"] == [
            ["b'host'", "b'api.example.com'"],
            ["b'authorization'", f"b'Bearer {SENTRY_FILTERED}'"],
        ]
        assert scope["state"] == {"a": {"b": "'ok'"}}

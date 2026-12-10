"""Login, envelope and TLS rules of EmailUtils, measured over a real socket.

Both send paths are driven against :class:`TinySMTP`, which records every
command line, so the assertions are about what crossed the wire: whether an
``AUTH`` went out, what ``RCPT TO`` carried, whether ``MAIL FROM`` asked for
``SMTPUTF8``.
"""

import base64
from collections.abc import AsyncIterator, Awaitable, Callable
from email import message_from_bytes
from email.header import decode_header, make_header
from typing import Any

import aiosmtplib
import pytest

import tempest_fastapi_sdk.utils.email as email_module
from tempest_fastapi_sdk.exceptions import EmailDeliveryException
from tempest_fastapi_sdk.utils import EmailUtils
from tests.utils.smtp_server import TinySMTP

Sender = Callable[[EmailUtils, str], Awaitable[None]]
"""Deliver one message to one address through one of the two send paths."""


async def _via_send(mailer: EmailUtils, to: str) -> None:
    """Deliver through :meth:`EmailUtils.send`.

    Args:
        mailer (EmailUtils): The mailer under test.
        to (str): The recipient.
    """
    await mailer.send(to, "Oi", "corpo")


async def _via_send_many(mailer: EmailUtils, to: str) -> None:
    """Deliver through :meth:`EmailUtils.send_many`, failing on any refusal.

    Args:
        mailer (EmailUtils): The mailer under test.
        to (str): The recipient.
    """
    report = await mailer.send_many([to], "Oi", "corpo")
    assert report.delivered == 1, report


PATHS: list[Any] = [
    pytest.param(_via_send, id="send"),
    pytest.param(_via_send_many, id="send_many"),
]


@pytest.fixture
async def serve() -> AsyncIterator[Callable[..., Awaitable[TinySMTP]]]:
    """Start TinySMTP servers on demand and stop them all at teardown.

    Yields:
        Callable[..., Awaitable[TinySMTP]]: Starts a server with the given
        ``extensions``.
    """
    servers: list[TinySMTP] = []

    async def start(*extensions: str) -> TinySMTP:
        server = TinySMTP(extensions=extensions)
        await server.start()
        servers.append(server)
        return server

    yield start
    for server in servers:
        await server.stop()


def _commands(server: TinySMTP, verb: str) -> list[str]:
    """Return the command lines that start with ``verb``.

    Args:
        server (TinySMTP): The server that recorded them.
        verb (str): Command prefix, e.g. ``"AUTH"``.

    Returns:
        list[str]: Matching lines, in order.
    """
    return [c for c in server.commands if c.upper().startswith(verb)]


class TestOneLoginRule:
    """``send`` and ``send_many`` log in under the same rule (#985)."""

    @pytest.mark.parametrize("deliver", PATHS)
    async def test_username_without_password_logs_in_on_both_paths(
        self, serve: Callable[..., Awaitable[TinySMTP]], deliver: Sender
    ) -> None:
        """aiosmtplib logs in with ``password or ""``; ``send_many`` skipped it."""
        server = await serve("AUTH PLAIN")
        mailer = EmailUtils(
            "127.0.0.1",
            server.port,
            from_addr="bot@acme.com",
            username="apikey",
            use_starttls=False,
        )
        await deliver(mailer, "bia@acme.com")
        (auth,) = _commands(server, "AUTH")
        assert base64.b64decode(auth.split()[-1]) == b"\0apikey\0"

    @pytest.mark.parametrize("deliver", PATHS)
    async def test_no_username_sends_no_auth(
        self, serve: Callable[..., Awaitable[TinySMTP]], deliver: Sender
    ) -> None:
        server = await serve("AUTH PLAIN")
        mailer = EmailUtils(
            "127.0.0.1",
            server.port,
            from_addr="bot@acme.com",
            password="orphan",
            use_starttls=False,
        )
        await deliver(mailer, "bia@acme.com")
        assert _commands(server, "AUTH") == []


class TestNonASCIIDisplayName:
    """A display name is a header matter; only an address needs SMTPUTF8 (#985)."""

    @pytest.mark.parametrize("deliver", PATHS)
    async def test_display_name_goes_without_smtputf8(
        self, serve: Callable[..., Awaitable[TinySMTP]], deliver: Sender
    ) -> None:
        server = await serve()
        mailer = EmailUtils(
            "127.0.0.1",
            server.port,
            from_addr="Ana Ção <ana@acme.com>",
            use_starttls=False,
        )
        await deliver(mailer, "Bia Ção <bia@acme.com>")
        assert _commands(server, "RCPT") == ["RCPT TO:<bia@acme.com>"]
        (mail_from,) = _commands(server, "MAIL")
        assert "SMTPUTF8" not in mail_from.upper()
        (raw,) = server.messages
        raw.decode("ascii")
        parsed = message_from_bytes(raw)
        assert "=?utf-8?" in str(parsed["To"])
        assert str(make_header(decode_header(str(parsed["To"])))) == (
            "Bia Ção <bia@acme.com>"
        )
        assert str(make_header(decode_header(str(parsed["From"])))) == (
            "Ana Ção <ana@acme.com>"
        )

    async def test_cc_and_bcc_display_names_too(
        self, serve: Callable[..., Awaitable[TinySMTP]]
    ) -> None:
        server = await serve()
        mailer = EmailUtils(
            "127.0.0.1", server.port, from_addr="bot@acme.com", use_starttls=False
        )
        await mailer.send(
            "bia@acme.com",
            "Oi",
            "corpo",
            cc=["Caio Ção <caio@acme.com>"],
            bcc=["Davi Ção <davi@acme.com>"],
        )
        assert _commands(server, "RCPT") == [
            "RCPT TO:<bia@acme.com>",
            "RCPT TO:<caio@acme.com>",
            "RCPT TO:<davi@acme.com>",
        ]

    @pytest.mark.parametrize("deliver", PATHS)
    async def test_non_ascii_address_still_needs_smtputf8(
        self, serve: Callable[..., Awaitable[TinySMTP]], deliver: Sender
    ) -> None:
        server = await serve()
        mailer = EmailUtils(
            "127.0.0.1", server.port, from_addr="bot@acme.com", use_starttls=False
        )
        with pytest.raises(EmailDeliveryException) as error:
            await deliver(mailer, "ção@acme.com")
        assert isinstance(error.value.__cause__, aiosmtplib.SMTPNotSupported)
        assert _commands(server, "MAIL") == []

    @pytest.mark.parametrize("deliver", PATHS)
    async def test_non_ascii_address_uses_smtputf8_when_offered(
        self, serve: Callable[..., Awaitable[TinySMTP]], deliver: Sender
    ) -> None:
        server = await serve("SMTPUTF8")
        mailer = EmailUtils(
            "127.0.0.1", server.port, from_addr="bot@acme.com", use_starttls=False
        )
        await deliver(mailer, "ção@acme.com")
        (mail_from,) = _commands(server, "MAIL")
        assert mail_from.upper().endswith("SMTPUTF8")
        assert _commands(server, "RCPT") == ["RCPT TO:<ção@acme.com>"]


class TestRequireTLS:
    """``require_tls`` closes the STARTTLS downgrade (#987)."""

    @pytest.mark.parametrize("deliver", PATHS)
    async def test_default_still_sends_auth_in_clear(
        self, serve: Callable[..., Awaitable[TinySMTP]], deliver: Sender
    ) -> None:
        """The downgrade itself: no STARTTLS advertised, AUTH goes anyway."""
        server = await serve("AUTH PLAIN")
        mailer = EmailUtils(
            "127.0.0.1",
            server.port,
            from_addr="bot@acme.com",
            username="u",
            password="segredo",
        )
        await deliver(mailer, "bia@acme.com")
        (auth,) = _commands(server, "AUTH")
        assert base64.b64decode(auth.split()[-1]) == b"\0u\0segredo"

    @pytest.mark.parametrize("deliver", PATHS)
    async def test_refuses_before_auth_when_starttls_is_missing(
        self, serve: Callable[..., Awaitable[TinySMTP]], deliver: Sender
    ) -> None:
        server = await serve("AUTH PLAIN")
        mailer = EmailUtils(
            "127.0.0.1",
            server.port,
            from_addr="bot@acme.com",
            username="u",
            password="segredo",
            require_tls=True,
        )
        with pytest.raises(EmailDeliveryException) as error:
            await deliver(mailer, "bia@acme.com")
        cause = error.value.__cause__
        assert isinstance(cause, aiosmtplib.SMTPException)
        assert "STARTTLS extension not supported" in str(cause)
        assert _commands(server, "AUTH") == []
        assert _commands(server, "MAIL") == []
        assert server.messages == []

    def test_no_tls_mode_left_to_require_is_refused(self) -> None:
        with pytest.raises(ValueError, match="require_tls"):
            EmailUtils(
                "smtp.acme.com",
                25,
                from_addr="bot@acme.com",
                use_starttls=False,
                require_tls=True,
            )

    @pytest.mark.parametrize(
        ("use_tls", "use_starttls", "require_tls", "start_tls"),
        [
            (False, True, False, None),
            (False, True, True, True),
            (True, True, True, False),
            (True, False, False, False),
            (False, False, False, False),
        ],
    )
    async def test_start_tls_mapping(
        self,
        monkeypatch: pytest.MonkeyPatch,
        use_tls: bool,
        use_starttls: bool,
        require_tls: bool,
        start_tls: bool | None,
    ) -> None:
        calls: list[dict[str, Any]] = []

        async def fake_send(message: Any, **kwargs: Any) -> None:
            calls.append(kwargs)

        monkeypatch.setattr(email_module._aiosmtplib, "send", fake_send)
        mailer = EmailUtils(
            "smtp.acme.com",
            587,
            from_addr="bot@acme.com",
            use_tls=use_tls,
            use_starttls=use_starttls,
            require_tls=require_tls,
        )
        await mailer.send("bia@acme.com", "Oi", "corpo")
        assert calls[0]["start_tls"] is start_tls
        assert mailer.require_tls is require_tls

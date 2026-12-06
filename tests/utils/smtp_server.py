"""A plaintext SMTP server small enough to drive real sockets in tests."""

from __future__ import annotations

import asyncio


class TinySMTP:
    """A real SMTP server, small enough to live in a test file.

    The bulk path is about the *protocol*: how many connections it opens,
    and what it does with a per-recipient refusal. A monkeypatched
    `aiosmtplib.send` can answer neither, so this speaks the handful of
    verbs aiosmtplib needs over a real socket and counts what arrives.
    ``messages`` keeps each ``DATA`` payload, dot-unstuffed, so a test can
    parse the bytes that actually crossed the wire; ``commands`` keeps every
    command line the client sent, in order, so a test can see what went in
    clear text (an ``AUTH``, a ``MAIL FROM ... SMTPUTF8``).

    It never speaks TLS: ``extensions`` decides what the ``EHLO`` advertises,
    so a test can play a server that offers ``SMTPUTF8`` or not, and the
    server an attacker left after stripping ``STARTTLS`` from the reply.
    """

    def __init__(
        self,
        refuse: dict[str, tuple[int, str]] | None = None,
        *,
        extensions: tuple[str, ...] = (),
    ) -> None:
        """Initialize.

        Args:
            refuse (dict[str, tuple[int, str]] | None): Addresses to answer
                with ``(code, message)`` at ``RCPT TO`` instead of ``250``.
            extensions (tuple[str, ...]): Extra ``EHLO`` keywords to
                advertise, such as ``"SMTPUTF8"`` or ``"AUTH PLAIN"``. Any
                ``AUTH`` command is answered ``235``.
        """
        self.refuse: dict[str, tuple[int, str]] = refuse or {}
        self.extensions: tuple[str, ...] = extensions
        self.commands: list[str] = []
        self.delivered: list[str] = []
        self.messages: list[bytes] = []
        self.connections: int = 0
        self.server: asyncio.AbstractServer | None = None
        self.port: int = 0

    async def start(self) -> int:
        """Listen on an ephemeral port.

        Returns:
            int: The port the server bound to.
        """
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = int(self.server.sockets[0].getsockname()[1])
        return self.port

    async def stop(self) -> None:
        """Close the listening socket."""
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()

    async def _handle(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Serve one connection until QUIT.

        Args:
            reader (asyncio.StreamReader): Client stream.
            writer (asyncio.StreamWriter): Server stream.
        """
        self.connections += 1
        writer.write(b"220 tiny ESMTP\r\n")
        await writer.drain()
        pending: list[str] = []
        while True:
            line = await reader.readline()
            if not line:
                break
            command = line.decode("utf-8", "replace").strip()
            self.commands.append(command)
            upper = command.upper()
            if upper.startswith(("HELO", "EHLO")):
                keywords = ["tiny", "SIZE 10240000", *self.extensions]
                reply = "".join(f"250-{word}\r\n" for word in keywords[:-1])
                writer.write(f"{reply}250 {keywords[-1]}\r\n".encode())
            elif upper.startswith("AUTH"):
                writer.write(b"235 2.7.0 Authentication successful\r\n")
            elif upper.startswith("MAIL FROM"):
                writer.write(b"250 OK\r\n")
            elif upper.startswith("RCPT TO"):
                address = command.split("<", 1)[-1].split(">", 1)[0]
                if address in self.refuse:
                    code, text = self.refuse[address]
                    writer.write(f"{code} {text}\r\n".encode())
                else:
                    pending.append(address)
                    writer.write(b"250 OK\r\n")
            elif upper == "DATA":
                writer.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                await writer.drain()
                data: list[bytes] = []
                while True:
                    chunk = await reader.readline()
                    if chunk in (b".\r\n", b".\n", b""):
                        break
                    data.append(chunk[1:] if chunk.startswith(b"..") else chunk)
                self.messages.append(b"".join(data))
                self.delivered.extend(pending)
                pending = []
                writer.write(b"250 Message accepted\r\n")
            elif upper == "QUIT":
                writer.write(b"221 Bye\r\n")
                await writer.drain()
                break
            elif upper == "RSET":
                pending = []
                writer.write(b"250 OK\r\n")
            else:
                writer.write(b"250 OK\r\n")
            await writer.drain()
        writer.close()


__all__: list[str] = ["TinySMTP"]

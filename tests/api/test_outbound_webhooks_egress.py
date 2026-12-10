"""``WebhookSender`` egress guard and header merge (#1000).

The refusals run against a real loopback server that counts connections, so
"refused" means no byte reached it, not that the sender reported a failure
after posting.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest

from tempest_fastapi_sdk.api import WebhookSender, WebhookSignatureVerifier
from tempest_fastapi_sdk.utils._egress import is_public_address

PUBLIC_IP: str = "93.184.216.34"
"""Public address the scripted resolvers answer."""


@pytest.fixture
async def loopback_server() -> AsyncIterator[tuple[int, list[bytes]]]:
    """Serve ``200`` on loopback and record every request head received.

    Yields:
        tuple[int, list[bytes]]: The port and the recorded request heads.
    """
    heads: list[bytes] = []

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Record the request head and answer ``200``.

        Args:
            reader (asyncio.StreamReader): The client stream.
            writer (asyncio.StreamWriter): The server side.
        """
        try:
            heads.append(await reader.readuntil(b"\r\n\r\n"))
        except asyncio.IncompleteReadError:
            writer.close()
            return
        writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: 0\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port: int = server.sockets[0].getsockname()[1]
    try:
        yield port, heads
    finally:
        server.close()
        await server.wait_closed()


class TestIsPublicAddress:
    @pytest.mark.parametrize(
        "address",
        [
            "64:ff9b::a9fe:a9fe",
            "64:ff9b::7f00:1",
            "::127.0.0.1",
            "::a9fe:a9fe",
            "::8.8.8.8",
            "fec0::1",
            "feff::1",
            "::ffff:127.0.0.1",
            "::ffff:169.254.169.254",
        ],
    )
    def test_ipv6_forms_reaching_internal_addresses_are_refused(
        self, address: str
    ) -> None:
        assert is_public_address(address) is False

    @pytest.mark.parametrize(
        "address", ["64:ff9b::808:808", "::ffff:8.8.8.8", "2606:4700::1111", "8.8.8.8"]
    )
    def test_public_addresses_stay_public(self, address: str) -> None:
        assert is_public_address(address) is True


class TestEgressGuardIsOnByDefault:
    @pytest.mark.parametrize(
        "host",
        [
            "127.0.0.1",
            "localhost",
            "127.1",
            "2130706433",
            "0x7f000001",
            "[::ffff:127.0.0.1]",
        ],
    )
    async def test_loopback_spellings_never_reach_the_server(
        self, loopback_server: tuple[int, list[bytes]], host: str
    ) -> None:
        port, heads = loopback_server
        async with httpx.AsyncClient() as client:
            sender = WebhookSender(client, max_attempts=3, backoff_base=0.001)
            result = await sender.send(f"http://{host}:{port}/h", event="e", payload={})
        assert result.delivered is False
        assert result.attempts == 0
        assert result.error is not None
        assert result.error.startswith("refused: non-public destination")
        assert heads == []

    async def test_cloud_metadata_address_is_refused_without_a_connection(
        self,
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("the guard let the request through")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            sender = WebhookSender(client)
            result = await sender.send(
                "http://169.254.169.254/latest/meta-data/", event="e", payload={}
            )
        assert result.delivered is False
        assert result.attempts == 0

    async def test_non_http_scheme_is_refused(self) -> None:
        async with httpx.AsyncClient() as client:
            result = await WebhookSender(client).send(
                "ftp://example.com/h", event="e", payload={}
            )
        assert result.delivered is False
        assert result.attempts == 0

    async def test_opt_out_delivers_to_the_private_network(
        self, loopback_server: tuple[int, list[bytes]]
    ) -> None:
        port, heads = loopback_server
        async with httpx.AsyncClient() as client:
            sender = WebhookSender(client, allow_private_networks=True)
            result = await sender.send(
                f"http://127.0.0.1:{port}/h", event="e", payload={}
            )
        assert result.delivered is True
        assert len(heads) == 1


class TestPinning:
    async def test_request_connects_to_the_validated_address(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200)

        async def resolver(host: str) -> list[str]:
            return [PUBLIC_IP]

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            sender = WebhookSender(client, resolver=resolver)
            result = await sender.send(
                "https://hooks.example.com:8443/in", event="e", payload={}
            )
        assert result.delivered is True
        assert str(seen[0].url) == f"https://{PUBLIC_IP}:8443/in"
        assert seen[0].headers["host"] == "hooks.example.com:8443"
        assert seen[0].extensions["sni_hostname"] == "hooks.example.com"

    async def test_dns_rebinding_to_a_private_address_is_refused(self) -> None:
        answers: list[list[str]] = [[PUBLIC_IP], ["127.0.0.1"]]
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            return httpx.Response(200)

        async def rebinding(host: str) -> list[str]:
            return answers.pop(0)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            sender = WebhookSender(client, resolver=rebinding)
            first = await sender.send("http://rebind.test/h", event="e", payload={})
            second = await sender.send("http://rebind.test/h", event="e", payload={})
        assert first.delivered is True
        assert second.delivered is False
        assert second.attempts == 0
        assert seen == [f"http://{PUBLIC_IP}/h"]

    async def test_any_private_address_in_the_answer_refuses(self) -> None:
        async def mixed(host: str) -> list[str]:
            return [PUBLIC_IP, "10.0.0.5"]

        async with httpx.AsyncClient() as client:
            result = await WebhookSender(client, resolver=mixed).send(
                "http://mixed.test/h", event="e", payload={}
            )
        assert result.delivered is False
        assert result.attempts == 0

    async def test_redirect_is_not_followed(self) -> None:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            return httpx.Response(307, headers={"location": "http://127.0.0.1/admin"})

        async def resolver(host: str) -> list[str]:
            return [PUBLIC_IP]

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=True
        ) as client:
            result = await WebhookSender(client, resolver=resolver).send(
                "http://hooks.test/h", event="e", payload={}
            )
        assert result.delivered is False
        assert result.status_code == 307
        assert seen == [f"http://{PUBLIC_IP}/h"]

    async def test_resolution_failure_is_retried(self) -> None:
        calls: list[int] = [0]

        async def flaky(host: str) -> list[str]:
            calls[0] += 1
            if calls[0] == 1:
                raise OSError("temporary failure in name resolution")
            return [PUBLIC_IP]

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(200))
        ) as client:
            result = await WebhookSender(
                client, resolver=flaky, backoff_base=0.001
            ).send("http://hooks.test/h", event="e", payload={})
        assert result.delivered is True
        assert result.attempts == 1
        assert calls[0] == 2


class TestHeaderMerge:
    async def test_extra_headers_in_other_casing_do_not_duplicate_sender_headers(
        self, loopback_server: tuple[int, list[bytes]]
    ) -> None:
        port, heads = loopback_server
        verifier = WebhookSignatureVerifier("k")
        async with httpx.AsyncClient() as client:
            sender = WebhookSender(client, signer=verifier, allow_private_networks=True)
            await sender.send(
                f"http://127.0.0.1:{port}/h",
                event="real",
                payload={},
                headers={
                    "x-webhook-event": "spoofed",
                    "X-SIGNATURE": "forged",
                    "Content-Type": "text/plain",
                    "HOST": "evil.test",
                    "X-Tenant": "acme",
                },
            )
        lines = heads[0].decode("latin-1").split("\r\n")
        by_name: dict[str, list[str]] = {}
        for line in lines[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                by_name.setdefault(name.strip().lower(), []).append(value.strip())
        assert by_name["x-webhook-event"] == ["real"]
        assert by_name["content-type"] == ["application/json"]
        assert by_name["x-signature"] != ["forged"]
        assert len(by_name["x-signature"]) == 1
        assert by_name["host"] == [f"127.0.0.1:{port}"]
        assert by_name["x-tenant"] == ["acme"]


class TestInvalidUrlStaysWithItsDelivery:
    @pytest.mark.parametrize("url", ["https://[::1", "https://\x00.example/h"])
    async def test_send_many_delivers_the_rest(self, url: str) -> None:
        """A URL ``httpx`` cannot parse no longer aborts the whole batch."""
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            return httpx.Response(204)

        async def resolver(host: str) -> list[str]:
            return ["93.184.215.14"]

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            sender = WebhookSender(client, resolver=resolver)
            bad, good = await sender.send_many(
                [(url, {}), ("https://hooks.example/h", {})], event="e"
            )

        assert bad.delivered is False
        assert bad.attempts == 0
        assert bad.error == "refused: invalid URL (InvalidURL)"
        assert good.delivered is True
        assert len(seen) == 1

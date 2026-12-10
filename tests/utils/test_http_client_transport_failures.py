"""``HTTPClient`` against failures that are not a ``ConnectError`` (#1001).

A dropped connection is measured against a real local server that closes
the socket after reading the request; a ``ConnectTimeout`` is scripted
through ``httpx.MockTransport``, since provoking one over loopback depends
on the kernel's listen backlog.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest

from tempest_fastapi_sdk.utils import CircuitOpenError, HTTPClient, RetryPolicy

FAST_RETRY: RetryPolicy = RetryPolicy(
    max_attempts=3, backoff_initial_seconds=0.001, backoff_max_seconds=0.001
)


@pytest.fixture
async def dropping_server() -> AsyncIterator[tuple[str, list[int]]]:
    """Serve a socket that reads the request and closes without answering.

    Yields:
        tuple[str, list[int]]: The base URL and a one-item counter of the
        connections accepted.
    """
    accepted: list[int] = [0]

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Read whatever arrives, then drop the connection.

        Args:
            reader (asyncio.StreamReader): The client stream.
            writer (asyncio.StreamWriter): The server side, closed unanswered.
        """
        accepted[0] += 1
        await reader.read(65536)
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port: int = server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}", accepted
    finally:
        server.close()
        await server.wait_closed()


class TestDroppedConnection:
    async def test_dropped_connection_is_retried(
        self, dropping_server: tuple[str, list[int]]
    ) -> None:
        base_url, accepted = dropping_server
        async with HTTPClient(retry_policy=FAST_RETRY, failure_threshold=0) as client:
            with pytest.raises(httpx.RemoteProtocolError):
                await client.get(f"{base_url}/x")
        assert accepted[0] == 3

    async def test_dropped_connection_opens_the_breaker(
        self, dropping_server: tuple[str, list[int]]
    ) -> None:
        base_url, _ = dropping_server
        async with HTTPClient(
            retry_policy=RetryPolicy(max_attempts=1),
            failure_threshold=2,
            recovery_seconds=60,
        ) as client:
            for _ in range(2):
                with pytest.raises(httpx.RemoteProtocolError):
                    await client.get(f"{base_url}/x")
            with pytest.raises(CircuitOpenError):
                await client.get(f"{base_url}/x")


class TestConnectTimeout:
    async def test_connect_timeout_is_retried_and_opens_the_breaker(self) -> None:
        attempts: list[int] = [0]

        def handler(request: httpx.Request) -> httpx.Response:
            attempts[0] += 1
            raise httpx.ConnectTimeout("SYN swallowed", request=request)

        async with HTTPClient(
            retry_policy=FAST_RETRY,
            failure_threshold=1,
            recovery_seconds=60,
            transport=httpx.MockTransport(handler),
        ) as client:
            with pytest.raises(httpx.ConnectTimeout):
                await client.get("http://blackhole.test/x")
            assert attempts[0] == 3
            with pytest.raises(CircuitOpenError):
                await client.get("http://blackhole.test/x")

    async def test_local_protocol_error_is_not_retried(self) -> None:
        attempts: list[int] = [0]

        def handler(request: httpx.Request) -> httpx.Response:
            attempts[0] += 1
            raise httpx.LocalProtocolError("bad header")

        async with HTTPClient(
            retry_policy=FAST_RETRY,
            failure_threshold=0,
            transport=httpx.MockTransport(handler),
        ) as client:
            with pytest.raises(httpx.LocalProtocolError):
                await client.get("http://h.test/x")
        assert attempts[0] == 1


class TestRelativeUrl:
    async def test_relative_path_without_slash_reaches_base_url(self) -> None:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            return httpx.Response(200)

        async with HTTPClient(
            base_url="http://h:8000", transport=httpx.MockTransport(handler)
        ) as client:
            response = await client.get("health")
        assert response.status_code == 200
        assert seen == ["http://h:8000/health"]

    def test_breaker_key_is_the_host_without_the_path(self) -> None:
        client = HTTPClient(base_url="http://api.x.com")
        assert client._host_of("health") == "api.x.com"
        assert client._host_of("/v1/health") == "api.x.com"
        assert client._host_of("http://other.test/a") == "other.test"


class TestStream4xx:
    async def test_stream_404_does_not_open_the_breaker(self) -> None:
        async with HTTPClient(
            retry_policy=RetryPolicy(max_attempts=1),
            failure_threshold=2,
            recovery_seconds=60,
            transport=httpx.MockTransport(lambda request: httpx.Response(404)),
        ) as client:
            for _ in range(3):
                with pytest.raises(httpx.HTTPStatusError):
                    async for _line in client.stream("GET", "http://h.test/x"):
                        pass


class TestHalfOpenProbe:
    async def test_only_one_probe_goes_through(self) -> None:
        state: dict[str, bool] = {"failing": True}
        upstream_hits: list[int] = [0]

        async def handler(request: httpx.Request) -> httpx.Response:
            if state["failing"]:
                return httpx.Response(503)
            upstream_hits[0] += 1
            await asyncio.sleep(0.05)
            return httpx.Response(200)

        async with HTTPClient(
            retry_policy=RetryPolicy(max_attempts=1),
            failure_threshold=1,
            recovery_seconds=0.05,
            transport=httpx.MockTransport(handler),
        ) as client:
            await client.get("http://h.test/")
            await asyncio.sleep(0.06)
            state["failing"] = False
            results = await asyncio.gather(
                *(client.get("http://h.test/") for _ in range(5)),
                return_exceptions=True,
            )
            assert upstream_hits[0] == 1
            assert sum(isinstance(r, CircuitOpenError) for r in results) == 4
            follow_up = await client.get("http://h.test/")
            assert follow_up.status_code == 200

    async def test_failed_probe_reopens_the_circuit(self) -> None:
        async with HTTPClient(
            retry_policy=RetryPolicy(max_attempts=1),
            failure_threshold=1,
            recovery_seconds=0.05,
            transport=httpx.MockTransport(lambda request: httpx.Response(503)),
        ) as client:
            await client.get("http://h.test/")
            await asyncio.sleep(0.06)
            probe = await client.get("http://h.test/")
            assert probe.status_code == 503
            with pytest.raises(CircuitOpenError):
                await client.get("http://h.test/")


class TestMaxAttemptsValidation:
    def test_zero_attempts_is_a_clear_value_error(self) -> None:
        with pytest.raises(ValueError, match="max_attempts must be >= 1"):
            HTTPClient(retry_policy=RetryPolicy(max_attempts=0))

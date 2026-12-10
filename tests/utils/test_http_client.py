"""Tests for ``HTTPClient`` (httpx wrapper)."""

from __future__ import annotations

import io
from collections.abc import AsyncIterator

import httpx
import pytest

from tempest_fastapi_sdk.core.context import clear_request_id, set_request_id
from tempest_fastapi_sdk.utils import (
    REQUEST_ID_HEADER,
    CircuitOpenError,
    HTTPClient,
    RetryPolicy,
)


def _mock_transport(handler: object) -> httpx.MockTransport:
    """Adapter — accepts a handler with the httpx mock signature."""
    return httpx.MockTransport(handler)  # type: ignore[arg-type]


class TestRetryAndBackoff:
    async def test_success_no_retry(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(200, json={"ok": True})

        client = HTTPClient(base_url="http://api.test", failure_threshold=0)
        client._client = httpx.AsyncClient(
            base_url="http://api.test",
            transport=_mock_transport(handler),
        )
        try:
            r = await client.get("/ping")
            assert r.status_code == 200
            assert calls["n"] == 1
        finally:
            await client.aclose()

    async def test_5xx_retries_then_succeeds(self) -> None:
        statuses = iter([503, 503, 200])

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(next(statuses))

        client = HTTPClient(
            base_url="http://api.test",
            retry_policy=RetryPolicy(
                max_attempts=3,
                backoff_initial_seconds=0.001,
            ),
            failure_threshold=0,  # disable breaker for this test
        )
        client._client = httpx.AsyncClient(
            base_url="http://api.test", transport=_mock_transport(handler)
        )
        try:
            r = await client.get("/x")
            assert r.status_code == 200
        finally:
            await client.aclose()

    async def test_5xx_exhausts_attempts(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(502)

        client = HTTPClient(
            base_url="http://api.test",
            retry_policy=RetryPolicy(
                max_attempts=2,
                backoff_initial_seconds=0.001,
            ),
            failure_threshold=0,
        )
        client._client = httpx.AsyncClient(
            base_url="http://api.test", transport=_mock_transport(handler)
        )
        try:
            r = await client.get("/x")
            assert r.status_code == 502
        finally:
            await client.aclose()

    async def test_4xx_never_retries(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(404)

        client = HTTPClient(base_url="http://api.test", failure_threshold=0)
        client._client = httpx.AsyncClient(
            base_url="http://api.test", transport=_mock_transport(handler)
        )
        try:
            r = await client.get("/missing")
            assert r.status_code == 404
            assert calls["n"] == 1
        finally:
            await client.aclose()


class TestCircuitBreaker:
    async def test_opens_after_threshold(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500)

        client = HTTPClient(
            base_url="http://api.test",
            retry_policy=RetryPolicy(
                max_attempts=1,
                backoff_initial_seconds=0.001,
            ),
            failure_threshold=2,
            recovery_seconds=60.0,
        )
        client._client = httpx.AsyncClient(
            base_url="http://api.test", transport=_mock_transport(handler)
        )
        try:
            await client.get("/x")
            await client.get("/x")  # trips the breaker
            with pytest.raises(CircuitOpenError):
                await client.get("/x")
        finally:
            await client.aclose()

    async def test_success_resets_failure_count(self) -> None:
        responses = iter(
            [httpx.Response(500), httpx.Response(200), httpx.Response(500)]
        )

        def handler(request: httpx.Request) -> httpx.Response:
            return next(responses)

        client = HTTPClient(
            base_url="http://api.test",
            retry_policy=RetryPolicy(
                max_attempts=1,
                backoff_initial_seconds=0.001,
            ),
            failure_threshold=2,
        )
        client._client = httpx.AsyncClient(
            base_url="http://api.test", transport=_mock_transport(handler)
        )
        try:
            await client.get("/x")  # 500
            await client.get("/x")  # 200 — counter resets
            await client.get("/x")  # 500 — counter at 1, breaker still closed
            # No CircuitOpenError raised so far.
        finally:
            await client.aclose()


class TestRequestIDPropagation:
    async def test_request_id_attached_when_set(self) -> None:
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["headers"] = dict(request.headers)
            return httpx.Response(200)

        client = HTTPClient(base_url="http://api.test", failure_threshold=0)
        client._client = httpx.AsyncClient(
            base_url="http://api.test", transport=_mock_transport(handler)
        )
        token = set_request_id("trace-xyz")
        try:
            await client.get("/x")
            assert captured["headers"][REQUEST_ID_HEADER.lower()] == "trace-xyz"
        finally:
            clear_request_id(token)
            await client.aclose()

    async def test_request_id_skipped_when_unset(self) -> None:
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["headers"] = dict(request.headers)
            return httpx.Response(200)

        client = HTTPClient(base_url="http://api.test", failure_threshold=0)
        client._client = httpx.AsyncClient(
            base_url="http://api.test", transport=_mock_transport(handler)
        )
        try:
            await client.get("/x")
            assert REQUEST_ID_HEADER.lower() not in captured["headers"]
        finally:
            await client.aclose()


class TestRequestIDHeaderName:
    """``request_id_header=`` picks the outbound name; explicit headers win."""

    @staticmethod
    async def _send(
        client_kwargs: dict[str, object],
        call_headers: dict[str, str] | None = None,
    ) -> list[tuple[str, str]]:
        """Send one GET with ``trace-xyz`` bound and return the raw headers.

        Args:
            client_kwargs (dict[str, object]): Extra ``HTTPClient`` keywords.
            call_headers (dict[str, str] | None): Headers passed on the call.

        Returns:
            list[tuple[str, str]]: Every header the upstream received,
            lowercased name first, duplicates preserved.
        """
        captured: list[tuple[str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.extend(
                (name.decode().lower(), value.decode())
                for name, value in request.headers.raw
            )
            return httpx.Response(200)

        client = HTTPClient(
            base_url="http://api.test",
            failure_threshold=0,
            transport=_mock_transport(handler),
            **client_kwargs,  # type: ignore[arg-type]
        )
        token = set_request_id("trace-xyz")
        try:
            await client.get("/x", headers=call_headers)
        finally:
            clear_request_id(token)
            await client.aclose()
        return captured

    async def test_custom_header_name_is_used(self) -> None:
        sent = await self._send({"request_id_header": "X-Correlation-ID"})
        assert ("x-correlation-id", "trace-xyz") in sent
        assert all(name != REQUEST_ID_HEADER.lower() for name, _ in sent)

    async def test_default_header_name_unchanged(self) -> None:
        sent = await self._send({})
        assert (REQUEST_ID_HEADER.lower(), "trace-xyz") in sent

    async def test_explicit_header_wins_case_insensitively(self) -> None:
        """Regression: a lowercase explicit header used to be sent twice."""
        sent = await self._send({}, {"x-request-id": "explicit"})
        values = [v for name, v in sent if name == REQUEST_ID_HEADER.lower()]
        assert values == ["explicit"]

    async def test_explicit_custom_header_wins(self) -> None:
        sent = await self._send(
            {"request_id_header": "X-Correlation-ID"},
            {"X-CORRELATION-ID": "explicit"},
        )
        values = [v for name, v in sent if name == "x-correlation-id"]
        assert values == ["explicit"]

    async def test_propagation_off_sends_nothing(self) -> None:
        sent = await self._send(
            {"request_id_header": "X-Correlation-ID", "propagate_request_id": False}
        )
        assert all(v != "trace-xyz" for _, v in sent)

    @pytest.mark.parametrize("name", ["", "   "])
    def test_blank_header_name_rejected(self, name: str) -> None:
        with pytest.raises(ValueError, match="request_id_header"):
            HTTPClient(request_id_header=name)


class TestTransportInjection:
    async def test_transport_param_builds_client(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"ok": True})

        client = HTTPClient(
            transport=_mock_transport(handler),
            failure_threshold=0,
        )
        try:
            r = await client.get("http://api.test/ping")
            assert r.json() == {"ok": True}
        finally:
            await client.aclose()


class TestStream:
    async def test_yields_lines(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="a\nb\nc")

        client = HTTPClient(transport=_mock_transport(handler), failure_threshold=0)
        try:
            lines = [line async for line in client.stream("GET", "http://api.test/s")]
            assert lines == ["a", "b", "c"]
        finally:
            await client.aclose()

    async def test_retries_open_on_5xx_then_streams(self) -> None:
        statuses = iter([503, 200])

        def handler(request: httpx.Request) -> httpx.Response:
            code = next(statuses)
            return (
                httpx.Response(200, text="ok") if code == 200 else httpx.Response(code)
            )

        client = HTTPClient(
            transport=_mock_transport(handler),
            retry_policy=RetryPolicy(max_attempts=2, backoff_initial_seconds=0.001),
            failure_threshold=0,
        )
        try:
            lines = [line async for line in client.stream("GET", "http://api.test/s")]
            assert lines == ["ok"]
        finally:
            await client.aclose()

    async def test_non_retryable_status_raises(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404)

        client = HTTPClient(transport=_mock_transport(handler), failure_threshold=0)
        try:
            with pytest.raises(httpx.HTTPStatusError):
                async for _ in client.stream("GET", "http://api.test/s"):
                    pass
        finally:
            await client.aclose()

    async def test_mid_stream_timeout_propagates_without_replay(self) -> None:
        """A timeout after the first line must not re-POST and replay lines.

        The retry loop used to wrap the ``yield`` itself, so a ``ReadTimeout``
        between two chunks re-sent the request and the caller saw
        ``["Hello ", "Hello ", "world"]`` from two POSTs.
        """
        calls = {"n": 0}

        class _Body(httpx.AsyncByteStream):
            def __init__(self, fail: bool) -> None:
                self.fail = fail

            async def __aiter__(self) -> AsyncIterator[bytes]:
                yield b"Hello \n"
                if self.fail:
                    raise httpx.ReadTimeout("slow chunk")
                yield b"world\n"

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(200, stream=_Body(fail=calls["n"] == 1))

        client = HTTPClient(
            transport=_mock_transport(handler),
            retry_policy=RetryPolicy(max_attempts=3, backoff_initial_seconds=0.001),
            failure_threshold=0,
        )
        seen: list[str] = []
        try:
            with pytest.raises(httpx.ReadTimeout):
                async for line in client.stream("POST", "http://api.test/s"):
                    seen.append(line)
        finally:
            await client.aclose()
        assert seen == ["Hello "]
        assert calls["n"] == 1

    async def test_timeout_before_first_line_is_retried(self) -> None:
        """A timeout while opening the stream is still retried."""
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.ReadTimeout("slow open")
            return httpx.Response(200, text="ok")

        client = HTTPClient(
            transport=_mock_transport(handler),
            retry_policy=RetryPolicy(max_attempts=2, backoff_initial_seconds=0.001),
            failure_threshold=0,
        )
        try:
            lines = [line async for line in client.stream("POST", "http://api.test/s")]
        finally:
            await client.aclose()
        assert lines == ["ok"]
        assert calls["n"] == 2


class TestStreamBytes:
    async def test_yields_the_body_bytes(self) -> None:
        payload = bytes(range(256)) * 64

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=payload)

        client = HTTPClient(transport=_mock_transport(handler), failure_threshold=0)
        try:
            chunks = [c async for c in client.stream_bytes("GET", "http://api.test/a")]
            assert b"".join(chunks) == payload
            assert all(isinstance(chunk, bytes) for chunk in chunks)
        finally:
            await client.aclose()

    async def test_retries_open_on_5xx_then_streams(self) -> None:
        statuses = iter([503, 200])

        def handler(request: httpx.Request) -> httpx.Response:
            code = next(statuses)
            return (
                httpx.Response(200, content=b"\x00\x01")
                if code == 200
                else httpx.Response(code)
            )

        client = HTTPClient(
            transport=_mock_transport(handler),
            retry_policy=RetryPolicy(max_attempts=2, backoff_initial_seconds=0.001),
            failure_threshold=0,
        )
        try:
            chunks = [c async for c in client.stream_bytes("GET", "http://api.test/a")]
            assert b"".join(chunks) == b"\x00\x01"
        finally:
            await client.aclose()

    async def test_error_body_is_readable_on_the_exception(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"error": "bad voice"})

        client = HTTPClient(transport=_mock_transport(handler), failure_threshold=0)
        try:
            with pytest.raises(httpx.HTTPStatusError) as caught:
                async for _ in client.stream_bytes("POST", "http://api.test/a"):
                    pass
            assert caught.value.response.json() == {"error": "bad voice"}
        finally:
            await client.aclose()

    async def test_line_stream_error_body_is_readable_too(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, text="nope")

        client = HTTPClient(transport=_mock_transport(handler), failure_threshold=0)
        try:
            with pytest.raises(httpx.HTTPStatusError) as caught:
                async for _ in client.stream("GET", "http://api.test/s"):
                    pass
            assert caught.value.response.text == "nope"
        finally:
            await client.aclose()


class TestStreamEarlyClose:
    async def test_closing_after_one_chunk_closes_the_response(self) -> None:
        closed: list[bool] = []

        class _Body(httpx.AsyncByteStream):
            async def __aiter__(self) -> AsyncIterator[bytes]:
                for _ in range(100):
                    yield b"chunk"

            async def aclose(self) -> None:
                closed.append(True)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=_Body())

        client = HTTPClient(transport=_mock_transport(handler), failure_threshold=0)
        try:
            chunks = client.stream_bytes("GET", "http://api.test/a")
            assert await chunks.__anext__() == b"chunk"
            await chunks.aclose()
            assert closed == [True]
        finally:
            await client.aclose()


class TestReadTimeoutRetry:
    """``RetryPolicy.retry_on_read_timeout`` gates only the read timeout."""

    @staticmethod
    def _client(handler: object, *, retry_on_read_timeout: bool) -> HTTPClient:
        """Build a client with a fast three-attempt policy.

        Args:
            handler (object): The mock transport handler.
            retry_on_read_timeout (bool): The flag under test.

        Returns:
            HTTPClient: The client under test.
        """
        return HTTPClient(
            transport=_mock_transport(handler),
            retry_policy=RetryPolicy(
                max_attempts=3,
                backoff_initial_seconds=0.001,
                retry_on_read_timeout=retry_on_read_timeout,
            ),
            failure_threshold=0,
        )

    def test_default_keeps_retrying_read_timeouts(self) -> None:
        """Plain ``HTTPClient`` callers keep the behaviour they had."""
        assert RetryPolicy().retry_on_read_timeout is True

    async def test_read_timeout_is_retried_when_enabled(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            raise httpx.ReadTimeout("slow")

        client = self._client(handler, retry_on_read_timeout=True)
        try:
            with pytest.raises(httpx.ReadTimeout):
                await client.post("http://api.test/gen")
        finally:
            await client.aclose()
        assert calls["n"] == 3

    async def test_read_timeout_is_not_retried_when_disabled(self) -> None:
        """One attempt, and the timeout surfaces as itself."""
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            raise httpx.ReadTimeout("slow")

        client = self._client(handler, retry_on_read_timeout=False)
        try:
            with pytest.raises(httpx.ReadTimeout):
                await client.post("http://api.test/gen")
        finally:
            await client.aclose()
        assert calls["n"] == 1

    async def test_connect_error_is_still_retried_when_disabled(self) -> None:
        """No work started on the server, so the retry redoes nothing."""
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] < 3:
                raise httpx.ConnectError("refused")
            return httpx.Response(200, json={"ok": True})

        client = self._client(handler, retry_on_read_timeout=False)
        try:
            response = await client.post("http://api.test/gen")
        finally:
            await client.aclose()
        assert response.status_code == 200
        assert calls["n"] == 3

    async def test_retryable_status_is_still_retried_when_disabled(self) -> None:
        statuses = iter([503, 200])

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(next(statuses))

        client = self._client(handler, retry_on_read_timeout=False)
        try:
            response = await client.post("http://api.test/gen")
        finally:
            await client.aclose()
        assert response.status_code == 200

    async def test_stream_open_timeout_is_not_retried_when_disabled(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            raise httpx.ReadTimeout("slow open")

        client = self._client(handler, retry_on_read_timeout=False)
        try:
            with pytest.raises(httpx.ReadTimeout):
                async for _line in client.stream("POST", "http://api.test/s"):
                    pass
        finally:
            await client.aclose()
        assert calls["n"] == 1


class TestRetryPolicy:
    def test_sleep_grows_exponentially(self) -> None:
        p = RetryPolicy(
            backoff_initial_seconds=0.1,
            backoff_max_seconds=10.0,
        )
        assert p.sleep_for(1) == pytest.approx(0.1)
        assert p.sleep_for(2) == pytest.approx(0.2)
        assert p.sleep_for(3) == pytest.approx(0.4)

    def test_sleep_caps_at_max(self) -> None:
        p = RetryPolicy(
            backoff_initial_seconds=1.0,
            backoff_max_seconds=2.0,
        )
        assert p.sleep_for(10) == pytest.approx(2.0)


class TestBinaryBodies:
    """``content`` and ``files`` reach the wire, and gate the retries."""

    async def test_files_and_data_are_sent_as_multipart(self) -> None:
        seen: dict[str, bytes | str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["type"] = request.headers.get("content-type", "")
            seen["body"] = request.content
            return httpx.Response(202, json={"ok": True})

        client = HTTPClient(base_url="http://api.test", failure_threshold=0)
        client._client = httpx.AsyncClient(
            base_url="http://api.test", transport=_mock_transport(handler)
        )
        try:
            await client.request(
                "POST",
                "/upload",
                data={"to": "5511999999999"},
                files={"file": b"\x89PNG\r\n\x1a\n"},
            )
        finally:
            await client.aclose()

        assert str(seen["type"]).startswith("multipart/form-data; boundary=")
        assert b"5511999999999" in seen["body"]
        assert b"\x89PNG\r\n\x1a\n" in seen["body"]

    async def test_content_is_sent_raw(self) -> None:
        seen: dict[str, bytes] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = request.content
            return httpx.Response(200)

        client = HTTPClient(base_url="http://api.test", failure_threshold=0)
        client._client = httpx.AsyncClient(
            base_url="http://api.test", transport=_mock_transport(handler)
        )
        try:
            await client.request("POST", "/raw", content=b"\x00\x01\x02")
        finally:
            await client.aclose()

        assert seen["body"] == b"\x00\x01\x02"

    async def test_bytes_file_part_still_retries(self) -> None:
        statuses = iter([503, 503, 202])
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(next(statuses))

        client = HTTPClient(
            base_url="http://api.test",
            retry_policy=RetryPolicy(max_attempts=3, backoff_initial_seconds=0.001),
            failure_threshold=0,
        )
        client._client = httpx.AsyncClient(
            base_url="http://api.test", transport=_mock_transport(handler)
        )
        try:
            response = await client.request(
                "POST", "/upload", files={"file": b"payload"}
            )
        finally:
            await client.aclose()

        assert response.status_code == 202
        assert calls["n"] == 3

    async def test_stream_file_part_is_not_retried(self) -> None:
        """A drained stream would upload a truncated body on attempt two.

        The server cannot tell that from a short file, so the request is
        sent once and its 503 handed back instead.
        """
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(503)

        client = HTTPClient(
            base_url="http://api.test",
            retry_policy=RetryPolicy(max_attempts=3, backoff_initial_seconds=0.001),
            failure_threshold=0,
        )
        client._client = httpx.AsyncClient(
            base_url="http://api.test", transport=_mock_transport(handler)
        )
        try:
            response = await client.request(
                "POST", "/upload", files={"file": io.BytesIO(b"payload")}
            )
        finally:
            await client.aclose()

        assert response.status_code == 503
        assert calls["n"] == 1

    async def test_named_file_tuple_is_inspected_inside(self) -> None:
        """The httpx ``(filename, payload)`` shape hides the payload."""
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(503)

        client = HTTPClient(
            base_url="http://api.test",
            retry_policy=RetryPolicy(max_attempts=3, backoff_initial_seconds=0.001),
            failure_threshold=0,
        )
        client._client = httpx.AsyncClient(
            base_url="http://api.test", transport=_mock_transport(handler)
        )
        try:
            await client.request(
                "POST",
                "/upload",
                files={"file": ("a.png", io.BytesIO(b"payload"), "image/png")},
            )
        finally:
            await client.aclose()

        assert calls["n"] == 1

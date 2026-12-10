"""Typed async HTTP client built on ``httpx``.

Wraps :class:`httpx.AsyncClient` with the bits every Tempest
service ends up reimplementing: retry with exponential backoff,
``X-Request-ID`` propagation, default timeouts, basic
circuit-breaker. Requires the ``[http]`` extra.

Design notes:

* The client owns its own ``httpx.AsyncClient`` — reuse the same
  instance across requests so the connection pool stays warm.
* Retries cover **transport failures** (every ``httpx`` timeout,
  ``ConnectError``, ``ReadError``, ``WriteError`` and the
  ``RemoteProtocolError`` of a connection the server dropped) and the
  ``RetryPolicy.retry_statuses`` (5xx, ``429``). **Other 4xx are never
  retried** — by definition the client is at fault. ``ReadTimeout`` is
  retried only while ``RetryPolicy.retry_on_read_timeout`` is ``True``
  (the default); a model generation turns it off, because the server
  drops the work when the client gives up and the retry redoes all of
  it. A request ``httpx`` refuses to build (``LocalProtocolError``, such
  as a header value with a newline) is never retried.
* ``X-Request-ID`` is read from the current
  :func:`tempest_fastapi_sdk.core.get_request_id` contextvar so the
  outbound call propagates the inbound correlation id.
* The circuit-breaker is **per-host** and trips after
  ``failure_threshold`` consecutive failures (a retryable status or a
  transport failure, after the retries; a 4xx answer is a success for
  the breaker); the next request returns immediately with
  :class:`CircuitOpenError` until ``recovery_seconds`` elapses. Then
  the circuit is half-open: **one** probe request goes through while
  every concurrent call keeps getting :class:`CircuitOpenError`. A
  successful probe closes the circuit, a failed one re-opens it.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import (
    AsyncGenerator,
    AsyncIterable,
    AsyncIterator,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import aclosing, suppress
from dataclasses import dataclass
from typing import IO, TYPE_CHECKING, Any

if TYPE_CHECKING:
    import httpx

try:
    import httpx as _httpx_mod
except ImportError:  # pragma: no cover - guarded by [http] extra
    _httpx_mod = None  # type: ignore[assignment]


from tempest_fastapi_sdk.core.context import get_request_id
from tempest_fastapi_sdk.utils.retry import RetryPolicy as RetryPolicy

_TRANSPORT_FAILURES: tuple[type[Exception], ...] = (
    (
        _httpx_mod.TimeoutException,
        _httpx_mod.NetworkError,
        _httpx_mod.RemoteProtocolError,
    )
    if _httpx_mod is not None
    else ()
)
"""Transport errors the retry loops treat as a failed attempt.

``ConnectTimeout`` is not a ``ConnectError`` and a dropped connection
surfaces as ``RemoteProtocolError`` or ``ReadError``, so naming two
classes left both outside the retries and the breaker.
``LocalProtocolError`` stays out: it is raised before anything is sent,
for a request that fails the same way every time.
"""

REQUEST_ID_HEADER: str = "X-Request-ID"
"""Default outbound header carrying the inbound correlation id.

Override per client with ``HTTPClient(request_id_header=...)``.
"""

HTTPRequestData = Mapping[str, Any]
"""Form fields accepted by :meth:`HTTPClient.request` and streaming helpers."""

HTTPRequestContent = str | bytes | Iterable[bytes] | AsyncIterable[bytes]
"""Raw body accepted by :meth:`HTTPClient.request` and streaming helpers."""

HTTPFileContent = IO[bytes] | bytes | str
"""One file payload accepted inside :data:`HTTPRequestFiles`."""

HTTPFilePart = (
    HTTPFileContent
    | tuple[str | None, HTTPFileContent]
    | tuple[str | None, HTTPFileContent, str | None]
    | tuple[str | None, HTTPFileContent, str | None, Mapping[str, str]]
)
"""One multipart file entry in any tuple shape ``httpx`` accepts."""

HTTPRequestFiles = Mapping[str, HTTPFilePart] | Sequence[tuple[str, HTTPFilePart]]
"""Multipart file parts accepted by :meth:`HTTPClient.request` and streaming helpers."""


def _is_replayable_payload(value: Any) -> bool:
    """Report whether one body payload survives being sent twice.

    Args:
        value (Any): A body argument, or one file part of a multipart
            body.

    Returns:
        bool: ``True`` when re-sending it produces the same bytes.

    ``bytes``, ``bytearray``, ``memoryview`` and ``str`` can be handed to
    httpx as many times as the retry loop needs. A file object or a
    generator cannot: it is consumed on the first attempt.
    """
    return value is None or isinstance(value, bytes | bytearray | memoryview | str)


def _body_is_replayable(content: Any, files: Any) -> bool:
    """Report whether a request may be retried without corrupting its body.

    Args:
        content (Any): The ``content`` argument of the request.
        files (Any): The ``files`` argument of the request.

    Returns:
        bool: ``True`` when every payload can be re-sent unchanged.

    ``json`` and ``data`` are not consulted: httpx re-serializes them
    from the object on every attempt, so they replay by construction.
    A file part is inspected inside its tuple, because the httpx shapes
    put the payload second (``(filename, payload)``) or second of three
    (``(filename, payload, content_type)``).
    """
    if not _is_replayable_payload(content):
        return False
    if files is None:
        return True
    parts = files.items() if isinstance(files, Mapping) else files
    for part in parts:
        payload = part[1] if isinstance(part, tuple | list) and len(part) >= 2 else part
        if isinstance(payload, tuple | list):
            payload = payload[1] if len(payload) >= 2 else payload[0]
        if not _is_replayable_payload(payload):
            return False
    return True


class CircuitOpenError(Exception):
    """Raised when the circuit-breaker rejects a call.

    Carries the host that tripped the breaker so callers can
    branch on it (e.g. fall back to a cache or a queue).
    """

    def __init__(self, host: str) -> None:
        """Initialize.

        Args:
            host (str): The host whose breaker is open.
        """
        super().__init__(f"circuit open for host {host!r}")
        self.host: str = host


@dataclass(slots=True)
class _BreakerState:
    """Mutable per-host circuit state. Internal.

    Attributes:
        consecutive_failures (int): Counter reset on every success.
        opened_at (float): ``time.monotonic()`` when the circuit
            tripped. ``0.0`` means closed.
        probe_started_at (float): ``time.monotonic()`` when the
            half-open probe was let through. ``0.0`` means no probe is
            in flight.
    """

    consecutive_failures: int = 0
    opened_at: float = 0.0
    probe_started_at: float = 0.0


class HTTPClient:
    """Async HTTP client with retries, circuit-breaker and request-id propagation.

    Example:

        >>> client = HTTPClient(base_url="https://api.example.com")
        >>> async with client:
        ...     response = await client.get("/users/me")
        ...     payload: dict[str, Any] = response.json()

    The client is **safe to share** across requests on the same
    event loop — internally each call uses the shared
    :class:`httpx.AsyncClient` connection pool.
    """

    def __init__(
        self,
        *,
        base_url: str = "",
        timeout: float = 10.0,
        retry_policy: RetryPolicy | None = None,
        failure_threshold: int = 5,
        recovery_seconds: float = 30.0,
        default_headers: Mapping[str, str] | None = None,
        verify_tls: bool = True,
        propagate_request_id: bool = True,
        request_id_header: str = REQUEST_ID_HEADER,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize.

        Args:
            base_url (str): Prepended to relative paths. Use empty
                string to require absolute URLs at the call site.
            timeout (float): Per-request timeout in seconds.
                Overridable per call.
            retry_policy (RetryPolicy | None): Retry configuration.
                ``None`` uses the defaults (3 attempts, ~0.5/1/2s
                backoff).
            failure_threshold (int): Consecutive 5xx/network errors
                that trip the circuit per host. ``0`` disables the
                breaker.
            recovery_seconds (float): Seconds the breaker stays
                open before allowing one half-open probe.
            default_headers (Mapping[str, str] | None): Headers
                attached to every request (e.g. ``Authorization``).
            verify_tls (bool): Whether to verify TLS certificates.
                Default ``True`` — flip only for internal mTLS or
                dev with self-signed certs.
            propagate_request_id (bool): When ``True`` (default),
                attach the current request id (from the contextvar
                ``RequestIDMiddleware`` binds) to outbound requests.
            request_id_header (str): Header name the propagated id is
                sent under. Defaults to :data:`REQUEST_ID_HEADER`
                (``X-Request-ID``). Set it to the name the upstream
                expects; it is independent of the inbound
                ``RequestIDMiddleware(header_name=...)``, which only
                decides where the id is read from.
            transport (httpx.AsyncBaseTransport | None): Explicit
                transport for the underlying client — pass an
                ``httpx.MockTransport`` in tests to script responses
                without real network. ``None`` uses the default
                transport.

        Raises:
            ImportError: When the ``[http]`` extra is missing.
            ValueError: When ``request_id_header`` is empty or blank, or
                when ``retry_policy.max_attempts`` is below ``1``.
        """
        if _httpx_mod is None:
            raise ImportError(
                "HTTPClient requires the [http] extra. "
                "Install with `pip install tempest-fastapi-sdk[http]`."
            )
        self.base_url: str = base_url
        self.timeout: float = timeout
        self.retry_policy: RetryPolicy = retry_policy or RetryPolicy()
        if self.retry_policy.max_attempts < 1:
            raise ValueError(
                "retry_policy.max_attempts must be >= 1 (1 disables retries)"
            )
        self.failure_threshold: int = failure_threshold
        self.recovery_seconds: float = recovery_seconds
        self.propagate_request_id: bool = propagate_request_id
        if not request_id_header.strip():
            raise ValueError("request_id_header must be a non-empty header name")
        self.request_id_header: str = request_id_header.strip()
        self._client: httpx.AsyncClient = _httpx_mod.AsyncClient(
            base_url=base_url,
            timeout=_httpx_mod.Timeout(timeout),
            headers=dict(default_headers or {}),
            verify=verify_tls,
            transport=transport,
        )
        self._breakers: dict[str, _BreakerState] = {}
        self._lock: asyncio.Lock = asyncio.Lock()

    async def __aenter__(self) -> HTTPClient:
        """Async context manager — returns ``self``."""
        return self

    async def __aexit__(self, *_: object) -> None:
        """Close the underlying ``httpx.AsyncClient`` on exit."""
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying connection pool. Safe to call twice."""
        await self._client.aclose()

    # ------------------------------------------------------------------
    # Circuit-breaker helpers
    # ------------------------------------------------------------------

    def _host_of(self, url: str) -> str:
        """Extract the host used as the circuit-breaker key.

        A relative ``url`` is resolved against ``base_url`` the way a URL
        is joined, not by string concatenation: ``"health"`` against
        ``"http://h:8000"`` used to read the port as ``8000health`` and
        raise ``InvalidURL`` before any request was sent.

        Args:
            url (str): Absolute URL or path relative to ``base_url``.

        Returns:
            str: The host, or ``"_unknown_"`` when the URL has none.
        """
        assert _httpx_mod is not None, "guarded by __init__"
        parsed = _httpx_mod.URL(self.base_url).join(url)
        return parsed.host or "_unknown_"

    async def _breaker_check(self, host: str) -> None:
        """Open/half-open gate consulted before each attempt.

        In the half-open state a single probe request is allowed through;
        every call that arrives while it is in flight is rejected, and the
        breaker then resets or re-opens on the probe's outcome. A probe
        whose outcome is never recorded (the call was cancelled, or raised
        an error the loops do not count) stops blocking after another
        ``recovery_seconds``, so the circuit cannot stay shut forever.

        Args:
            host (str): The breaker key.

        Raises:
            CircuitOpenError: When the circuit is open, or half-open with
                the probe still in flight.
        """
        if self.failure_threshold <= 0:
            return
        async with self._lock:
            state = self._breakers.setdefault(host, _BreakerState())
            if state.opened_at == 0.0:
                return
            now = time.monotonic()
            if now - state.opened_at < self.recovery_seconds:
                raise CircuitOpenError(host)
            if (
                state.probe_started_at != 0.0
                and now - state.probe_started_at < self.recovery_seconds
            ):
                raise CircuitOpenError(host)
            state.probe_started_at = now

    async def _breaker_record(self, host: str, *, failed: bool) -> None:
        """Update the breaker state after an attempt finishes.

        Args:
            host (str): The breaker key.
            failed (bool): Whether the call counts as a failure.
        """
        if self.failure_threshold <= 0:
            return
        async with self._lock:
            state = self._breakers.setdefault(host, _BreakerState())
            state.probe_started_at = 0.0
            if failed:
                state.consecutive_failures += 1
                if state.consecutive_failures >= self.failure_threshold:
                    state.opened_at = time.monotonic()
            else:
                state.consecutive_failures = 0
                state.opened_at = 0.0

    # ------------------------------------------------------------------
    # Request loop
    # ------------------------------------------------------------------

    def _should_retry_error(self, exc: BaseException) -> bool:
        """Decide whether a transport failure earns another attempt.

        A connect failure (``ConnectError``, ``ConnectTimeout``) always
        does: the request never reached the server, so nothing was started
        and nothing is redone. So does a dropped connection
        (``RemoteProtocolError``, ``ReadError``, ``WriteError``) and the
        other timeouts. A ``ReadTimeout`` does only under
        ``RetryPolicy.retry_on_read_timeout`` — the request *did* reach
        the server, and for a call whose cost is the server's work the
        retry repeats that work from zero.

        Args:
            exc (BaseException): The error the attempt raised; one of
                :data:`_TRANSPORT_FAILURES`.

        Returns:
            bool: ``True`` when the loop may try again.
        """
        assert _httpx_mod is not None, "guarded by __init__"
        if isinstance(exc, _httpx_mod.ReadTimeout):
            return self.retry_policy.retry_on_read_timeout
        return True

    def _build_headers(
        self,
        explicit: Mapping[str, str] | None,
    ) -> dict[str, str]:
        """Merge the propagated request id into the per-call headers.

        A header passed explicitly on the call wins over the propagated
        id. HTTP header names are case-insensitive, so the presence check
        is too: an explicit ``x-request-id`` suppresses the propagated
        ``X-Request-ID`` instead of sending both values.

        Args:
            explicit (Mapping[str, str] | None): Headers passed on the call.

        Returns:
            dict[str, str]: The headers to send.
        """
        headers: dict[str, str] = dict(explicit or {})
        if not self.propagate_request_id:
            return headers
        wanted: str = self.request_id_header.lower()
        if any(name.lower() == wanted for name in headers):
            return headers
        request_id = get_request_id()
        if request_id is not None:
            headers[self.request_id_header] = request_id
        return headers

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: object = None,
        data: HTTPRequestData | None = None,
        content: HTTPRequestContent | None = None,
        files: HTTPRequestFiles | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        """Perform an HTTP request with retries and circuit-breaker.

        Args:
            method (str): HTTP verb (``"GET"``, ``"POST"``, ...).
            url (str): Absolute URL or path relative to ``base_url``.
            params (Mapping[str, Any] | None): Query-string params.
            json (object): JSON-serializable body. Mutually exclusive
                with ``data``, ``content`` and ``files``.
            data (HTTPRequestData | None): Form fields. Alone it is sent
                ``application/x-www-form-urlencoded``; alongside
                ``files`` it becomes the scalar half of the multipart
                body.
            content (HTTPRequestContent | None): Raw body — ``bytes``,
                ``str``, or an iterable of chunks — for a media type that
                is neither JSON nor a form.
            files (HTTPRequestFiles | None): Multipart file parts, in any
                shape httpx accepts: ``{name: bytes}``, ``{name: (filename,
                bytes)}``, or ``{name: (filename, bytes, content_type)}``.
            headers (Mapping[str, str] | None): Per-request headers
                merged on top of ``default_headers`` + propagated
                ``X-Request-ID``.
            timeout (float | None): Override for this call.

        Returns:
            httpx.Response: The successful response. Caller checks
            ``response.status_code`` for 4xx outcomes (those are
            **not** retried).

        Raises:
            CircuitOpenError: When the per-host breaker is open.
            httpx.HTTPError: When all attempts failed (last
                exception is re-raised).

        Notes:
            The trailing raise is defensive only: the retry loop either
            returns a response or raises, so it should never be
            reached.

            **A body that cannot be replayed is not retried.** Retrying
            re-sends the same arguments, and a stream handed to
            ``content`` or ``files`` is already drained by then, so
            attempt two would upload a truncated body that the server
            has no way to tell from a short file. Pass ``bytes`` to keep
            the retries.
        """
        assert _httpx_mod is not None, "guarded by __init__"
        host = self._host_of(url)
        await self._breaker_check(host)

        merged_headers = self._build_headers(headers)
        max_attempts = (
            self.retry_policy.max_attempts if _body_is_replayable(content, files) else 1
        )
        last_exc: BaseException | None = None
        last_response: httpx.Response | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                response = await self._client.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    data=data,
                    content=content,
                    files=files,
                    headers=merged_headers,
                    timeout=timeout if timeout is not None else self.timeout,
                )
            except _TRANSPORT_FAILURES as exc:
                last_exc = exc
                if attempt == max_attempts or not self._should_retry_error(exc):
                    await self._breaker_record(host, failed=True)
                    raise
                await asyncio.sleep(self.retry_policy.sleep_for(attempt))
                continue

            if response.status_code in self.retry_policy.retry_statuses:
                last_response = response
                if attempt == max_attempts:
                    await self._breaker_record(host, failed=True)
                    return response
                await asyncio.sleep(self.retry_policy.sleep_for(attempt))
                continue

            await self._breaker_record(host, failed=False)
            return response

        if last_response is not None:
            return last_response
        assert last_exc is not None
        raise last_exc  # pragma: no cover

    # ------------------------------------------------------------------
    # Verb-level conveniences
    # ------------------------------------------------------------------

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        """Shortcut for ``request("GET", url, ...)``.

        Args:
            url (str): Absolute URL, or a path resolved against ``base_url``.
            **kwargs (Any): Extra arguments forwarded to httpx.

        Returns:
            httpx.Response: The server's response.
        """
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        """Shortcut for ``request("POST", url, ...)``.

        Args:
            url (str): Absolute URL, or a path resolved against ``base_url``.
            **kwargs (Any): Extra arguments forwarded to httpx.

        Returns:
            httpx.Response: The server's response.
        """
        return await self.request("POST", url, **kwargs)

    async def put(self, url: str, **kwargs: Any) -> httpx.Response:
        """Shortcut for ``request("PUT", url, ...)``.

        Args:
            url (str): Absolute URL, or a path resolved against ``base_url``.
            **kwargs (Any): Extra arguments forwarded to httpx.

        Returns:
            httpx.Response: The server's response.
        """
        return await self.request("PUT", url, **kwargs)

    async def patch(self, url: str, **kwargs: Any) -> httpx.Response:
        """Shortcut for ``request("PATCH", url, ...)``.

        Args:
            url (str): Absolute URL, or a path resolved against ``base_url``.
            **kwargs (Any): Extra arguments forwarded to httpx.

        Returns:
            httpx.Response: The server's response.
        """
        return await self.request("PATCH", url, **kwargs)

    async def delete(self, url: str, **kwargs: Any) -> httpx.Response:
        """Shortcut for ``request("DELETE", url, ...)``.

        Args:
            url (str): Absolute URL, or a path resolved against ``base_url``.
            **kwargs (Any): Extra arguments forwarded to httpx.

        Returns:
            httpx.Response: The server's response.
        """
        return await self.request("DELETE", url, **kwargs)

    # ------------------------------------------------------------------
    # Streaming
    # ------------------------------------------------------------------

    async def stream(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: object = None,
        data: HTTPRequestData | None = None,
        content: HTTPRequestContent | None = None,
        files: HTTPRequestFiles | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> AsyncGenerator[str, None]:
        """Stream a response body line by line (e.g. NDJSON).

        Retries and the circuit-breaker cover **only opening the stream** —
        network errors and retryable statuses on the initial response are
        retried with the same backoff as :meth:`request`. Once the first line
        is yielded the connection is committed, so a mid-stream failure
        (including a ``ReadTimeout`` between two chunks) propagates to the
        caller instead of re-sending the request and replaying lines the
        caller already consumed. A non-success status that is not going to be
        retried raises ``httpx.HTTPStatusError`` before any line is yielded, so
        the caller never has to inspect ``status_code`` on a stream; its body
        is read first, so ``exc.response.content`` carries the server's
        message (a failure reading that body is swallowed, so it never turns
        the status error into a retry). Closing the generator early -- a
        ``break``, a client that disconnects -- closes the connection right
        away rather than at garbage collection.

        Args:
            method (str): HTTP verb.
            url (str): Absolute URL or path relative to ``base_url``.
            params (Mapping[str, Any] | None): Query-string params.
            json (object): JSON-serializable body.
            data (HTTPRequestData | None): Form body.
            content (HTTPRequestContent | None): Raw body.
            files (HTTPRequestFiles | None): Multipart files.
            headers (Mapping[str, str] | None): Per-request headers merged on
                top of the defaults + propagated ``X-Request-ID``.
            timeout (float | None): Override for this call.

        Yields:
            str: Decoded response lines, in order (empty lines included — the
            caller skips them).

        Raises:
            CircuitOpenError: When the per-host breaker is open.
            httpx.HTTPStatusError: When the (final) response status is not a
                success and is not retried.
            httpx.HTTPError: When every open attempt failed with a network
                error (the last exception is re-raised).
        """
        pieces = self._stream(
            method,
            url,
            lines=True,
            params=params,
            json=json,
            data=data,
            content=content,
            files=files,
            headers=headers,
            timeout=timeout,
        )
        async with aclosing(pieces):
            async for line in pieces:
                yield line if isinstance(line, str) else line.decode()

    async def stream_bytes(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: object = None,
        data: HTTPRequestData | None = None,
        content: HTTPRequestContent | None = None,
        files: HTTPRequestFiles | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> AsyncGenerator[bytes, None]:
        """Stream a response body as raw byte chunks (audio, files).

        The same retry, circuit-breaker and error contract as :meth:`stream`
        -- retries only while opening, the connection committed once the
        first chunk is yielded -- for a body that is not text: a WAV or PCM
        stream, a file download. Chunks arrive as the server flushes them.

        Args:
            method (str): HTTP verb.
            url (str): Absolute URL or path relative to ``base_url``.
            params (Mapping[str, Any] | None): Query-string params.
            json (object): JSON-serializable body.
            data (HTTPRequestData | None): Form body.
            content (HTTPRequestContent | None): Raw body.
            files (HTTPRequestFiles | None): Multipart files.
            headers (Mapping[str, str] | None): Per-request headers.
            timeout (float | None): Override for this call.

        Yields:
            bytes: The body, chunk by chunk, in order.

        Raises:
            CircuitOpenError: When the per-host breaker is open.
            httpx.HTTPStatusError: When the (final) response status is not a
                success and is not retried; ``exc.response.content`` holds
                the error body.
            httpx.HTTPError: When every open attempt failed with a network
                error.
        """
        pieces = self._stream(
            method,
            url,
            lines=False,
            params=params,
            json=json,
            data=data,
            content=content,
            files=files,
            headers=headers,
            timeout=timeout,
        )
        async with aclosing(pieces):
            async for chunk in pieces:
                yield chunk if isinstance(chunk, bytes) else chunk.encode()

    async def _stream(
        self,
        method: str,
        url: str,
        *,
        lines: bool,
        params: Mapping[str, Any] | None,
        json: object,
        data: HTTPRequestData | None,
        content: HTTPRequestContent | None,
        files: HTTPRequestFiles | None,
        headers: Mapping[str, str] | None,
        timeout: float | None,
    ) -> AsyncGenerator[str | bytes, None]:
        """Open a streamed response with retries and yield lines or chunks.

        Args:
            method (str): HTTP verb.
            url (str): Absolute URL or path relative to ``base_url``.
            lines (bool): Yield decoded lines (``True``) or raw byte chunks.
            params (Mapping[str, Any] | None): Query-string params.
            json (object): JSON-serializable body.
            data (HTTPRequestData | None): Form body.
            content (HTTPRequestContent | None): Raw body.
            files (HTTPRequestFiles | None): Multipart files.
            headers (Mapping[str, str] | None): Per-request headers.
            timeout (float | None): Override for this call.

        Yields:
            str | bytes: Lines or chunks, in order.

        Raises:
            CircuitOpenError: When the per-host breaker is open.
            httpx.HTTPStatusError: When the final status is not a success.
            httpx.HTTPError: When every open attempt failed.
        """
        assert _httpx_mod is not None, "guarded by __init__"
        host = self._host_of(url)
        await self._breaker_check(host)
        merged_headers = self._build_headers(headers)
        per_timeout = timeout if timeout is not None else self.timeout
        max_attempts = (
            self.retry_policy.max_attempts if _body_is_replayable(content, files) else 1
        )

        yielded = False
        for attempt in range(1, max_attempts + 1):
            retry_status = False
            try:
                async with self._client.stream(
                    method,
                    url,
                    params=params,
                    json=json,
                    data=data,
                    content=content,
                    files=files,
                    headers=merged_headers,
                    timeout=per_timeout,
                ) as response:
                    is_last = attempt == max_attempts
                    if (
                        response.status_code in self.retry_policy.retry_statuses
                        and not is_last
                    ):
                        retry_status = True
                    else:
                        if response.is_error:
                            with suppress(_httpx_mod.HTTPError):
                                await response.aread()
                        response.raise_for_status()
                        await self._breaker_record(host, failed=False)
                        pieces: AsyncIterator[str | bytes] = (
                            response.aiter_lines() if lines else response.aiter_bytes()
                        )
                        async for piece in pieces:
                            yielded = True
                            yield piece
                        return
            except _TRANSPORT_FAILURES as exc:
                if (
                    yielded
                    or attempt == max_attempts
                    or not self._should_retry_error(exc)
                ):
                    await self._breaker_record(host, failed=True)
                    raise
                await asyncio.sleep(self.retry_policy.sleep_for(attempt))
                continue
            except _httpx_mod.HTTPStatusError as exc:
                await self._breaker_record(
                    host,
                    failed=exc.response.status_code in self.retry_policy.retry_statuses,
                )
                raise

            if retry_status:
                await asyncio.sleep(self.retry_policy.sleep_for(attempt))
                continue


__all__: list[str] = [
    "REQUEST_ID_HEADER",
    "CircuitOpenError",
    "HTTPClient",
    "HTTPFileContent",
    "HTTPFilePart",
    "HTTPRequestContent",
    "HTTPRequestData",
    "HTTPRequestFiles",
    "RetryPolicy",
]

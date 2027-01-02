"""Encoder, in-memory queue and FastAPI helper for SSE responses."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import re
from collections.abc import (
    AsyncIterable,
    AsyncIterator,
    Awaitable,
    Callable,
    Mapping,
    Sequence,
)
from dataclasses import dataclass
from typing import Any, Literal, TypeAlias

from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

OverflowPolicy = Literal["drop_oldest", "drop_newest", "block"]
"""How :class:`EventStream` reacts when its bounded queue is full.

* ``"drop_oldest"`` (default) — evict the oldest queued event to make
  room for the new one. Keeps the freshest data; best for live tickers
  / progress where stale frames are worthless.
* ``"drop_newest"`` — discard the incoming event, keep the backlog.
  Best when every early event matters and later ones are redundant.
* ``"block"`` — apply backpressure: :meth:`EventStream.publish` waits
  until the consumer drains a slot. Use only when the producer is
  dedicated to a single connection and losing events is unacceptable.
"""

SSEData: TypeAlias = (
    str | bytes | Mapping[str, Any] | Sequence[Any] | int | float | bool | None
)
"""Payload accepted by the SSE publishers (:meth:`EventStream.publish`,
:meth:`SSEBroker.publish`, and the :class:`ServerSentEvent` ``data`` field).

``str`` and ``bytes`` are written to the wire as-is; every other value is
JSON-encoded (``json.dumps(..., default=str)``) before transmission. The
union spells out the JSON value shapes — objects (``Mapping``), arrays
(``Sequence``) and the scalars ``str`` / ``int`` / ``float`` / ``bool`` /
``None``. To send an arbitrary object that only serializes via
``default=str`` (e.g. a bare ``UUID``), wrap it in ``str(...)`` or a dict
first.
"""

_SSE_HEADERS: dict[str, str] = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}
"""Default response headers for SSE streams.

``X-Accel-Buffering: no`` disables nginx response buffering so each
event reaches the browser immediately; the other two stop
intermediate proxies from caching the long-lived response.
"""

_LINE_BREAK: re.Pattern[str] = re.compile(r"\r\n|\r|\n")
"""The three line terminators the SSE parser recognizes.

The WHATWG event-stream grammar ends a line at CRLF, a lone CR or a lone
LF, and at nothing else. ``str.splitlines`` also splits on ``\\x0b``,
``\\x0c``, ``\\x1c``-``\\x1e``, ``\\x85``, ``\\u2028`` and ``\\u2029``, which
the browser keeps inside a line, so splitting ``data`` with it rewrote
those characters into line feeds on the client.
"""


def _reject_line_break(field: str, value: str) -> None:
    """Refuse a single-line SSE field value that would split the frame.

    ``event`` and ``id`` are written as one ``name: value`` line. A CR or
    LF inside the value ends that line early, and whatever follows is
    parsed as a field of its own: ``event="a\\ndata: x"`` delivers a forged
    ``data:`` line, ``id="1\\r\\nevent: admin"`` routes the frame to another
    listener. Stripping the break would silently change the value the
    caller routes on, so the value is refused instead.

    Args:
        field (str): The field name, for the error message.
        value (str): The value to check.

    Raises:
        ValueError: When ``value`` contains ``\\r`` or ``\\n``.
    """
    if "\r" in value or "\n" in value:
        raise ValueError(
            f"SSE {field!r} must not contain a line break (CR or LF); "
            f"it would inject fields into the frame: {value!r}",
        )


@dataclass(slots=True)
class ServerSentEvent:
    """A single SSE frame.

    Encodes to the line-based wire format defined by the spec
    (https://html.spec.whatwg.org/multipage/server-sent-events.html).
    ``data`` may be a string, bytes, or any JSON-serializable Python
    object — non-string payloads are JSON-encoded before transmission.

    Attributes:
        data (SSEData): The event payload.
        event (str | None): Optional event name; the browser routes
            ``EventSource.addEventListener(name, ...)`` by this.
        id (str | None): Optional ``Last-Event-ID`` value used by
            the browser to resume after a reconnect.
        retry (int | None): Reconnection delay (milliseconds) the
            browser should use after a connection drop.
        comment (str | None): Optional comment prepended to the frame
            (renders as ``: comment``); useful for heartbeats. A
            multi-line comment renders one ``: `` line per line.

    Raises:
        ValueError: At construction and at :meth:`encode`, when
            ``event`` or ``id`` contains a CR or LF, when ``id`` contains
            NUL, or when ``retry`` is not a non-negative ``int``.
    """

    data: SSEData = ""
    event: str | None = None
    id: str | None = None
    retry: int | None = None
    comment: str | None = None

    def __post_init__(self) -> None:
        """Validate the single-line fields as soon as the frame is built.

        Failing here puts the error at the ``publish`` call that carried
        the bad value, instead of in the middle of a response that has
        already started streaming.

        Raises:
            ValueError: See :meth:`_validate`.
        """
        self._validate()

    def _validate(self) -> None:
        """Check that ``event``, ``id`` and ``retry`` fit in one field line.

        ``id`` also refuses NUL: the WHATWG parser ignores an ``id`` field
        whose value contains U+0000, so the frame would reach the browser
        without the id the caller meant to resume from. ``retry`` must be
        a non-negative ``int`` (``bool`` excluded), because the parser
        ignores a ``retry`` value that is not all ASCII digits.

        Raises:
            ValueError: When a field would break or be ignored on the wire.
        """
        if self.event is not None:
            _reject_line_break("event", self.event)
        if self.id is not None:
            _reject_line_break("id", self.id)
            if "\x00" in self.id:
                raise ValueError(
                    f"SSE 'id' must not contain NUL; the browser ignores it: "
                    f"{self.id!r}",
                )
        if self.retry is not None and (
            not isinstance(self.retry, int)
            or isinstance(self.retry, bool)
            or self.retry < 0
        ):
            raise ValueError(
                f"SSE 'retry' must be a non-negative int, got {self.retry!r}",
            )

    def encode(self) -> str:
        """Render the event as the wire-format string.

        A frame that carries no payload and no ``event`` name, but does
        carry ``comment``, ``id`` or ``retry``, is a **control frame**:
        it gets no ``data:`` line at all. That line is what makes the
        browser dispatch, even when it looks empty — ``data: `` parses to
        a data buffer holding a single line feed, and the dispatch step
        strips that feed and delivers the empty string as a ``message``
        event. Writing it therefore turned the idle ``: keepalive``
        heartbeat into an event that every consumer listening on
        ``onmessage`` received as business data. Measured in Chromium
        over ``EventSource``: ``: keepalive\\ndata: \\n\\n`` fires
        ``onmessage``, ``: keepalive\\n\\n`` fires nothing.

        A frame that names an ``event`` keeps its ``data:`` line when the
        payload is empty, because a named event with an empty body is
        meant to dispatch; so does a bare ``ServerSentEvent()``.

        ``data`` and ``comment`` are split on CRLF, CR and LF only — the
        terminators the parser recognizes — into one ``data:`` / ``: ``
        line each, so a multi-line value round-trips and cannot inject a
        field. The fields are re-validated here because the dataclass is
        mutable.

        Returns:
            str: The encoded event, including the trailing blank line
            that marks frame boundaries.

        Raises:
            ValueError: See :meth:`_validate`.
        """
        self._validate()
        lines: list[str] = []
        if self.comment is not None:
            lines.extend(f": {line}" for line in _LINE_BREAK.split(self.comment))
        if self.event is not None:
            lines.append(f"event: {self.event}")
        if self.id is not None:
            lines.append(f"id: {self.id}")
        if self.retry is not None:
            lines.append(f"retry: {self.retry}")

        payload: str
        if isinstance(self.data, bytes):
            payload = self.data.decode("utf-8")
        elif isinstance(self.data, str):
            payload = self.data
        else:
            payload = json.dumps(self.data, default=str)

        is_control_frame: bool = (
            payload == ""
            and self.event is None
            and (
                self.comment is not None
                or self.id is not None
                or self.retry is not None
            )
        )
        if not is_control_frame:
            lines.extend(f"data: {chunk}" for chunk in _LINE_BREAK.split(payload))
        return "\n".join(lines) + "\n\n"


class EventStream:
    """Async in-memory queue feeding one SSE HTTP connection.

    A handler builds one stream per client request, ``publish``-es
    events from anywhere in the application (background tasks,
    websockets, dependency callbacks), and passes :meth:`stream` to
    :func:`sse_response`. A ``None`` enqueued by :meth:`close`
    terminates the iteration so the response completes cleanly.

    Heartbeats are emitted when the queue stays empty for longer than
    ``heartbeat_seconds``; this keeps load-balancers from closing idle
    TCP connections. By default the beat is an SSE comment
    (``: keepalive``), which the browser never surfaces to JavaScript.
    Pass ``heartbeat_event`` to send a real event instead, for a client
    that watches the beat to know the connection is alive.

    **Backpressure.** The internal queue is **bounded** (``max_queue``)
    so a slow or stalled client cannot make a busy producer grow the
    queue without limit and exhaust memory. When the queue fills, the
    ``overflow`` policy decides what gives — evict the oldest event
    (default), drop the incoming one, or block the producer.
    :meth:`close` never waits on the queue: it returns at once, and the
    consumer still receives every event queued before it.
    :attr:`dropped_events` counts every event lost to overflow so you can
    surface it in metrics / logs.

    Attributes:
        heartbeat_seconds (float | None): Idle interval that triggers
            a heartbeat. ``None`` disables heartbeats.
        heartbeat_event (ServerSentEvent | Callable[[], ServerSentEvent] | None):
            What the heartbeat puts on the wire. ``None`` keeps the
            comment frame.
        max_queue (int): Maximum number of buffered events. ``0``
            disables the bound (unbounded — pre-0.91 behavior).
        overflow (OverflowPolicy): What happens when the queue is full.
    """

    def __init__(
        self,
        *,
        heartbeat_seconds: float | None = 15.0,
        heartbeat_event: ServerSentEvent | Callable[[], ServerSentEvent] | None = None,
        max_queue: int = 1000,
        overflow: OverflowPolicy = "drop_oldest",
    ) -> None:
        """Initialize the stream.

        Args:
            heartbeat_seconds (float | None): Idle interval before
                a heartbeat is emitted.
            heartbeat_event (ServerSentEvent | Callable[[], ServerSentEvent] | None):
                The frame the heartbeat emits. ``None`` (the default)
                emits ``ServerSentEvent(comment="keepalive")``, which
                keeps the connection warm without waking the browser.
                Pass a :class:`ServerSentEvent` to make the beat visible
                to the client instead — a comment does **not** fire
                ``onmessage``, so a client that treats the beat as proof
                of a live connection has nothing to listen for. Pass a
                callable to build a fresh frame per beat, which is what
                stamping a timestamp into the payload needs.
            max_queue (int): Maximum buffered events before ``overflow``
                kicks in. ``0`` disables the bound. Defaults to ``1000``.
            overflow (OverflowPolicy): Overflow reaction. Defaults to
                ``"drop_oldest"``.

        Notes:
            Only ``"block"`` gets a hard-bounded queue, because only it wants
            real backpressure. The drop policies keep an unbounded queue and
            enforce the bound by hand on data events, which is what keeps the
            close sentinel from ever being blocked or evicted — the stream can
            always be terminated.
        """
        native_maxsize: int = (
            max_queue if (max_queue > 0 and overflow == "block") else 0
        )
        self._queue: asyncio.Queue[ServerSentEvent | None] = asyncio.Queue(
            maxsize=native_maxsize,
        )
        self.heartbeat_seconds: float | None = heartbeat_seconds
        self.heartbeat_event: ServerSentEvent | Callable[[], ServerSentEvent] | None = (
            heartbeat_event
        )
        self.max_queue: int = max_queue
        self.overflow: OverflowPolicy = overflow
        self._dropped: int = 0
        self._closing: bool = False

    @property
    def dropped_events(self) -> int:
        """Return how many events were discarded by the overflow policy.

        Returns:
            int: Count of events lost to ``drop_oldest`` / ``drop_newest``
            since the stream was created. Under ``"block"`` or an unbounded
            queue it only counts the events still queued when
            :class:`~tempest_fastapi_sdk.sse.SSEBroker` drops the stream for
            exceeding its ``publish_timeout``.
        """
        return self._dropped

    def _abort(self) -> None:
        """End the stream now, discarding whatever is still queued.

        The way out for a stream whose consumer stopped reading under
        ``"block"``: :meth:`close` would wait behind the full queue like any
        other put. Clearing the queue frees the slot the close sentinel needs,
        so the stream ends as soon as its consumer next reads. Synchronous, so
        no other task can refill the queue between the clear and the put.
        """
        while True:
            try:
                item = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item is not None:
                self._dropped += 1
        self._queue.put_nowait(None)

    async def _put(self, item: ServerSentEvent) -> None:
        """Enqueue ``item`` honoring ``max_queue`` and ``overflow``.

        Args:
            item (ServerSentEvent): The event to enqueue.

        Notes:
            Two cases put straight through with no bound applied:
            ``"block"`` mode and an unbounded stream. No data event is ever
            dropped for them. Past the bound, ``"drop_newest"`` discards the
            incoming event and ``"drop_oldest"`` evicts the stalest queued one
            to make room.
        """
        if self.max_queue <= 0 or self.overflow == "block":
            await self._queue.put(item)
            return
        if self._queue.qsize() < self.max_queue:
            self._queue.put_nowait(item)
            return
        if self.overflow == "drop_newest":
            self._dropped += 1
            return
        try:
            self._queue.get_nowait()
            self._dropped += 1
        except asyncio.QueueEmpty:  # pragma: no cover - race: drained meanwhile
            pass
        self._queue.put_nowait(item)

    async def publish(
        self,
        data: SSEData = "",
        *,
        event: str | None = None,
        id: str | None = None,
        retry: int | None = None,
    ) -> None:
        """Enqueue a new event for delivery.

        Args:
            data (SSEData): The payload (string, bytes or JSON-serializable).
            event (str | None): Optional event name.
            id (str | None): Optional Last-Event-ID.
            retry (int | None): Optional reconnect hint in milliseconds.

        Raises:
            ValueError: When ``event`` / ``id`` / ``retry`` cannot be written
                as one SSE field line (see :class:`ServerSentEvent`).
        """
        await self._put(
            ServerSentEvent(data=data, event=event, id=id, retry=retry),
        )

    async def publish_event(self, event: ServerSentEvent) -> None:
        """Enqueue a pre-built :class:`ServerSentEvent`.

        Args:
            event (ServerSentEvent): The event to enqueue.
        """
        await self._put(event)

    async def close(self) -> None:
        """Signal the stream to end after draining queued events.

        Never waits. Under ``"block"`` with a full queue, ``await
        queue.put(None)`` used to wait for a slot that a consumer which
        stopped reading never frees, so ``close`` hung forever. Now the
        stream is marked closing and the sentinel goes in only if a slot
        is free; when it does not fit, :meth:`stream` ends on its own
        once it has drained the queue. No queued event is discarded.
        """
        self._closing = True
        with contextlib.suppress(asyncio.QueueFull):
            self._queue.put_nowait(None)

    def response(
        self,
        *,
        on_disconnect: Callable[[], object] | None = None,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> StreamingResponse:
        """Return an SSE :class:`StreamingResponse` wired to this stream.

        Convenience over ``sse_response(self.stream(), ...)`` that also
        threads ``on_disconnect`` — run when the client goes away — so a
        producer bound to this connection is torn down without hand-rolled
        ``try/finally`` boilerplate at every call site.

        Args:
            on_disconnect (Callable[[], object] | None): Called (awaited
                if it returns an awaitable) once, when the response ends:
                the client disconnected or the stream finished, even if no
                frame was read. Cancel the producer task here. Whatever it
                returns is discarded, so a callback with a return value
                of its own — ``task.cancel``, which returns ``bool`` —
                is as valid as one returning ``None``.
            status_code (int): HTTP status. Defaults to ``200``.
            headers (dict[str, str] | None): Extra headers to attach.

        Returns:
            StreamingResponse: A ready-to-return SSE response.
        """
        return sse_response(
            self.stream(),
            on_disconnect=on_disconnect,
            status_code=status_code,
            headers=headers,
        )

    def _heartbeat_frame(self) -> ServerSentEvent:
        """Build the frame this beat puts on the wire.

        Resolved per beat rather than once, because a callable exists
        precisely for the payload that changes — a timestamp, a counter,
        a queue depth. A fixed event costs one re-encode per idle
        interval, which is not a rate worth optimizing.

        Returns:
            ServerSentEvent: The configured frame, or the default
            ``: keepalive`` comment when none was configured.
        """
        if self.heartbeat_event is None:
            return ServerSentEvent(comment="keepalive")
        if callable(self.heartbeat_event):
            return self.heartbeat_event()
        return self.heartbeat_event

    async def stream(self) -> AsyncIterator[bytes]:
        """Yield encoded SSE bytes until :meth:`close` is invoked.

        Yields:
            bytes: An encoded SSE frame ready to write to the wire.
        """
        while True:
            if self._closing and self._queue.empty():
                return
            event: ServerSentEvent | None
            if self.heartbeat_seconds is not None:
                try:
                    event = await asyncio.wait_for(
                        self._queue.get(),
                        timeout=self.heartbeat_seconds,
                    )
                except TimeoutError:
                    yield self._heartbeat_frame().encode().encode("utf-8")
                    continue
            else:
                event = await self._queue.get()
            if event is None:
                return
            yield event.encode().encode("utf-8")


class _GuardedSSEResponse(StreamingResponse):
    """An SSE response that always runs ``on_disconnect``, and only once.

    The callback cannot live in the generator of the body: a generator that
    never started has no ``finally`` to run. That is the case of a ``HEAD``,
    which FastAPI 0.170.0 and later answer without reading the body, and of a
    client that left before the first frame.
    """

    def __init__(
        self,
        body: AsyncIterable[bytes],
        *,
        on_disconnect: Callable[[], object],
        status_code: int,
        headers: dict[str, str],
        media_type: str,
    ) -> None:
        """Initialize the response.

        Args:
            body (AsyncIterable[bytes]): The byte stream.
            on_disconnect (Callable[[], object]): Cleanup callback, awaited
                when it returns an awaitable and discarded otherwise.
            status_code (int): HTTP status code.
            headers (dict[str, str]): Response headers.
            media_type (str): Content type.
        """
        super().__init__(
            _guard_stream(body, self._disconnect),
            status_code=status_code,
            headers=headers,
            media_type=media_type,
        )
        self._on_disconnect: list[Callable[[], object]] = [on_disconnect]

    async def _disconnect(self) -> None:
        """Run the callback, unless it already ran.

        The list is shared with the copy of the response FastAPI makes for a
        ``HEAD``.
        """
        if not self._on_disconnect:
            return
        result = self._on_disconnect.pop()()
        if inspect.isawaitable(result):
            await result

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Send the response and run the callback.

        Args:
            scope (Scope): The ASGI scope.
            receive (Receive): The ASGI receive channel.
            send (Send): The ASGI send channel.
        """
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._disconnect()


async def _guard_stream(
    stream: AsyncIterable[bytes],
    disconnect: Callable[[], Awaitable[None]],
) -> AsyncIterator[bytes]:
    """Relay ``stream`` and run ``disconnect`` once it finishes.

    For a body iterated outside the response, such as in a test.

    Args:
        stream (AsyncIterable[bytes]): The wrapped byte stream.
        disconnect (Callable[[], Awaitable[None]]): The cleanup.

    Yields:
        bytes: Each frame produced by ``stream``.
    """
    try:
        async for chunk in stream:
            yield chunk
    finally:
        await disconnect()


def sse_response(
    stream: AsyncIterable[bytes],
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
    on_disconnect: Callable[[], object] | None = None,
) -> StreamingResponse:
    """Wrap ``stream`` in a Starlette ``text/event-stream`` response.

    Adds the SSE-specific headers (``Cache-Control: no-cache``,
    ``Connection: keep-alive``, ``X-Accel-Buffering: no``) so
    intermediate proxies don't buffer or cache the long-lived
    response. Caller-supplied ``headers`` are layered **below** the
    SSE defaults so the three critical headers above cannot be
    accidentally overridden — pass extra metadata, not replacements.
    The override is case-insensitive, as HTTP header names are: a
    caller's ``cache-control`` is replaced, not sent alongside
    ``Cache-Control: no-cache``, which would let a proxy honor the
    caller's ``max-age`` and cache the stream.

    Pass ``on_disconnect`` to run cleanup when the client goes away: cancel
    a bound producer task there, or call :meth:`SSEBroker.unregister`. It
    runs once, and also when the body is never read, as in the answer to a
    ``HEAD``, which a ``finally`` in your own generator would miss.

    Args:
        stream (AsyncIterable[bytes]): The byte stream produced by
            :meth:`EventStream.stream` (or any compatible generator).
        status_code (int): HTTP status code. Defaults to ``200``.
        headers (dict[str, str] | None): Extra headers to attach.
        on_disconnect (Callable[[], object] | None): Cleanup callback
            run (and awaited if it returns an awaitable) when the stream
            ends or the client disconnects. ``None`` skips it.

    Returns:
        StreamingResponse: A ready-to-return SSE response.
    """
    reserved: set[str] = {name.lower() for name in _SSE_HEADERS}
    merged: dict[str, str] = {
        name: value
        for name, value in (headers or {}).items()
        if name.lower() not in reserved
    }
    merged.update(_SSE_HEADERS)
    if on_disconnect is not None:
        return _GuardedSSEResponse(
            stream,
            on_disconnect=on_disconnect,
            status_code=status_code,
            headers=merged,
            media_type="text/event-stream",
        )
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        status_code=status_code,
        headers=merged,
    )


__all__: list[str] = [
    "EventStream",
    "OverflowPolicy",
    "SSEData",
    "ServerSentEvent",
    "sse_response",
]

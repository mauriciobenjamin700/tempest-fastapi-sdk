"""Frame-integrity, header-merge and close-under-backpressure tests (#1051)."""

import asyncio
import re
from collections.abc import AsyncIterator

import fakeredis.aioredis as fakeredis_async
import pytest

from tempest_fastapi_sdk.sse import (
    EventStream,
    ServerSentEvent,
    SSEBroker,
    sse_response,
)

LINE_BREAKS: list[str] = ["\n", "\r", "\r\n"]


def parse_stream(text: str) -> list[dict[str, str]]:
    """Parse an event stream the way the WHATWG algorithm does.

    Only what the assertions need: lines end at CRLF, CR or LF; a blank
    line dispatches; ``data`` lines join with LF and lose one trailing LF;
    an ``id`` containing NUL is ignored; comments are skipped.

    Args:
        text (str): The encoded stream.

    Returns:
        list[dict[str, str]]: One field map per dispatched frame.
    """
    frames: list[dict[str, str]] = []
    fields: dict[str, str] = {}
    data: list[str] = []
    for line in re.split(r"\r\n|\r|\n", text):
        if line == "":
            if data or fields:
                if data:
                    fields["data"] = "\n".join(data)
                frames.append(fields)
            fields, data = {}, []
            continue
        if line.startswith(":"):
            continue
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if name == "data":
            data.append(value)
        elif name == "id" and "\x00" in value:
            continue
        else:
            fields[name] = value
    return frames


class TestSingleLineFields:
    @pytest.mark.parametrize("brk", LINE_BREAKS)
    def test_event_with_line_break_is_refused(self, brk: str) -> None:
        with pytest.raises(ValueError, match="'event' must not contain a line break"):
            ServerSentEvent(data="ok", event=f"a{brk}data: injected")

    @pytest.mark.parametrize("brk", LINE_BREAKS)
    def test_id_with_line_break_is_refused(self, brk: str) -> None:
        with pytest.raises(ValueError, match="'id' must not contain a line break"):
            ServerSentEvent(data="ok", id=f"1{brk}event: admin")

    def test_id_with_nul_is_refused(self) -> None:
        with pytest.raises(ValueError, match="'id' must not contain NUL"):
            ServerSentEvent(data="ok", id="a\x00b")

    @pytest.mark.parametrize("retry", [-1, True])
    def test_retry_that_is_not_a_non_negative_int_is_refused(self, retry: int) -> None:
        with pytest.raises(ValueError, match="'retry' must be a non-negative int"):
            ServerSentEvent(data="ok", retry=retry)

    def test_encode_revalidates_a_mutated_frame(self) -> None:
        frame = ServerSentEvent(data="ok", event="safe")
        frame.event = "a\ndata: injected"
        with pytest.raises(ValueError, match="'event'"):
            frame.encode()

    def test_clean_fields_still_encode(self) -> None:
        encoded = ServerSentEvent(data="ok", event="e", id="7", retry=0).encode()
        assert parse_stream(encoded) == [
            {"event": "e", "id": "7", "retry": "0", "data": "ok"}
        ]


class TestMultiLineValues:
    @pytest.mark.parametrize("brk", LINE_BREAKS)
    def test_comment_line_breaks_cannot_inject_fields(self, brk: str) -> None:
        encoded = ServerSentEvent(
            data="ok", comment=f"x{brk}data: evil{brk}event: admin"
        ).encode()
        assert encoded == ": x\n: data: evil\n: event: admin\ndata: ok\n\n"
        assert parse_stream(encoded) == [{"data": "ok"}]

    @pytest.mark.parametrize(
        "payload",
        ["a\nb", "x\r\ny\rz", "a\n", "\n", "a\u2028b", "a\x0bb\x1cc\x85d"],
    )
    def test_data_round_trips_through_the_parser(self, payload: str) -> None:
        encoded = ServerSentEvent(data=payload).encode()
        expected = re.sub(r"\r\n|\r", "\n", payload)
        assert parse_stream(encoded) == [{"data": expected}]


class TestPublishersRefuseEarly:
    async def test_event_stream_publish_raises_and_enqueues_nothing(self) -> None:
        stream = EventStream(heartbeat_seconds=None)
        with pytest.raises(ValueError):
            await stream.publish("ok", event="a\ndata: x")
        await stream.close()
        assert [chunk async for chunk in stream.stream()] == []

    async def test_local_broker_publish_raises(self) -> None:
        broker = SSEBroker(heartbeat_seconds=None)
        with pytest.raises(ValueError):
            await broker.publish("room", "ok", id="1\r\nevent: admin")
        with pytest.raises(ValueError):
            await broker.broadcast("ok", event="a\rb")

    async def test_redis_broker_raises_before_publish(self) -> None:
        redis = fakeredis_async.FakeRedis(decode_responses=True)
        pubsub = redis.pubsub()
        await pubsub.psubscribe("t1051:*")
        await pubsub.get_message(timeout=1)
        broker = SSEBroker(redis=redis, heartbeat_seconds=None, channel_prefix="t1051")
        with pytest.raises(ValueError):
            await broker.publish("room", "ok", event="a\ndata: x")
        assert await pubsub.get_message(timeout=0.2) is None
        await broker.publish("room", "ok", event="clean")
        message = await pubsub.get_message(timeout=1)
        assert message is not None
        assert message["channel"] == "t1051:room"
        await pubsub.aclose()
        await redis.aclose()


class TestHeaderMerge:
    async def _empty(self) -> AsyncIterator[bytes]:
        empty: tuple[bytes, ...] = ()
        for chunk in empty:
            yield chunk

    @pytest.mark.parametrize(
        "name", ["cache-control", "CACHE-CONTROL", "Cache-Control"]
    )
    def test_caller_cache_control_is_replaced_whatever_the_case(
        self, name: str
    ) -> None:
        response = sse_response(
            self._empty(), headers={name: "public, max-age=3600", "X-Trace": "1"}
        )
        values = [v for k, v in response.raw_headers if k == b"cache-control"]
        assert values == [b"no-cache"]
        assert response.headers["x-trace"] == "1"

    def test_each_sse_header_appears_once(self) -> None:
        response = sse_response(
            self._empty(),
            headers={"connection": "close", "x-accel-buffering": "yes"},
        )
        names = [k for k, _ in response.raw_headers]
        assert names.count(b"connection") == 1
        assert names.count(b"x-accel-buffering") == 1
        assert response.headers["connection"] == "keep-alive"
        assert response.headers["x-accel-buffering"] == "no"


class TestCloseUnderBackpressure:
    async def test_close_returns_with_full_block_queue_and_no_reader(self) -> None:
        stream = EventStream(heartbeat_seconds=None, max_queue=1, overflow="block")
        await stream.publish("fills the queue")
        await asyncio.wait_for(stream.close(), timeout=1)

    async def test_reader_after_close_still_gets_queued_events(self) -> None:
        stream = EventStream(heartbeat_seconds=None, max_queue=2, overflow="block")
        await stream.publish("a")
        await stream.publish("b")
        await asyncio.wait_for(stream.close(), timeout=1)
        frames = await asyncio.wait_for(
            _collect(stream.stream()),
            timeout=1,
        )
        assert frames == [b"data: a\n\n", b"data: b\n\n"]
        assert stream.dropped_events == 0

    async def test_close_ends_a_reader_waiting_on_an_empty_queue(self) -> None:
        stream = EventStream(heartbeat_seconds=None, max_queue=1, overflow="block")
        reader = asyncio.create_task(_collect(stream.stream()))
        await asyncio.sleep(0)
        await stream.close()
        assert await asyncio.wait_for(reader, timeout=1) == []

    async def test_close_ends_a_reader_with_heartbeats(self) -> None:
        stream = EventStream(heartbeat_seconds=0.01, max_queue=1, overflow="block")
        await stream.publish("a")
        await asyncio.wait_for(stream.close(), timeout=1)
        frames = await asyncio.wait_for(_collect(stream.stream()), timeout=1)
        assert frames == [b"data: a\n\n"]


async def _collect(stream: AsyncIterator[bytes]) -> list[bytes]:
    """Drain ``stream`` into a list.

    Args:
        stream (AsyncIterator[bytes]): The byte stream.

    Returns:
        list[bytes]: Every chunk, in order.
    """
    return [chunk async for chunk in stream]

"""Realtime suites: WebSocket fan-out, SSE fan-out, response-cache store.

``oha`` speaks neither WebSocket nor SSE, so these drive the apps from
:mod:`scripts.bench.scenarios.realtime` with Python clients. Each app is
served by uvicorn in its own process (one worker: the hub and the broker
are in-process registries), and the client lives in this process.

What each measures:

* **WebSocket** (``WebSocketHub`` behind ``make_websocket_router``) — open
  ``N`` sockets (handshake + the ``hello`` frame), broadcast ``M`` stamped
  envelopes one at a time and wait for every socket to receive each one,
  close everything and check the hub and the loop let go. The open/close
  cycle repeats so a per-connection leak shows as server RSS or tasks that
  keep climbing between cycles instead of settling.
* **SSE** (``SSEBroker.response``) — the same shape with ``K`` streaming
  clients and ``broker.publish``.
* **Cache store** — ``MemoryResponseCacheStore`` behind the middleware,
  called in-process with a different query string per request: every call
  is a miss plus a ``store.set``. It also reports how many entries are
  still held once their TTL has passed.

Latencies of a fan-out are "server stamp to client receive" with
``time.monotonic_ns`` (system-wide on Linux). One client process receives
every socket, so at large ``N`` part of the tail is the client's own loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from array import array
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx
import psutil
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from scripts.bench.http_runner import served, tree_rss_mb
from scripts.bench.scenario import OpResult, Probe, Scenario, Suite
from scripts.bench.scenarios import realtime as apps
from tempest_fastapi_sdk.api.middlewares import (
    MemoryResponseCacheStore,
    ResponseCacheMiddleware,
)

AREA: str = "realtime"
OPEN_CONCURRENCY: int = 64
"""Handshakes in flight at once while opening the sockets."""

DELIVERY_TIMEOUT_S: float = 10.0
"""How long one fan-out may take before its missing deliveries count."""

RELEASE_TIMEOUT_S: float = 10.0
"""How long the server may take to forget closed connections."""

BROADCAST_PAD_BYTES: int = 256
"""Padding in each WebSocket envelope, so frames are not trivially small."""


@dataclass(frozen=True)
class _Plan:
    """Sizes for one run.

    Attributes:
        sizes (tuple[int, ...]): Connection counts to test.
        messages (int): Fan-outs per size.
        cycles (int): Open/close cycles per size (leak check).
        cache_requests (int): Unique-key requests in the cache suite.
    """

    sizes: tuple[int, ...]
    messages: int
    cycles: int
    cache_requests: int


def _plan(quick: bool) -> _Plan:
    """Pick sizes for a quick smoke or a full run.

    Args:
        quick (bool): Smoke pass.

    Returns:
        _Plan: The sizes.
    """
    if quick:
        return _Plan(sizes=(100,), messages=50, cycles=2, cache_requests=20_000)
    return _Plan(sizes=(100, 1000), messages=500, cycles=4, cache_requests=200_000)


def _percentile_us(samples: Sequence[int], q: float) -> float:
    """Percentile of nanosecond samples, in microseconds.

    Args:
        samples (Sequence[int]): Nanoseconds.
        q (float): Between 0 and 1.

    Returns:
        float: Microseconds, ``nan`` when empty.
    """
    if not samples:
        return float("nan")
    ordered = sorted(samples)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))] / 1000


def _result(
    name: str,
    samples: Sequence[int],
    *,
    operations: int,
    concurrency: int,
    duration_s: float,
    rss: tuple[float, float],
    errors: int,
    note: str,
) -> OpResult:
    """Fold samples into an :class:`OpResult`.

    Args:
        name (str): What was measured.
        samples (Sequence[int]): Per-operation nanoseconds.
        operations (int): Operations counted for the rate.
        concurrency (int): How many ran at once.
        duration_s (float): Wall time.
        rss (tuple[float, float]): Server RSS (MiB) before and after.
        errors (int): Failed operations.
        note (str): Conditions that qualify the number.

    Returns:
        OpResult: The row.
    """
    return OpResult(
        area=AREA,
        name=name,
        operations=operations,
        concurrency=concurrency,
        duration_s=duration_s,
        ops_per_s=operations / duration_s if duration_s else 0.0,
        p50_us=_percentile_us(samples, 0.50),
        p95_us=_percentile_us(samples, 0.95),
        p99_us=_percentile_us(samples, 0.99),
        rss_start_mb=rss[0],
        rss_end_mb=rss[1],
        errors=errors,
        note=note,
    )


@dataclass
class _Fanout:
    """Collects deliveries of numbered messages across many clients.

    Attributes:
        latencies (array[int]): Stamp-to-receive nanoseconds, every delivery.
        received (int): Deliveries seen.
    """

    latencies: array[int] = field(default_factory=lambda: array("q"))
    received: int = 0
    _remaining: dict[int, int] = field(default_factory=dict)
    _done: dict[int, asyncio.Event] = field(default_factory=dict)

    def expect(self, seq: int, count: int) -> asyncio.Event:
        """Announce that ``count`` clients should receive message ``seq``.

        Args:
            seq (int): Message number.
            count (int): Expected deliveries.

        Returns:
            asyncio.Event: Set once all of them arrived.
        """
        self._remaining[seq] = count
        event = asyncio.Event()
        self._done[seq] = event
        return event

    def record(self, raw: str | bytes) -> None:
        """Account one frame if it is a stamped bench message.

        Args:
            raw (str | bytes): The frame or SSE ``data:`` payload.
        """
        now = time.monotonic_ns()
        message: Any = json.loads(raw)
        data: Any = message.get("data", message) if "type" in message else message
        if "type" in message and message["type"] != "bench":
            return
        seq = int(data["seq"])
        self.latencies.append(now - int(data["t"]))
        self.received += 1
        left = self._remaining.get(seq)
        if left is None:
            return
        left -= 1
        self._remaining[seq] = left
        if left <= 0:
            self._done[seq].set()


async def _stats(client: httpx.AsyncClient) -> dict[str, int]:
    """Read the server's ``/stats``.

    Args:
        client (httpx.AsyncClient): Client bound to the server.

    Returns:
        dict[str, int]: ``connections`` and ``tasks``.
    """
    response = await client.get("/stats")
    response.raise_for_status()
    payload: dict[str, int] = response.json()
    return payload


async def _wait_released(client: httpx.AsyncClient) -> tuple[dict[str, int], float]:
    """Poll ``/stats`` until the server holds no connection, or time out.

    Args:
        client (httpx.AsyncClient): Client bound to the server.

    Returns:
        tuple[dict[str, int], float]: Last stats and seconds waited.
    """
    started = time.perf_counter()
    stats = await _stats(client)
    while stats["connections"] and time.perf_counter() - started < RELEASE_TIMEOUT_S:
        await asyncio.sleep(0.05)
        stats = await _stats(client)
    return stats, time.perf_counter() - started


async def _run_fanout(
    client: httpx.AsyncClient,
    fanout: _Fanout,
    *,
    trigger: str,
    clients: int,
    messages: int,
) -> tuple[float, int, list[int]]:
    """Trigger ``messages`` fan-outs, each awaited until every client got it.

    Args:
        client (httpx.AsyncClient): Client bound to the server.
        fanout (_Fanout): Collector the readers feed.
        trigger (str): Path and query prefix; ``seq`` is appended.
        clients (int): Deliveries expected per message.
        messages (int): How many fan-outs.

    Returns:
        tuple[float, int, list[int]]: Wall time, missing deliveries, and
        the server-side microseconds each trigger reported.
    """
    missing = 0
    server_us: list[int] = []
    started = time.perf_counter()
    for seq in range(messages):
        before = fanout.received
        done = fanout.expect(seq, clients)
        response = await client.get(f"{trigger}{seq}")
        response.raise_for_status()
        server_us.extend(
            int(v) for k, v in response.json().items() if k.endswith("_us")
        )
        try:
            await asyncio.wait_for(done.wait(), timeout=DELIVERY_TIMEOUT_S)
        except TimeoutError:
            missing += clients - (fanout.received - before)
    return time.perf_counter() - started, missing, server_us


def _serve(factory: str) -> contextlib.AbstractContextManager[tuple[str, int]]:
    """Serve one realtime app with a single uvicorn worker.

    Args:
        factory (str): ``module:function`` of the app.

    Returns:
        contextlib.AbstractContextManager[tuple[str, int]]: Yields the base
        URL and the server pid.
    """
    scenario = Scenario(
        name=factory.rpartition(":")[2],
        area=AREA,
        description="served by the realtime suite",
        factory=factory,
        probe=Probe("/stats"),
    )
    return served(scenario, 1, {})


@contextlib.asynccontextmanager
async def _http(base: str) -> AsyncIterator[httpx.AsyncClient]:
    """Open an unbounded httpx client against ``base``.

    Args:
        base (str): Base URL.

    Yields:
        httpx.AsyncClient: The client.
    """
    limits = httpx.Limits(max_connections=None, max_keepalive_connections=None)
    timeout = httpx.Timeout(30.0, read=None)
    async with httpx.AsyncClient(base_url=base, limits=limits, timeout=timeout) as c:
        yield c


async def _ws_reader(ws: ClientConnection, fanout: _Fanout) -> None:
    """Feed every frame of one socket into the collector until it closes.

    Args:
        ws (ClientConnection): The socket.
        fanout (_Fanout): Collector.
    """
    with contextlib.suppress(ConnectionClosed):
        async for raw in ws:
            fanout.record(raw)


async def _ws_open(
    url: str, count: int, fanout: _Fanout
) -> tuple[list[ClientConnection], list[asyncio.Task[None]], array[int], int]:
    """Open ``count`` sockets, each timed until its ``hello`` frame arrives.

    Args:
        url (str): ``ws://`` URL without the token.
        count (int): Sockets.
        fanout (_Fanout): Collector the readers feed.

    Returns:
        tuple[list[ClientConnection], list[asyncio.Task[None]], array[int], int]:
        Open sockets, their reader tasks, handshake nanoseconds, failures.
    """
    gate = asyncio.Semaphore(OPEN_CONCURRENCY)
    sockets: list[ClientConnection] = []
    readers: list[asyncio.Task[None]] = []
    latencies: array[int] = array("q")
    failures = 0

    async def one() -> None:
        """Open one socket, wait for its hello and start its reader."""
        nonlocal failures
        async with gate:
            started = time.perf_counter_ns()
            try:
                ws = await connect(
                    f"{url}?token={uuid.uuid4()}",
                    ping_interval=None,
                    max_size=None,
                    open_timeout=30,
                )
                await asyncio.wait_for(ws.recv(), timeout=30)
            except (OSError, TimeoutError, ConnectionClosed):
                failures += 1
                return
            latencies.append(time.perf_counter_ns() - started)
            sockets.append(ws)
            readers.append(asyncio.create_task(_ws_reader(ws, fanout)))

    await asyncio.gather(*(one() for _ in range(count)))
    return sockets, readers, latencies, failures


async def _ws_close(
    sockets: list[ClientConnection], readers: list[asyncio.Task[None]]
) -> array[int]:
    """Close every socket and wait for its reader.

    Args:
        sockets (list[ClientConnection]): Open sockets.
        readers (list[asyncio.Task[None]]): Their readers.

    Returns:
        array[int]: Close-handshake nanoseconds per socket.
    """
    latencies: array[int] = array("q")
    gate = asyncio.Semaphore(OPEN_CONCURRENCY)

    async def one(ws: ClientConnection) -> None:
        """Close one socket, timing the close handshake.

        Args:
            ws (ClientConnection): The socket.
        """
        async with gate:
            started = time.perf_counter_ns()
            await ws.close()
            latencies.append(time.perf_counter_ns() - started)

    await asyncio.gather(*(one(ws) for ws in sockets))
    await asyncio.gather(*readers, return_exceptions=True)
    return latencies


async def _websocket_size(
    base: str, pid: int, count: int, plan: _Plan
) -> list[OpResult]:
    """Measure one connection count: open, broadcast, close, repeat.

    Args:
        base (str): Server base URL.
        pid (int): Server pid.
        count (int): Sockets.
        plan (_Plan): Sizes.

    Returns:
        list[OpResult]: Connect, broadcast and close/leak rows.
    """
    url = base.replace("http://", "ws://") + "/ws"
    rows: list[OpResult] = []
    async with _http(base) as client:
        idle = await _stats(client)
        rss_idle = tree_rss_mb(pid)
        cycle_rss: list[float] = []
        cycle_tasks: list[int] = []
        close_samples: array[int] = array("q")
        release_s: list[float] = []
        close_wall_s = 0.0
        leftover = 0
        for cycle in range(plan.cycles):
            fanout = _Fanout()
            rss_before = tree_rss_mb(pid)
            started = time.perf_counter()
            sockets, readers, opened, failed = await _ws_open(url, count, fanout)
            open_s = time.perf_counter() - started
            rss_open = tree_rss_mb(pid)
            held = await _stats(client)
            if cycle == 0:
                per_conn_kib = (rss_open - rss_before) * 1024 / max(len(sockets), 1)
                tasks_per = (held["tasks"] - idle["tasks"]) / max(count, 1)
                rows.append(
                    _result(
                        f"ws_connect_n{count}",
                        opened,
                        operations=count,
                        concurrency=OPEN_CONCURRENCY,
                        duration_s=open_s,
                        rss=(rss_before, rss_open),
                        errors=failed + count - held["connections"],
                        note=(
                            f"handshake + hello; server +{per_conn_kib:.1f} KiB RSS "
                            f"and +{tasks_per:.1f} tasks per open socket"
                        ),
                    )
                )
                wall, missing, server_us = await _run_fanout(
                    client,
                    fanout,
                    trigger=f"/broadcast?size={BROADCAST_PAD_BYTES}&seq=",
                    clients=len(sockets),
                    messages=plan.messages,
                )
                fan_p50 = _percentile_us([v * 1000 for v in server_us], 0.5)
                rows.append(
                    _result(
                        f"ws_broadcast_n{count}",
                        fanout.latencies,
                        operations=fanout.received,
                        concurrency=count,
                        duration_s=wall,
                        rss=(rss_open, tree_rss_mb(pid)),
                        errors=missing,
                        note=(
                            f"{plan.messages} broadcasts x {count} sockets, "
                            f"{BROADCAST_PAD_BYTES} B random pad, one at a time; ops = "
                            f"deliveries; server hub.broadcast p50 {fan_p50:.0f} us "
                            f"({fan_p50 / max(count, 1):.1f} us/socket)"
                        ),
                    )
                )
            closing = time.perf_counter()
            close_samples.extend(await _ws_close(sockets, readers))
            stats, waited = await _wait_released(client)
            close_wall_s += time.perf_counter() - closing
            release_s.append(waited)
            leftover = stats["connections"]
            cycle_rss.append(tree_rss_mb(pid))
            cycle_tasks.append(stats["tasks"])
        rows.append(
            _result(
                f"ws_close_n{count}",
                close_samples,
                operations=count * plan.cycles,
                concurrency=OPEN_CONCURRENCY,
                duration_s=close_wall_s,
                rss=(rss_idle, cycle_rss[-1]),
                errors=leftover,
                note=(
                    f"{plan.cycles} open/close cycles; server RSS after each close "
                    f"{', '.join(f'{v:.1f}' for v in cycle_rss)} MiB (idle "
                    f"{rss_idle:.1f}); tasks idle {idle['tasks']} -> "
                    f"{', '.join(str(t) for t in cycle_tasks)}; hub released in "
                    f"max {max(release_s) * 1000:.0f} ms; errors = sockets still "
                    "registered"
                ),
            )
        )
    return rows


async def run_websocket(env: Mapping[str, str], quick: bool) -> list[OpResult]:
    """Run the WebSocket suite.

    Args:
        env (Mapping[str, str]): Service env (unused).
        quick (bool): Smoke pass.

    Returns:
        list[OpResult]: Rows per connection count.
    """
    plan = _plan(quick)
    rows: list[OpResult] = []
    with _serve("scripts.bench.scenarios.realtime:websocket_app") as (base, pid):
        for count in plan.sizes:
            rows.extend(await _websocket_size(base, pid, count, plan))
    return rows


async def _sse_client(
    client: httpx.AsyncClient, fanout: _Fanout, opened: asyncio.Queue[int]
) -> None:
    """Hold one SSE stream, feeding ``data:`` lines into the collector.

    Args:
        client (httpx.AsyncClient): Client bound to the server.
        fanout (_Fanout): Collector.
        opened (asyncio.Queue[int]): Gets the time-to-headers (ns) once
            the stream is open.
    """
    started = time.perf_counter_ns()
    async with client.stream("GET", "/sse") as response:
        await opened.put(time.perf_counter_ns() - started)
        async for line in response.aiter_lines():
            if line.startswith("data: "):
                fanout.record(line[6:])


async def _sse_size(base: str, pid: int, count: int, plan: _Plan) -> list[OpResult]:
    """Measure one stream count: open, publish, disconnect, repeat.

    Args:
        base (str): Server base URL.
        pid (int): Server pid.
        count (int): Streams.
        plan (_Plan): Sizes.

    Returns:
        list[OpResult]: Connect, publish and disconnect/leak rows.
    """
    rows: list[OpResult] = []
    async with _http(base) as control, _http(base) as streams:
        idle = await _stats(control)
        rss_idle = tree_rss_mb(pid)
        cycle_rss: list[float] = []
        cycle_tasks: list[int] = []
        release_s: list[float] = []
        close_wall_s = 0.0
        leftover = 0
        for cycle in range(plan.cycles):
            fanout = _Fanout()
            opened: asyncio.Queue[int] = asyncio.Queue()
            rss_before = tree_rss_mb(pid)
            started = time.perf_counter()
            tasks = [
                asyncio.create_task(_sse_client(streams, fanout, opened))
                for _ in range(count)
            ]
            samples: array[int] = array("q")
            with contextlib.suppress(TimeoutError):
                for _ in range(count):
                    samples.append(await asyncio.wait_for(opened.get(), timeout=30))
            open_s = time.perf_counter() - started
            held = await _stats(control)
            rss_open = tree_rss_mb(pid)
            if cycle == 0:
                per_conn_kib = (rss_open - rss_before) * 1024 / max(count, 1)
                tasks_per = (held["tasks"] - idle["tasks"]) / max(count, 1)
                rows.append(
                    _result(
                        f"sse_connect_n{count}",
                        samples,
                        operations=count,
                        concurrency=count,
                        duration_s=open_s,
                        rss=(rss_before, rss_open),
                        errors=count - held["connections"],
                        note=(
                            f"time to response headers; server +{per_conn_kib:.1f} "
                            f"KiB RSS and +{tasks_per:.1f} tasks per open stream"
                        ),
                    )
                )
                wall, missing, server_us = await _run_fanout(
                    control,
                    fanout,
                    trigger="/publish?seq=",
                    clients=held["connections"],
                    messages=plan.messages,
                )
                pub_p50 = _percentile_us([v * 1000 for v in server_us], 0.5)
                rows.append(
                    _result(
                        f"sse_publish_n{count}",
                        fanout.latencies,
                        operations=fanout.received,
                        concurrency=count,
                        duration_s=wall,
                        rss=(rss_open, tree_rss_mb(pid)),
                        errors=missing,
                        note=(
                            f"{plan.messages} events x {count} streams, one at a time; "
                            f"ops = deliveries; server broker.publish p50 "
                            f"{pub_p50:.0f} us (enqueue only)"
                        ),
                    )
                )
            closing = time.perf_counter()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            stats, waited = await _wait_released(control)
            close_wall_s += time.perf_counter() - closing
            release_s.append(waited)
            leftover = stats["connections"]
            cycle_rss.append(tree_rss_mb(pid))
            cycle_tasks.append(stats["tasks"])
        rows.append(
            _result(
                f"sse_disconnect_n{count}",
                [int(s * 1e9) for s in release_s],
                operations=count * plan.cycles,
                concurrency=count,
                duration_s=close_wall_s,
                rss=(rss_idle, cycle_rss[-1]),
                errors=leftover,
                note=(
                    f"{plan.cycles} open/disconnect cycles while idle; latency = time "
                    f"until the broker forgot every stream; server RSS after each "
                    f"{', '.join(f'{v:.1f}' for v in cycle_rss)} MiB (idle "
                    f"{rss_idle:.1f}); tasks idle {idle['tasks']} -> "
                    f"{', '.join(str(t) for t in cycle_tasks)}; errors = streams "
                    "still registered"
                ),
            )
        )
    return rows


async def run_sse(env: Mapping[str, str], quick: bool) -> list[OpResult]:
    """Run the SSE suite.

    Args:
        env (Mapping[str, str]): Service env (unused).
        quick (bool): Smoke pass.

    Returns:
        list[OpResult]: Rows per stream count.
    """
    plan = _plan(quick)
    rows: list[OpResult] = []
    with _serve("scripts.bench.scenarios.realtime:sse_app") as (base, pid):
        for count in plan.sizes:
            rows.extend(await _sse_size(base, pid, count, plan))
    return rows


async def run_cache_store(env: Mapping[str, str], quick: bool) -> list[OpResult]:
    """Miss path of the memory response cache, and what it keeps after TTL.

    Every request carries a new ``?k=`` value, so each one runs the
    handler, drains and hashes the body and stores a new entry. The TTL is
    one second; after waiting past it, the row reports how many entries
    the store still holds (the store only drops an expired entry when that
    same key is read again).

    Args:
        env (Mapping[str, str]): Service env (unused).
        quick (bool): Smoke pass.

    Returns:
        list[OpResult]: One row.
    """
    plan = _plan(quick)
    store = MemoryResponseCacheStore()
    app = apps.cache_baseline()
    app.add_middleware(ResponseCacheMiddleware, store=store, ttl_seconds=1)
    proc = psutil.Process()
    samples: array[int] = array("q")
    errors = 0
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://bench") as c:
        for index in range(200):
            await c.get(f"/catalog?size=10&k=warm{index}")
        rss_start = proc.memory_info().rss / 1_048_576
        started = time.perf_counter()
        for index in range(plan.cache_requests):
            t0 = time.perf_counter_ns()
            response = await c.get(f"/catalog?size=10&k={index}")
            samples.append(time.perf_counter_ns() - t0)
            if response.status_code != 200 or response.headers.get("x-cache") != "MISS":
                errors += 1
        duration = time.perf_counter() - started
        rss_end = proc.memory_info().rss / 1_048_576
        await asyncio.sleep(1.5)
        await c.get("/catalog?size=10&k=after-ttl")
    retained = len(store._entries) - 1
    growth_kib = (rss_end - rss_start) * 1024 / max(plan.cache_requests, 1)
    return [
        _result(
            "cache_memory_miss_unique_keys",
            samples,
            operations=plan.cache_requests,
            concurrency=1,
            duration_s=duration,
            rss=(rss_start, rss_end),
            errors=errors,
            note=(
                "in-process via httpx.ASGITransport, /catalog?size=10 (~600 B), "
                f"ttl 1 s; +{growth_kib:.2f} KiB RSS per new key; "
                f"{retained} of {plan.cache_requests + 200} entries still held "
                "1.5 s after their TTL"
            ),
        )
    ]


SUITES: list[Suite] = [
    Suite(
        name="realtime_websocket",
        area=AREA,
        description="WebSocketHub: open N sockets, broadcast fan-out, close/leak",
        runner="scripts.bench.suites.realtime:run_websocket",
    ),
    Suite(
        name="realtime_sse",
        area=AREA,
        description="SSEBroker: K streams, publish fan-out, disconnect/leak",
        runner="scripts.bench.suites.realtime:run_sse",
    ),
    Suite(
        name="realtime_cache_store",
        area=AREA,
        description="MemoryResponseCacheStore: unique-key misses and TTL retention",
        runner="scripts.bench.suites.realtime:run_cache_store",
    ),
]

__all__: list[str] = [
    "SUITES",
    "run_cache_store",
    "run_sse",
    "run_websocket",
]

"""Call a scenario's app as a bare ASGI callable, millions of times.

No socket, no uvicorn, no load generator: what is left is the cost of the
stack itself — routing, middlewares, handlers, serialization — per request.
That number, in microseconds, bounds what one worker can ever serve
(``1e6 / us_per_request``), whatever the HTTP numbers say.

The run is split in chunks and RSS is read after each one, so a per-request
leak shows as a slope across the chunks instead of hiding in the total.
"""

from __future__ import annotations

import asyncio
import gc
import importlib
import os
import time
from array import array
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass, field
from typing import Any

import psutil

from scripts.bench.scenario import Scenario

ASGIApp = Callable[
    [
        MutableMapping[str, Any],
        Callable[[], Awaitable[MutableMapping[str, Any]]],
        Callable[[MutableMapping[str, Any]], Awaitable[None]],
    ],
    Awaitable[None],
]


@dataclass
class InprocResult:
    """One in-process run.

    Attributes:
        scenario (str): Scenario name.
        requests (int): Calls made.
        concurrency (int): Calls in flight at once.
        duration_s (float): Wall time.
        us_per_request (float): Wall time per call (throughput view).
        p50_us (float): Median single-call latency.
        p99_us (float): 99th percentile single-call latency.
        status_counts (dict[str, int]): Responses per status.
        rss_chunks_mb (list[float]): RSS after each chunk.
        rss_growth_kb_per_10k (float): Least-squares RSS slope per 10 000
            requests over the chunks after the first (warm-up) one.
    """

    scenario: str
    requests: int
    concurrency: int
    duration_s: float
    us_per_request: float
    p50_us: float
    p99_us: float
    status_counts: dict[str, int]
    rss_chunks_mb: list[float] = field(default_factory=list)
    rss_growth_kb_per_10k: float = 0.0


def load_app(scenario: Scenario) -> ASGIApp:
    """Import the scenario factory and build its app.

    Args:
        scenario (Scenario): Names the factory.

    Returns:
        ASGIApp: The app.
    """
    module_name, _, func_name = scenario.factory.partition(":")
    for key, value in scenario.env.items():
        os.environ.setdefault(key, value)
    factory = getattr(importlib.import_module(module_name), func_name)
    app: ASGIApp = factory()
    return app


def _scope(scenario: Scenario) -> dict[str, Any]:
    """Build the HTTP scope for the scenario's probe.

    Args:
        scenario (Scenario): Supplies method, path and headers.

    Returns:
        dict[str, Any]: An ASGI 3 HTTP scope.
    """
    probe = scenario.probe
    path, _, query = probe.path.partition("?")
    headers = [(b"host", b"bench.local")]
    headers += [(k.lower().encode(), v.encode()) for k, v in probe.headers.items()]
    if probe.body is not None:
        headers.append((b"content-length", str(len(probe.body.encode())).encode()))
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": probe.method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "root_path": "",
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 80),
        "state": {},
    }


class _Lifespan:
    """One ASGI lifespan session: startup now, shutdown later.

    Apps without lifespan support raise or return at once; both are treated
    as "nothing to do".
    """

    def __init__(self, app: ASGIApp) -> None:
        """Prepare the session.

        Args:
            app (ASGIApp): The app.
        """
        self._app: ASGIApp = app
        self._inbox: asyncio.Queue[MutableMapping[str, Any]] = asyncio.Queue()
        self._events: dict[str, asyncio.Event] = {
            "startup": asyncio.Event(),
            "shutdown": asyncio.Event(),
        }
        self._task: asyncio.Task[None] | None = None

    async def _receive(self) -> MutableMapping[str, Any]:
        """Hand the app the next lifespan message.

        Returns:
            MutableMapping[str, Any]: The message.
        """
        return await self._inbox.get()

    async def _send(self, message: MutableMapping[str, Any]) -> None:
        """Note completion (or failure) of a phase.

        Args:
            message (MutableMapping[str, Any]): What the app sent.
        """
        kind = str(message["type"])
        for phase, event in self._events.items():
            if kind.startswith(f"lifespan.{phase}."):
                event.set()

    async def _drive(self) -> None:
        """Run the app's lifespan until it returns."""
        try:
            await self._app(
                {"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}},
                self._receive,
                self._send,
            )
        finally:
            for event in self._events.values():
                event.set()

    async def phase(self, phase: str) -> None:
        """Trigger ``startup`` or ``shutdown`` and wait for it.

        Args:
            phase (str): Which phase.
        """
        if self._task is None:
            self._task = asyncio.create_task(self._drive())
        await self._inbox.put({"type": f"lifespan.{phase}"})
        await asyncio.wait_for(self._events[phase].wait(), timeout=60)
        if phase == "shutdown" and self._task is not None:
            await asyncio.wait({self._task}, timeout=10)


async def _call(app: ASGIApp, scope: dict[str, Any], body: bytes) -> int:
    """Make one request and return its status.

    Starlette re-raises an unhandled exception after the 500 response went
    out, so the server can log it; that is counted as the status sent, not
    as a harness failure.

    Args:
        app (ASGIApp): The app.
        scope (dict[str, Any]): Template scope (copied per call).
        body (bytes): Request body.

    Returns:
        int: Response status.
    """
    status = 0
    delivered = False

    async def receive() -> MutableMapping[str, Any]:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        await asyncio.sleep(3600)
        return {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = int(message["status"])

    try:
        await app({**scope, "state": {}}, receive, send)
    except Exception:
        if not status:
            raise
    return status


def _percentile(values: array[int], q: float) -> float:
    """Return a percentile of nanosecond samples, in microseconds.

    Args:
        values (array[int]): Samples (sorted in place).
        q (float): Between 0 and 1.

    Returns:
        float: Microseconds.
    """
    if not values:
        return float("nan")
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))] / 1000


MIN_BUDGETED_REQUESTS: int = 20_000
"""Floor for a budget-shrunk in-process run: under it the RSS slope is noise."""


async def run_inproc(
    scenario: Scenario,
    *,
    requests: int,
    concurrency: int = 1,
    chunks: int = 10,
    budget_s: float | None = None,
) -> InprocResult:
    """Call the app ``requests`` times and measure.

    With ``budget_s``, the warm-up calls estimate the cost of one call and
    ``requests`` shrinks to what fits the budget, never under
    :data:`MIN_BUDGETED_REQUESTS`: a database scenario at milliseconds per
    call would otherwise take most of an hour for a million requests. The
    result reports the count actually made.

    Args:
        scenario (Scenario): What to call.
        requests (int): Total calls (split across ``chunks``).
        concurrency (int): Calls in flight at once within a chunk.
        chunks (int): RSS is sampled after each one.
        budget_s (float | None): Wall-clock budget for the measured calls.

    Returns:
        InprocResult: The run.
    """
    app = load_app(scenario)
    lifespan = _Lifespan(app)
    await lifespan.phase("startup")
    scope = _scope(scenario)
    body = (scenario.probe.body or "").encode()
    proc = psutil.Process()
    latencies: array[int] = array("q")
    statuses: dict[str, int] = {}
    rss_chunks: list[float] = []
    warmup = min(2000, requests)
    warm_start = time.perf_counter()
    for _ in range(warmup):
        await _call(app, scope, body)
    per_call = (time.perf_counter() - warm_start) / warmup
    if budget_s is not None and per_call * requests > budget_s:
        requests = max(MIN_BUDGETED_REQUESTS, int(budget_s / per_call))
    gc.collect()
    per_chunk = max(1, requests // chunks)
    start = time.perf_counter()
    for _ in range(chunks):
        if concurrency == 1:
            for _ in range(per_chunk):
                t0 = time.perf_counter_ns()
                code = await _call(app, scope, body)
                latencies.append(time.perf_counter_ns() - t0)
                statuses[str(code)] = statuses.get(str(code), 0) + 1
        else:
            remaining = per_chunk
            while remaining:
                batch = min(concurrency, remaining)
                remaining -= batch
                t0 = time.perf_counter_ns()
                codes = await asyncio.gather(
                    *(_call(app, scope, body) for _ in range(batch))
                )
                elapsed = (time.perf_counter_ns() - t0) // batch
                for code in codes:
                    latencies.append(elapsed)
                    statuses[str(code)] = statuses.get(str(code), 0) + 1
        rss_chunks.append(proc.memory_info().rss / 1_048_576)
    duration = time.perf_counter() - start
    await lifespan.phase("shutdown")
    done = per_chunk * chunks
    return InprocResult(
        scenario=scenario.name,
        requests=done,
        concurrency=concurrency,
        duration_s=duration,
        us_per_request=duration / done * 1e6,
        p50_us=_percentile(latencies, 0.50),
        p99_us=_percentile(latencies, 0.99),
        status_counts=statuses,
        rss_chunks_mb=rss_chunks,
        rss_growth_kb_per_10k=_slope_kb_per_10k(rss_chunks, per_chunk),
    )


def _slope_kb_per_10k(rss_mb: list[float], per_chunk: int) -> float:
    """Fit RSS against requests served, skipping the first chunk.

    Args:
        rss_mb (list[float]): RSS after each chunk.
        per_chunk (int): Requests per chunk.

    Returns:
        float: KiB of RSS growth per 10 000 requests (least squares).
    """
    points = rss_mb[1:]
    if len(points) < 3:
        return 0.0
    xs = [i * per_chunk for i in range(len(points))]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(points) / len(points)
    var = sum((x - mean_x) ** 2 for x in xs)
    if not var:
        return 0.0
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, points, strict=True))
    return cov / var * 1024 * 10_000


__all__: list[str] = ["InprocResult", "load_app", "run_inproc"]

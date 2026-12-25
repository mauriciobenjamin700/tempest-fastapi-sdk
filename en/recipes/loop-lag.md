# Event loop lag (`LoopLagMonitor`)

A synchronous call inside `async` code (such as a heavy parse or `bcrypt`
without `to_thread`) stalls every coroutine in the worker at once. Per-route
latency histograms cannot point to the culprit because unrelated routes slow
down together.

`LoopLagMonitor` measures continuous event loop lag per process and, when a
stall exceeds your threshold, logs the loop thread's live stack trace
captured **while** it is still blocked.

!!! info "Installation"
    `LoopLagMonitor` and `DEFAULT_LOOP_LAG_LOGGER` ship in the base package
    with no extra required. To export measurements to `/metrics`, install the
    `[prometheus]` extra and pass a `PrometheusSink`.

## How it works

The monitor combines two lightweight pieces:

* A single periodic probe task that awaits `asyncio.sleep(interval_s)` (no
  busy-waiting) and reports `max(0.0, loop.time() - expected) * 1000` to
  `sink.record(key, lag_ms, ...)` on the event loop thread.
* A daemon watchdog thread (started when `block_threshold_ms` is not `None`)
  that sleeps on a `threading.Event` until the probe deadline plus
  `block_threshold_ms`. If the probe has not advanced in time, the watchdog
  captures `sys._current_frames()[loop_thread_id]`, formats and truncates the
  stack trace, logs one `WARNING` per blocked cycle, and stores the top frame
  for the next measurement's `exemplar`.

This avoids `loop.set_debug(True)` and `slow_callback_duration`, which
instrument every handle on the event loop continuously even when the loop is
healthy.

## Using it in a FastAPI lifespan

Use `async with` inside your application `lifespan` to start the probe on
startup and stop both the task and the watchdog thread cleanly on shutdown.
Pass low-cardinality `labels` such as `component` and `pid` when you want to
separate processes in the same sink.

```python
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.core import LoopLagMonitor
from tempest_fastapi_sdk.metrics import RecordingSink

sink: RecordingSink = RecordingSink()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Start and stop the event loop lag monitor with the API."""
    monitor: LoopLagMonitor = LoopLagMonitor(
        interval_s=0.5,
        sink=sink,
        block_threshold_ms=100,
        labels={"component": "api", "pid": str(os.getpid())},
    )
    async with monitor:
        yield


app: FastAPI = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, str]:
    """Simple health check endpoint."""
    return {"status": "ok"}
```

## Using it at worker startup

When a worker exposes separate startup and shutdown hooks, call `start()` and
`await stop()`. Both methods are idempotent: calling `start()` while running
does not spawn another task or thread, and calling `stop()` multiple times (or
before `start()`) is safe.

```python
import asyncio
import logging
import os

from tempest_fastapi_sdk.core import LoopLagMonitor
from tempest_fastapi_sdk.metrics import RecordingSink


async def run_worker() -> None:
    """Run a worker with event loop lag monitoring."""
    sink: RecordingSink = RecordingSink()
    logger: logging.Logger = logging.getLogger("app.worker.loop_lag")
    monitor: LoopLagMonitor = LoopLagMonitor(
        interval_s=0.5,
        sink=sink,
        block_threshold_ms=150,
        key="worker.loop_lag",
        labels={"component": "worker", "pid": str(os.getpid())},
        logger=logger,
    )
    monitor.start()
    try:
        await asyncio.sleep(1.2)
    finally:
        await monitor.stop()
    print(len(sink.records))


asyncio.run(run_worker())
```

## Measure only, without a watchdog thread

Pass `block_threshold_ms=None` when you only want to record the lag series to
your `sink` without starting a watchdog thread or capturing stack traces.

```python
import asyncio

from tempest_fastapi_sdk.core import LoopLagMonitor
from tempest_fastapi_sdk.metrics import RecordingSink


async def main() -> None:
    """Record event loop lag without starting the watchdog."""
    sink: RecordingSink = RecordingSink()
    async with LoopLagMonitor(
        interval_s=0.1,
        sink=sink,
        block_threshold_ms=None,
    ):
        await asyncio.sleep(0.35)
    print([(item.key, item.outcome) for item in sink.records])


asyncio.run(main())
```

## Parameters and defaults

| Parameter | Default | Purpose |
| --- | --- | --- |
| `interval_s` | `0.5` | `asyncio.sleep` interval between probes in seconds (`> 0`). |
| `sink` | `None` | Destination matching `MetricSink`; receives `lag_ms` in milliseconds on the loop thread. |
| `block_threshold_ms` | `100` | Threshold in ms past the probe deadline before capturing a stack. `None` disables the watchdog. |
| `key` | `"loop.lag"` | Metric key passed to `sink.record(...)`. |
| `labels` | `None` | Extra low-cardinality labels (for example, `component` and `pid`). |
| `logger` | `logging.getLogger("tempest.loop_lag")` | Logger receiving the `WARNING` message with the formatted, truncated stack. |

!!! warning "Sink failures do not stop the probe"
    If `sink.record(...)` raises, the monitor logs the failure through
    `report_sink_failure` on the `tempest.metrics` logger and keeps probing.

## Recap

* `LoopLagMonitor` measures event loop lag with a single `asyncio.sleep` probe
  task and sends millisecond values to a `MetricSink`.
* When `block_threshold_ms` is set, a daemon watchdog thread captures the
  loop thread's stack while it is blocked, logs one `WARNING` per stalled
  cycle, and attaches the top frame as `exemplar={"frame": ...}`.
* `start()` and `await stop()` are idempotent, and `async with` fits both
  FastAPI `lifespan` functions and worker loops.

See also: [Metric sinks](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metric-sinks.md),
[Layer observability](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/layer-observability.md) and
[Dependency monitor](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/dependency-monitor.md).

# Metric sinks

You want one dashboard showing a route's latency, a task's duration, and
the time a call to an external LLM provider took. Without a shared
destination each measurer talks to its own: `@timed` only logs,
`TaskMetrics` only speaks Prometheus, and a block in the middle of a
function becomes a hand-written `time.perf_counter()`.

This recipe shows `MetricSink`, the destination every SDK measurer accepts,
and how to point `timed` (now also a context manager) and `TaskMetrics` at
it.

!!! info "Installation"
    `timed`, `MetricSink`, `FanOutSink` and `RecordingSink` work with the
    base package. `PrometheusSink` needs the `[prometheus]` extra
    (`uv add "tempest-fastapi-sdk[prometheus]"`), imported only when you
    build one.

## Measure a block with `timed`

Use `with timed(...)` or `async with timed(...)` when what you want to
measure is a block, not a whole function. The block gets the same treatment
as the decorator: an OpenTelemetry span (with `[otel]`), accumulation into
`layer_timings_ctx`, and a structured log line. With `sink=`, every
measurement also goes to the destination.

```python
import asyncio

from tempest_fastapi_sdk.core import timed
from tempest_fastapi_sdk.metrics import RecordingSink

sink: RecordingSink = RecordingSink()


async def ask_llm(model: str, prompt: str) -> str:
    """Simulate a call to an external LLM provider."""
    async with timed("llm", op="chat", sink=sink, labels={"model": model}):
        await asyncio.sleep(0.05)
        return f"answer to {prompt!r}"


def render_report(rows: int) -> str:
    """A sync block measured in the middle of a larger function."""
    with timed("report", op="render", sink=sink):
        body: str = "\n".join(f"line {i}" for i in range(rows))
    return body


async def main() -> None:
    """Measure an async and a sync block and show what the sink got."""
    await ask_llm("gpt-x", "hi")
    render_report(3)
    for record in sink.records:
        print(record.key, record.outcome, record.labels)


asyncio.run(main())
```

Output:

```text
llm.chat ok {'model': 'gpt-x'}
report.render ok {}
```

What happens here:

* The sink key is `"<layer>.<op>"`, the same name as the span. In the block
  form `op` is required: without it, entering the block raises `ValueError`.
* `labels` reaches the sink as given. Use low-cardinality values only
  (model, provider), never a per-request id.
* The sink gets **every** measurement. `threshold_ms` still filters only
  the log.
* `RecordingSink` keeps everything in memory. It exists for tests; in
  production you use a real sink, like `PrometheusSink` below.

The decorator is unchanged and accepts the same `sink=` and `labels=`:
`@timed("service", sink=sink)`. `@instrument_layer` accepts both too and
passes them to every method.

!!! tip "The exemplar"
    `exemplar=` carries free attributes of this measurement (request id,
    principal id) to a sink that keeps a sample of the slowest call. A value
    that only exists inside the block goes in through `as`:
    `timer.exemplar["response_id"] = resp.id`.

!!! warning "One instance per block"
    Entering an instance that is still measuring raises `RuntimeError`.
    `with timed(...):` already builds one per block; the problem only shows
    if you keep the instance and reuse it concurrently.

## How the block ended: `outcome`

Use `outcome` to tell errors from timeouts on the dashboard. The sink gets
one of the four `MetricOutcomeEnum` values:

| `outcome` | When |
| --- | --- |
| `ok` | The block finished without an exception. |
| `error` | Any other exception. |
| `timeout` | An exception whose class, or one of its bases, has `Timeout` in its name: `TimeoutError`, `httpx.ReadTimeout`, the `APITimeoutError` of OpenAI-style clients. |
| `cancelled` | `asyncio.CancelledError`. |

```python
import asyncio

from tempest_fastapi_sdk.core import timed
from tempest_fastapi_sdk.metrics import RecordingSink

sink: RecordingSink = RecordingSink()


async def slow_call() -> None:
    """A call that blows its own deadline."""
    async with asyncio.timeout(0.01):
        await asyncio.sleep(1)


async def main() -> None:
    """Show the outcome of each way to finish."""
    async with timed("ext", op="ok", sink=sink):
        pass
    try:
        async with timed("ext", op="error", sink=sink):
            raise ValueError("invalid payload")
    except ValueError:
        pass
    try:
        async with timed("ext", op="timeout", sink=sink):
            await slow_call()
    except TimeoutError:
        pass
    try:
        async with asyncio.timeout(0.01):
            async with timed("ext", op="cancelled", sink=sink):
                await asyncio.sleep(1)
    except TimeoutError:
        pass
    print([(record.key, record.outcome) for record in sink.records])


asyncio.run(main())
```

Output:

```text
[('ext.ok', 'ok'), ('ext.error', 'error'), ('ext.timeout', 'timeout'), ('ext.cancelled', 'cancelled')]
```

Note the last case: the deadline is **outside** the `timed` block, so what
reaches the block is the cancellation, and the `TimeoutError` only appears
outside. For a timeout to count as `timeout`, put `timed` outside the
deadline.

The `timed` log line is unchanged: its `outcome` is still `"ok"` or
`"error"`, with the exception name in `error`. The four values are the
sink's.

## Send to Prometheus with `PrometheusSink`

Use `PrometheusSink` when the destination is the `/metrics` the SDK already
serves. Each key becomes a histogram in seconds,
`<namespace>_<key>_duration_seconds`, labelled `outcome` plus the call's
`labels`.

```python
import asyncio

from fastapi import FastAPI
from prometheus_client import CollectorRegistry

from tempest_fastapi_sdk.api import make_prometheus_registry, make_prometheus_router
from tempest_fastapi_sdk.core import timed
from tempest_fastapi_sdk.metrics import PrometheusSink

registry: CollectorRegistry = make_prometheus_registry()
sink: PrometheusSink = PrometheusSink(
    registry,
    namespace="app",
    key_buckets={"llm.chat": (1.0, 5.0, 15.0, 30.0, 60.0, 120.0)},
)

app: FastAPI = FastAPI()
app.include_router(make_prometheus_router(registry=registry))


async def ask_llm(model: str) -> str:
    """Simulate a call to an external LLM provider."""
    async with timed("llm", op="chat", sink=sink, labels={"model": model}):
        await asyncio.sleep(0.05)
        return "ok"
```

After one `ask_llm("gpt-x")` call, `GET /metrics` returns:

```text
# TYPE app_llm_chat_duration_seconds histogram
app_llm_chat_duration_seconds_count{model="gpt-x",outcome="ok"} 1.0
```

The details:

* **`registry` is required.** Pass the one `make_prometheus_router` reads,
  so the series never lands on a registry nobody scrapes.
* **The key becomes the name.** Every run outside `[a-zA-Z0-9_]` becomes
  one `_` (`metric_name_for`). Two keys that produce the same name
  (`llm.chat` and `llm-chat`) raise `ValueError` on the second.
* **Buckets per key.** `buckets=` applies to every key, and the default is
  `prometheus-client`'s (5 ms to 10 s). An LLM call goes past that: use
  `key_buckets` to give it buckets above its timeout.
* **Labels fixed per key.** Prometheus requires the same label set on every
  series of a histogram. A call with other label names raises `ValueError`;
  `timed` and `TaskMetrics` catch it, log it on the `tempest.metrics`
  logger, and carry on, and your code sees nothing.
* **`outcome` is reserved** as a label name.
* **The exemplar** becomes a Prometheus exemplar (values via `str`),
  visible only in the OpenMetrics format. A key that is not a valid label
  name is left out, and an exemplar above 128 characters is dropped whole.

`set_gauge("pool.in_use", 3.0)` sets the gauge `app_pool_in_use`.

## Tasks to the same destination: `TaskMetrics(sink=)`

Use `sink=` on `TaskMetrics` so each task's duration reaches the same
destination as your blocks. The key is `"<namespace>.<task>"`
(`tasks.send_email` by default), the duration is in milliseconds, and the
`outcome` follows the table above.

```python
import asyncio

from prometheus_client import CollectorRegistry
from taskiq import InMemoryBroker

from tempest_fastapi_sdk.api import make_prometheus_registry
from tempest_fastapi_sdk.metrics import FanOutSink, PrometheusSink, RecordingSink
from tempest_fastapi_sdk.tasks import TaskMetrics, TaskQueue

registry: CollectorRegistry = make_prometheus_registry()
store: RecordingSink = RecordingSink()
sink: FanOutSink = FanOutSink(PrometheusSink(registry, namespace="app"), store)

tq: TaskQueue = TaskQueue(InMemoryBroker())
tq.enable_metrics(TaskMetrics(registry=registry, sink=sink))


@tq.task(name="send_email")
async def send_email(to: str) -> None:
    """Simulate sending an email."""
    await asyncio.sleep(0.01)


async def main() -> None:
    """Run one task and show what each destination got."""
    await tq.connect()
    await (await send_email.enqueue("ana@example.com")).wait_result()
    await tq.disconnect()
    print([(record.key, record.outcome) for record in store.records])


asyncio.run(main())
```

The output is `[('tasks.send_email', 'ok')]`, and the same registry now
holds both shapes: `tasks_runs_total{task="send_email",status="success"}`
(`TaskMetrics`' usual series) and
`app_tasks_send_email_duration_seconds{outcome="ok"}` (from
`PrometheusSink`).

* **In addition or instead.** With `sink=`, `TaskMetrics` still registers
  its Prometheus series. `TaskMetrics(sink=store, prometheus=False)` writes
  to the sink only and does not need the `[prometheus]` extra;
  `prometheus=False` without a `sink` raises `ValueError`.
* `FanOutSink` forwards every call to several sinks, in order. A sink that
  raises is logged, and the following ones still get the call.

!!! warning "Pass the `registry`"
    `TaskMetrics()` without `registry` registers on `prometheus-client`'s
    **global** registry, and `make_prometheus_router(registry=...)` scrapes
    only the registry it was given. Built that way, `tasks_runs_total` does
    not show on a `/metrics` mounted with `make_prometheus_registry()`. Pass
    the same registry to both. The default stays global so the series does
    not vanish for whoever scrapes that registry today.

## External dependencies: `DependencyMetrics`

When the payment gateway degrades, the route that calls it slows down, and
the dashboard only shows the route. Use `DependencyMetrics` to get latency,
status and timeouts **per dependency**, on the same sink as the other
measurements.

* `deps.transport("payments")` is an `httpx` transport. Pass it to
  `httpx.AsyncClient` or to the SDK's `HTTPClient`. Being a transport, not
  an event hook, it also counts a timeout and a refused connection, which
  have no response.
* `deps.track("smtp", op="send")` measures a block (`with` or `async with`)
  for what is not `httpx`: a sync client run with `asyncio.to_thread`,
  `smtplib`, `boto3`.

```python
import asyncio
import time

import httpx

from tempest_fastapi_sdk.metrics import DependencyMetrics, RecordingSink

sink: RecordingSink = RecordingSink()
deps: DependencyMetrics = DependencyMetrics(sink)


def fake_gateway(request: httpx.Request) -> httpx.Response:
    """Fake gateway: 200 for a charge, a timeout for a refund."""
    if request.url.path.startswith("/refunds"):
        raise httpx.ReadTimeout("no answer", request=request)
    return httpx.Response(200, json={"id": "ch_1"}, request=request)


def send_email_blocking(to: str) -> None:
    """Fake sync SMTP client."""
    time.sleep(0.01)


async def main() -> None:
    """Call the gateway twice and send an email, all measured."""
    transport: httpx.AsyncBaseTransport = deps.transport(
        "payments",
        inner=httpx.MockTransport(fake_gateway),
    )
    async with httpx.AsyncClient(
        base_url="https://api.gateway.test",
        transport=transport,
    ) as client:
        await client.post("/charges/123?token=secret")
        try:
            await client.post("/refunds/123")
        except httpx.ReadTimeout:
            pass
    async with deps.track("smtp", op="send"):
        await asyncio.to_thread(send_email_blocking, "ana@example.com")
    for record in sink.records:
        print(record.key, record.outcome, record.labels)


asyncio.run(main())
```

The output:

```text
dep.payments ok {'host': 'api.gateway.test', 'method': 'POST', 'status_class': '2xx'}
dep.payments timeout {'host': 'api.gateway.test', 'method': 'POST', 'status_class': 'none'}
dep.smtp ok {'op': 'send'}
```

What happens here:

* **The key is `"dep.<name>"`**, with the logical name you gave. Path and
  query (`/charges/123?token=secret`) go nowhere: the host is only a label.
  The name takes letters, digits, `_` and `-`; a URL raises `ValueError` at
  construction.
* **The transport's labels** are `host`, `method` and `status_class`
  (`2xx`, `4xx`, `5xx`, or `none` when there was no response). `track`'s
  only label is `op`, so keep it to a fixed set of values.
* **The `outcome`** is `timeout` for a timeout (`httpx.TimeoutException`
  included), `error` for any other exception (a refused connection, say)
  and for a `5xx` response, and `ok` otherwise. A `4xx` is the dependency
  answering, so it is `ok` with `status_class="4xx"`.
* **One name, one kind.** The same name in `transport` and in `track`
  raises `ValueError`, because the labels differ and Prometheus fixes a
  key's labels on its first call.
* **The duration runs until the response headers** (or the exception).
  Reading a streamed body afterwards is not included.
* **The time goes into the per-layer breakdown** of the current request,
  in the `"dep"` layer of `layer_timings_ctx`, so a slow request sample
  shows how much was spent outside.
* `track` is `timed` with `layer="dep"` and `op=<name>`: it gets the same
  span (with `[otel]`) and logs at `DEBUG` (`WARNING` when the block
  raises).

With the SDK's `HTTPClient`, the transport goes in through the
`transport=` it already has. Every retry attempt goes through the
transport, so each one is a measurement. And with a custom transport
`httpx` does not apply `verify_tls` (nor `limits`, nor `http2`): those
options go on `inner` (`inner=httpx.AsyncHTTPTransport(verify=False)`).

```python
import asyncio

import httpx
from prometheus_client import CollectorRegistry, generate_latest

from tempest_fastapi_sdk.api import make_prometheus_registry
from tempest_fastapi_sdk.metrics import DependencyMetrics, PrometheusSink
from tempest_fastapi_sdk.utils import HTTPClient

registry: CollectorRegistry = make_prometheus_registry()
deps: DependencyMetrics = DependencyMetrics(PrometheusSink(registry, namespace="app"))


def fake_gateway(request: httpx.Request) -> httpx.Response:
    """Fake gateway answering 200."""
    return httpx.Response(200, json={"id": "ch_1"}, request=request)


async def main() -> None:
    """Make a charge through the SDK's HTTPClient and print the series."""
    payments: HTTPClient = HTTPClient(
        base_url="https://api.gateway.test",
        transport=deps.transport("payments", inner=httpx.MockTransport(fake_gateway)),
    )
    async with payments:
        await payments.post("/charges", json={"amount": 1000})
    for line in generate_latest(registry).decode().splitlines():
        if line.startswith("app_dep_payments_duration_seconds_count"):
            print(line)


asyncio.run(main())
```

It prints:

```text
app_dep_payments_duration_seconds_count{host="api.gateway.test",method="POST",outcome="ok",status_class="2xx"} 1.0
```

In production, without `inner`, the transport builds an
`httpx.AsyncHTTPTransport()`. For a sync `httpx.Client`, use
`deps.sync_transport("geocoder")`, with the same key, labels and outcomes.
The tests are in `tests/metrics/test_dependency.py`.

### Which dependency held the request: `per_name_layer`

Use `per_name_layer=True` when the slow sample has to say **which**
dependency spent the time, not only the sum. Without it, every dependency
adds up into one layer, and a route that calls a gateway and an LLM shows a
`dep_ms` that does not tell them apart. With it, each duration also lands in
`dep.<name>`.

```python
import asyncio

import httpx
from fastapi import FastAPI

from tempest_fastapi_sdk.api import SlowRequestMiddleware, SlowRequestSample
from tempest_fastapi_sdk.metrics import DependencyMetrics, RecordingSink

deps: DependencyMetrics = DependencyMetrics(RecordingSink(), per_name_layer=True)


def fake_gateway(request: httpx.Request) -> httpx.Response:
    """Simulate the gateway answering 200."""
    return httpx.Response(200, json={"id": "ch_1"}, request=request)


app: FastAPI = FastAPI()


@app.post("/checkout")
async def checkout() -> dict[str, str]:
    """Call the gateway and the LLM, both measured."""
    transport: httpx.AsyncBaseTransport = deps.transport(
        "payments", inner=httpx.MockTransport(fake_gateway)
    )
    async with httpx.AsyncClient(transport=transport) as client:
        await client.post("https://api.gateway.test/charges")
    async with deps.track("llm", op="chat"):
        await asyncio.sleep(0.2)
    return {"status": "ok"}


def report(sample: SlowRequestSample) -> None:
    """Print the slow sample's layers."""
    print(sorted(sample.layers))


app.add_middleware(SlowRequestMiddleware, threshold_ms=100, on_slow=report)


async def main() -> None:
    """Run one slow checkout."""
    transport: httpx.ASGITransport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        await client.post("/checkout")


asyncio.run(main())
```

Prints:

```text
['dep.llm_ms', 'dep.payments_ms', 'dep_ms']
```

`dep_ms` is still the total, and each `dep.<name>_ms` is that dependency's
share — in the `SlowRequestSample`'s `layers` and in the access log's. The
sink series do not change (`dep.payments`, `dep.llm`). It is off by default
because it adds one key per dependency to every sample and log line; the
cardinality stays bounded by the number of names, which are already logical
identifiers. The tests are in `tests/metrics/test_dependency_per_name_layer.py`.

## Write your own sink

Use your own sink when the destination is not Prometheus: a Redis
aggregator, a time-series database. The contract is `MetricSink`, a
`Protocol` with two **synchronous** methods that **do no I/O**: they run
inside the block you are timing, and a network round trip there would add its
own latency to the number. Buffer in memory and flush from your own loop.

```python
import asyncio
from collections.abc import Mapping

from pydantic import JsonValue

from tempest_fastapi_sdk.core import timed
from tempest_fastapi_sdk.metrics import MetricSink


class BufferedSink:
    """Buffer in memory; a loop of your own drains the buffer."""

    def __init__(self) -> None:
        """Start with an empty buffer."""
        self.buffer: list[tuple[str, float, str]] = []

    def record(
        self,
        key: str,
        duration_ms: float,
        /,
        *,
        outcome: str = "ok",
        labels: Mapping[str, str] | None = None,
        exemplar: Mapping[str, JsonValue] | None = None,
    ) -> None:
        """Only store: no I/O on the measured path."""
        self.buffer.append((key, duration_ms, outcome))

    def set_gauge(
        self,
        key: str,
        value: float,
        /,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        """This sink ignores gauges."""

    async def flush(self) -> int:
        """Drain the buffer (here, just count it) and empty it."""
        drained: int = len(self.buffer)
        self.buffer.clear()
        return drained


async def main() -> None:
    """Measure two blocks and drain the buffer once."""
    sink: BufferedSink = BufferedSink()
    assert isinstance(sink, MetricSink)
    for _ in range(2):
        async with timed("llm", op="chat", sink=sink):
            await asyncio.sleep(0)
    print(await sink.flush())


asyncio.run(main())
```

It prints `2`. The required parameters (`key`, `duration_ms`, `value`) are
positional-only (`/`), so you may name them as you like; the optional ones
are keyword-only and part of the contract by name.

## Recap

* `with timed(...)` and `async with timed(...)` measure a block; the
  decorator is unchanged.
* `sink=` sends each measurement to a `MetricSink`, with key
  `"<layer>.<op>"`, `labels`, `exemplar`, and an `outcome` that separates
  `error`, `timeout` and `cancelled`.
* `PrometheusSink(registry)` writes to the SDK's `/metrics`; `FanOutSink`
  sends to several destinations; `RecordingSink` is for tests.
* `TaskMetrics(sink=...)` puts tasks on the same destination, with or
  without its own Prometheus series.
* `DependencyMetrics(sink)` measures external dependencies: `transport(...)`
  for `httpx` (timeouts included) and `track(...)` for the rest, keyed
  `"dep.<name>"`.
* The SDK's other measurers speak the same protocol:
  [`PoolMetrics`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/pool-metrics.md),
  [`LoopLagMonitor`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/loop-lag.md),
  [`LatencyMiddleware` and `RedisLatencyStore`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-store.md) (with the
  [history in the database](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-rollup.md)) and the
  `QueueMetrics(sink=...)` from [event reliability](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/queue-tasks/events-reliability.md).

See also: [Layer observability](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/layer-observability.md),
[Metrics](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metrics.md) and
[Task reliability](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/queue-tasks/tasks-reliability.md).

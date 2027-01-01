# Slow requests (per-request callback)

Use to keep every request that crossed a duration limit, with route, status, per-layer time, queries and application attributes, through `SlowRequestMiddleware`.

Part of the [HTTP layer](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/http.md) recipe.

## The problem

`PrometheusMiddleware` aggregates latency into histograms and `AccessLogMiddleware` writes one line per request. Neither keeps **the individual request** that crossed a limit, in a shape you store and investigate later. And `@timed(threshold_ms=...)` only logs, and per function.

The usual answer is an `@app.middleware("http")` around `call_next`, timed by hand, that forgets half the fields and adds the time of its `enqueue` to the slow request's own response.

`SlowRequestMiddleware` does it once: for every request whose duration is **greater than or equal to** `threshold_ms`, it builds a `SlowRequestSample` and calls your `on_slow`.

## Complete example

```python
import asyncio

import httpx
from fastapi import Depends, FastAPI, Request
from pydantic import JsonValue

from tempest_fastapi_sdk.api import SlowRequestMiddleware, SlowRequestSample
from tempest_fastapi_sdk.core.timing import timed


async def on_slow(sample: SlowRequestSample) -> None:
    print(sample.model_dump_json(indent=2))


def slow_attributes(request: Request) -> dict[str, JsonValue]:
    return {"principal_id": getattr(request.state, "user_id", None)}


def current_user(request: Request) -> str:
    request.state.user_id = "user-42"
    return "user-42"


@timed("service")
async def load_order(order_id: int) -> dict[str, int]:
    await asyncio.sleep(0.3)
    return {"id": order_id}


app: FastAPI = FastAPI()
app.add_middleware(
    SlowRequestMiddleware,
    threshold_ms=200,
    on_slow=on_slow,
    attributes=slow_attributes,
    exempt_paths=("/health",),
)


@app.get("/orders/{order_id}")
async def get_order(order_id: int, user: str = Depends(current_user)) -> dict[str, int]:
    return await load_order(order_id)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


async def main() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await client.get("/health")
        await client.get("/orders/7")


if __name__ == "__main__":
    asyncio.run(main())
```

Running the file, `/health` (exempt) does not show up and `/orders/7` prints (`duration_ms` and `started_at` change on every run):

```json
{
  "method": "GET",
  "route": "/orders/{order_id}",
  "path": "/orders/7",
  "status": 200,
  "duration_ms": 326.292,
  "threshold_ms": 200.0,
  "started_at": "2026-12-21T18:07:10.037021Z",
  "layers": {
    "service_ms": 300.406
  },
  "query_count": null,
  "query_ms": null,
  "pool_wait_ms": null,
  "request_id": null,
  "error": null,
  "attributes": {
    "principal_id": "user-42"
  }
}
```

In production, `on_slow` enqueues instead of printing — `await queue.enqueue("persist_slow_request", sample.model_dump(mode="json"))`.

## Piece by piece

### What the sample carries

| Field | What it is |
| --- | --- |
| `method`, `path` | The request's method and path. *(v1.7.0+)* The token of `/auth/password-reset/{token}` and its siblings reads `[REDACTED]`; `redact_capability_urls=False` on the middleware gives the raw path back. |
| `route` | The route **template** (`/orders/{order_id}`). A request that matched no route (every scanner 404) gets `"<unmatched>"` (`UNMATCHED_ROUTE_LABEL`), the same value as `PrometheusMiddleware`'s label — group by `route`, not by `path`. |
| `status` | The status sent, or `500` when an exception escaped before any response. |
| `duration_ms`, `threshold_ms`, `started_at` | The request duration, the configured limit and the request start in UTC. |
| `layers` | Milliseconds accumulated per layer by `@timed` / `instrument_layer`, keyed `"<layer>_ms"` like the access log's `layers` field. Empty when nothing instrumented ran. With `DependencyMetrics(per_name_layer=True)`, a `dep.<name>_ms` per dependency called comes along with `dep_ms` ([Metric sinks](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metric-sinks.md)). |
| `query_count`, `query_ms` | The request's SQL statements and their time in the driver — `null` when no `QueryCounter` is attached to any engine. |
| `repeated_queries` | *(v1.20.0+)* Up to 10 queries that repeated, with `statement`, `count`, `total_ms` and `origin` (the lines of the project). Needs a `QueryCounter` with [`warn_repeated`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/slow-queries.md#which-query-repeats-warn_repeated); empty otherwise. |
| `pool_wait_ms` | How long the request waited for a free connection from the SQLAlchemy pool — `null` when no `PoolMetrics` is attached (see [Pool metrics](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/pool-metrics.md)). |
| `request_id` | The correlation id from `RequestIDMiddleware`, in either registration order. |
| `error` | Class name of the exception that escaped the app, or `null`. |
| `attributes` | Whatever your `attributes` extractor returned. |

Request and response bodies never enter the sample.

### `on_slow` adds no latency to the request

- On a request that completed, the callback runs **after** the last body message was handed to the server — the same point Starlette's `BackgroundTasks` run at.
- When an exception escapes the app, no response went out yet (the server answers the `500` further out). Then the callback goes to a background task, so it does not delay that `500`; the exception keeps propagating unchanged.
- `async def` is awaited; a plain function runs in the thread pool, so a blocking write does not stall the event loop.

!!! note "An exception in the callback never becomes a 500"
    If `on_slow` raises, the exception is logged on the `tempest.slow_request` logger (with traceback) and dropped: the client gets the response the handler gave. The same goes for the `attributes` extractor — if it raises, or returns something that is not JSON, the sample goes out with empty `attributes` and an error line on the same logger.

### `attributes` reads the finished request

The extractor receives the `Request` **after** the app answered, so it sees what the auth dependency stored on `request.state`. It is only called for slow requests, must be synchronous and cheap, and returns JSON values (`dict[str, JsonValue]`).

The extractor nearly every service writes — the authenticated principal's id — ships ready: `attributes=principal_attributes("auth_user")` reads `request.state.auth_user.id` (or `["id"]` for a dict) and returns `{"user_id": <id or None>}`, with `None` on a public route. `id_field=` and `key=` change the names; it works on `LatencyMiddleware` too.

### Streaming responses

The duration runs until the **last chunk** handed to the server, not until the headers. A three-chunk `StreamingResponse` with 50 ms between chunks measures at least 150 ms (`tests/api/test_slow_request.py::TestStreaming`). That is why a stream held open on purpose (SSE) is always "slow": exempt its prefix with `exempt_prefixes=("/api/sse",)`.

### Queries and layers, alongside the access log

- With a `QueryCounter` attached (see [Detect slow queries](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/slow-queries.md)), the middleware opens a `track_queries()` scope per request. Nested scopes count upwards, so an outer `AccessLogMiddleware(include_query_count=True)` sees the same count.
- For layers, it reuses the accumulator an outer `AccessLogMiddleware(include_layer_timings=True)` already bound, and binds its own when there is none — the sample's `layers` and the log line's match.

### Exemptions

`exempt_paths` matches by equality and `exempt_prefixes` by prefix, like every middleware in the SDK.

## Recap

- `app.add_middleware(SlowRequestMiddleware, threshold_ms=..., on_slow=...)` calls the callback with a `SlowRequestSample` for every request lasting `>= threshold_ms`.
- The route is the template; every 404 becomes `"<unmatched>"`.
- The callback runs after the response, and an exception in it (or in `attributes`) is logged, never a 500.
- `layers` comes from `@timed`, `query_count` from `QueryCounter`, `attributes` from your extractor reading `request.state`.
- With streaming, the duration runs until the last chunk — exempt SSE.

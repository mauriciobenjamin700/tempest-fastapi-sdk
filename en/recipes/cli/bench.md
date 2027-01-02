# Benchmark a route: `tempest bench`

Use to know whether a change made a route slower or made it run more queries.

Part of the [CLI](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/cli.md) recipe.

## Measure before the change

```bash
tempest bench "GET /api/orders" --save base.json
```

```text
GET /api/orders: 200 requests
  median 1.443 ms, IQR 0.282 ms, p95 2.166 ms
  2 queries per request, 0.289 ms
In process, one request at a time: no network, no server, no concurrency.
wrote base.json
```

The app starts inside the command, with its `lifespan`, and gets 20 discarded requests and
200 timed ones, one at a time.

| Number | What it says |
| --- | --- |
| `median` | The time of a typical request. |
| `IQR` | How much the time varies. A smaller difference proves nothing. |
| `p95` | 95% of the requests stayed below it. |
| `queries` | SQL statements of one request, on every engine, `BEGIN` and `SAVEPOINT` left out. |

Queries are counted in one extra request, after the timed ones, and only the request's own:
the service's background loops are left out.

!!! warning "It is the database of your `.env`"
    The command uses the environment's configuration. Run it on a development database with
    several rows: with a single order, the N+1 does not show.

## Measure after it and compare

```bash
tempest bench "GET /api/orders" --compare base.json
```

```text
GET /api/orders: 200 requests
  median 7.964 ms, IQR 4.902 ms, p95 17.456 ms
  21 queries per request, 13.917 ms
  repeated 20x in 13.5 ms: SELECT ? AS customer
    at src/services/__init__.py:11 in list_orders
    at src/server.py:24 in orders
In process, one request at a time: no network, no server, no concurrency.
compared with base.json: queries 2 -> 21, median 1.443 -> 7.964 ms (+451.9%)
error: the route runs more queries
```

The command exits with code 1, because the route went from 2 to 21 queries, and shows the
query that repeats and the line that runs it.

**Time alone does not fail.** It changes between machines, and even between two runs. To
check the time too, on the machine that saved the baseline, say how much the median may
grow:

```bash
tempest bench "GET /api/orders" --compare base.json --max-regression 20%
```

### The baseline holds for another id and another machine

The comparison is by route, `GET /api/orders/{order_id}`, not by URL. A baseline saved with
one id serves another, so you can rebuild the seed or compare on a colleague's machine:

```bash
tempest bench "GET /api/orders/42" --save base.json
tempest bench "GET /api/orders/97" --compare base.json
```

When the values change, the command says on stderr which URL the baseline came from: an order
with more items may run more queries with no change in the code.

- Another route is refused, with code 2.
- So are different names in the query string (`?expand=items` on one side only), since that
  is another request. Different values compare.
- A baseline saved before 1.23.0 has no route and still compares only with the same URL. Save
  it again.
- When a middleware answers in the route's place, the route is unknown, and the baseline also
  compares only with the same URL.

## An app with a rate limit

`bench` sends every request back to back, from the same client. So they skip the SDK's rate
limit (`RateLimitMiddleware` and `make_rate_limit_dependency`), and the store, which may be
down on your machine, is not consulted.

No client can ask for this over the network: the mark sits in the ASGI scope, which only code
inside the process writes.

- To measure the limit together with the route, use `--with-rate-limit`.
- The other limits still apply: the ones in `make_auth_router` (login, signup) and the ones
  that are not the SDK's. In that case, build an app without it and
  pass `--app src.bench:app`.

## Routes with parameters, login and a body

```bash
tempest bench "GET /api/orders/42?expand=items"
tempest bench "GET /api/me" -H "Authorization: Bearer $TOKEN"
tempest bench "POST /api/orders" --body order.json --allow-writes
```

- A real value goes in the place of `{order_id}`.
- An answer outside 2xx stops the measurement, with the status and the start of the body.
- A method that writes needs `--allow-writes`, and **really writes on every request**: 221 by
  default.
- The `--save` file holds method, path (query string included), the route, numbers and, for each
  repeated query, the SQL without values and the lines of the project. Headers and body are
  left out.

## Options

| Option | Default | What it does |
| --- | --- | --- |
| `-n`, `--repetitions` | `200` | Timed requests. |
| `--warmup` | `20` | Requests discarded first. |
| `-H`, `--header` | — | `"Name: value"`, repeatable. |
| `--body` | — | File sent as the body, `application/json` unless a header says otherwise. |
| `--save` | — | Writes the result as JSON. |
| `--compare` | — | Compares with a saved result of the same route. |
| `--max-regression` | — | With `--compare`, also fails when the median grows more than this. |
| `--allow-writes` | off | Accepts `POST`, `PUT`, `PATCH` and `DELETE`. |
| `--with-rate-limit` | off | Keeps the SDK's rate limit, which the requests skip by default. |
| `--json` | off | Only the JSON on stdout. |
| `-a`, `--app` | — | The app, as `module:attribute`. |

Exit code: `0` passed; `1` the route got worse, answered an error, raised an
exception, or writes without `--allow-writes`; `2` invalid option, or an app that does not import.

What the service prints goes to stderr, and its log below `WARNING` is silent during the
measurement.

## In Python

`benchmark_async` measures any async function, and `benchmark_route` a route:

```python
import asyncio

from fastapi import FastAPI

from tempest_fastapi_sdk.testing import (
    BenchmarkResult,
    benchmark_async,
    benchmark_route,
)

app = FastAPI()


@app.get("/ping")
async def ping() -> str:
    """Answer."""
    return "pong"


async def main() -> None:
    """Measure the route and the function behind it."""
    route: BenchmarkResult = await benchmark_route(app, "GET /ping", repetitions=50)
    function: BenchmarkResult = await benchmark_async(ping, repetitions=50)
    print(route.median_ms, function.median_ms, route.queries)


asyncio.run(main())
```

For a synchronous function or a model, use
[`benchmark()` from `modelops`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/modelops/measure.md).

!!! note "It is not a load test"
    Network, server and concurrency are left out. To know how many users the service takes,
    use a tool such as Locust or k6 against a staging environment.

## Recap

- `--save` before the change, `--compare` after it, with any id of the same route.
- The SDK's rate limit stays out of the measurement, unless `--with-rate-limit`.
- More queries always fails; time, only with `--max-regression`.
- In a test, [`assert_no_repeated_queries`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/testing/database.md#n1-in-a-test-assert_no_repeated_queries)
  keeps the N+1 from coming back.

"""Time a coroutine or a route, and count the queries it runs.

Everything happens in this process, one call after another: the network, the
server and concurrency are not measured. It answers "did this change make the
route slower, or run more queries?", not "how many users does it take?".
"""

from __future__ import annotations

import statistics
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from inspect import isawaitable
from typing import TYPE_CHECKING, Final

from tempest_fastapi_sdk.db.query_recorder import RepeatedQuery, record_task_queries

if TYPE_CHECKING:
    from starlette.applications import Starlette
    from starlette.types import Receive, Scope, Send

DEFAULT_REPETITIONS: Final[int] = 200
"""Timed calls."""

DEFAULT_WARMUP: Final[int] = 20
"""Calls run and discarded first: connections, caches and lazy imports."""

_SAFE_METHODS: Final[frozenset[str]] = frozenset({"GET", "HEAD", "OPTIONS"})
_BODY_PREVIEW: Final[int] = 300


class RouteBenchmarkError(RuntimeError):
    """A route that cannot be measured: refused method, or a non-2xx answer."""


@dataclass(frozen=True, slots=True)
class BenchmarkResult:
    """What a benchmark measured.

    Attributes:
        name (str): What was measured, such as ``"GET /api/orders"``.
        repetitions (int): Timed calls.
        warmup (int): Discarded calls.
        median_ms (float): Median time of a call, in milliseconds.
        iqr_ms (float): Distance between the first and third quartiles: how
            much the time varies. A difference smaller than it says little.
        p95_ms (float): 95th percentile.
        queries (int): SQL statements of one call, transaction control left
            out, on every engine.
        query_ms (float): Time of those statements in the driver.
        repeated (tuple[RepeatedQuery, ...]): Queries one call ran three times
            or more from the same lines.
        route (str | None): Method and template of the route that answered,
            such as ``"GET /api/orders/{order_id}"``. ``None`` outside
            :func:`benchmark_route`, or when the template is unknown: a
            middleware answered, or handed the app a copy of the scope.
    """

    name: str
    repetitions: int
    warmup: int
    median_ms: float
    iqr_ms: float
    p95_ms: float
    queries: int
    query_ms: float
    repeated: tuple[RepeatedQuery, ...] = field(default=())
    route: str | None = None


def _summarize(
    name: str,
    times: list[float],
    *,
    warmup: int,
    queries: int,
    query_ms: float,
    repeated: list[RepeatedQuery],
) -> BenchmarkResult:
    """Reduce the timings to the numbers of the report.

    Args:
        name (str): What was measured.
        times (list[float]): Milliseconds of each timed call, two at least.
        warmup (int): Discarded calls.
        queries (int): Statements of one call.
        query_ms (float): Time of those statements.
        repeated (list[RepeatedQuery]): The ones that repeated.

    Returns:
        BenchmarkResult: The result.
    """
    cuts = statistics.quantiles(times, n=100, method="inclusive")
    return BenchmarkResult(
        name=name,
        repetitions=len(times),
        warmup=warmup,
        median_ms=round(cuts[49], 3),
        iqr_ms=round(cuts[74] - cuts[24], 3),
        p95_ms=round(cuts[94], 3),
        queries=queries,
        query_ms=round(query_ms, 3),
        repeated=tuple(repeated),
    )


async def benchmark_async(
    call: Callable[[], Awaitable[object]],
    *,
    name: str | None = None,
    repetitions: int = DEFAULT_REPETITIONS,
    warmup: int = DEFAULT_WARMUP,
) -> BenchmarkResult:
    """Time an async callable and count the queries of one call.

    The queries are counted in one call more, after the timed ones, because
    finding where each comes from costs time. In all, ``call`` runs
    ``warmup + repetitions + 1`` times.

    Example:
        >>> result = await benchmark_async(lambda: service.list_orders())
        >>> result.median_ms, result.queries

    Args:
        call (Callable[[], Awaitable[object]]): Returns a new awaitable each
            time.
        name (str | None): Name for the result. Defaults to the callable's.
        repetitions (int): Timed calls, two at least.
        warmup (int): Calls to discard first.

    Returns:
        BenchmarkResult: The result.

    Raises:
        ValueError: When ``repetitions`` is below 2 or ``warmup`` is negative.
        TypeError: When ``call`` returns something that cannot be awaited.
    """
    if repetitions < 2:
        raise ValueError("repetitions must be >= 2")
    if warmup < 0:
        raise ValueError("warmup must be >= 0")
    times: list[float] = []
    for index in range(warmup + repetitions):
        started = time.perf_counter()
        pending = call()
        if not isawaitable(pending):
            raise TypeError(
                "benchmark_async() needs a callable that returns an awaitable; "
                "for a synchronous one, use tempest_modelops.benchmark()"
            )
        await pending
        if index >= warmup:
            times.append((time.perf_counter() - started) * 1000.0)
    with record_task_queries() as recording:
        await call()
    return _summarize(
        name or getattr(call, "__qualname__", type(call).__qualname__),
        times,
        warmup=warmup,
        queries=recording.count,
        query_ms=sum(query.elapsed_ms for query in recording.queries),
        repeated=recording.repeated(),
    )


def split_route(route: str) -> tuple[str, str]:
    """Read ``"METHOD /path?query"``.

    Args:
        route (str): The request; ``GET`` when no method is given.

    Returns:
        tuple[str, str]: Method and URL.

    Raises:
        ValueError: When there is no path, or it still has ``{parameters}``.
    """
    first, _, rest = route.strip().partition(" ")
    method, url = (first.upper(), rest.strip()) if rest else ("GET", first)
    if not url.startswith("/"):
        raise ValueError(f"{route!r} is not 'METHOD /path'")
    if "{" in url:
        raise ValueError(
            f"{url} is a template: put a real value in the place of each {{parameter}}"
        )
    return method, url


def _matched_template(scope: Scope) -> str | None:
    """Return the template of the route a served request matched.

    Args:
        scope (Scope): The ASGI scope, after the application served it.

    Returns:
        str | None: The template, with the path of the ``Mount`` it sits
        under, or ``None`` when no route left itself in the scope.
    """
    from tempest_fastapi_sdk.api.routing import route_template

    template = route_template(scope)
    if template is None or "app_root_path" not in scope:
        return template
    return f"{scope.get('root_path', '')}{template}"


async def benchmark_route(
    app: Starlette,
    route: str,
    *,
    headers: Mapping[str, str] | None = None,
    content: bytes | None = None,
    repetitions: int = DEFAULT_REPETITIONS,
    warmup: int = DEFAULT_WARMUP,
    allow_writes: bool = False,
    rate_limit: bool = False,
) -> BenchmarkResult:
    """Time a route of an application, in process, with its lifespan running.

    The requests come one after another from one client, so the SDK's rate
    limit would refuse them, or cost a wait each when its store is down. They
    skip it, in ``RateLimitMiddleware`` and ``make_rate_limit_dependency``.

    Args:
        app (Starlette): The application, FastAPI included.
        route (str): ``"GET /api/orders?status=open"``, with real values in
            the place of ``{parameters}``. ``GET`` when no method is given.
        headers (Mapping[str, str] | None): Headers to send, such as
            ``Authorization``.
        content (bytes | None): Body to send.
        repetitions (int): Timed requests, two at least.
        warmup (int): Requests to discard first.
        allow_writes (bool): Accept a method other than ``GET``, ``HEAD`` and
            ``OPTIONS``. The route then really writes, on every request.
        rate_limit (bool): Keep the rate limit, to measure it with the route.

    Returns:
        BenchmarkResult: The result.

    Raises:
        ValueError: When ``route``, ``repetitions`` or ``warmup`` is invalid.
        RouteBenchmarkError: When the method writes and ``allow_writes`` is
            off, when the route raises, or when an answer is not 2xx: timing
            an error says nothing.
    """
    from httpx import ASGITransport, AsyncClient

    from tempest_fastapi_sdk.api.middlewares._benchmark_mark import UNLIMITED_KEY

    served: Scope = {}
    method, url = split_route(route)
    if method not in _SAFE_METHODS and not allow_writes:
        raise RouteBenchmarkError(
            f"{method} may write, and would run {warmup + repetitions + 1} times; "
            "allow writes explicitly to measure it"
        )

    async with app.router.lifespan_context(app) as state:

        async def with_state(scope: Scope, receive: Receive, send: Send) -> None:
            """Serve a request with the lifespan state, as a server does.

            Args:
                scope (Scope): The ASGI scope.
                receive (Receive): The ASGI receive channel.
                send (Send): The ASGI send channel.
            """
            nonlocal served
            served = {
                **scope,
                "state": dict(state or {}),
                UNLIMITED_KEY: not rate_limit,
            }
            await app(served, receive, send)

        async with AsyncClient(
            transport=ASGITransport(app=with_state), base_url="http://localhost"
        ) as client:

            async def request() -> None:
                """Send one request.

                Raises:
                    RouteBenchmarkError: When the answer is not 2xx, or the
                        route raised.
                """
                try:
                    response = await client.request(
                        method, url, headers=dict(headers or {}), content=content
                    )
                except Exception as exc:
                    raise RouteBenchmarkError(
                        f"{method} {url} raised {type(exc).__name__}: {exc}"
                    ) from exc
                if not response.is_success:
                    raise RouteBenchmarkError(
                        f"{method} {url} answered {response.status_code}: "
                        f"{response.text[:_BODY_PREVIEW]}"
                    )

            result = await benchmark_async(
                request,
                name=f"{method} {url}",
                repetitions=repetitions,
                warmup=warmup,
            )
    template = _matched_template(served)
    return replace(result, route=f"{method} {template}" if template else None)


__all__: list[str] = [
    "DEFAULT_REPETITIONS",
    "DEFAULT_WARMUP",
    "BenchmarkResult",
    "RouteBenchmarkError",
    "benchmark_async",
    "benchmark_route",
    "split_route",
]

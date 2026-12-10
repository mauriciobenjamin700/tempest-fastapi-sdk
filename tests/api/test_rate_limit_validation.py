"""Non-finite limits and the fail-open ``RateLimit-Remaining`` (#982)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import httpx
import pytest
from fastapi import FastAPI

from tempest_fastapi_sdk.api import make_rate_limit_dependency
from tempest_fastapi_sdk.api.middlewares.quota import RateLimitRule
from tempest_fastapi_sdk.api.middlewares.rate_limit import (
    FailOpenRateLimitStore,
    MemoryRateLimitStore,
    RateLimitMiddleware,
    RateLimitResult,
    RedisRateLimitStore,
)

NON_FINITE: tuple[float, ...] = (float("nan"), float("inf"), float("-inf"))
"""Values a ``<= 0`` / ``< 1`` comparison alone lets through (or mis-handles)."""


def _middleware(**options: float) -> object:
    """Construct the middleware with the given limit options.

    Args:
        **options (float): Forwarded to :class:`RateLimitMiddleware`.

    Returns:
        object: The constructed middleware.
    """
    return RateLimitMiddleware(FastAPI(), **options)  # type: ignore[arg-type]


def _dependency(**options: float) -> object:
    """Construct the dependency with the given limit options.

    Args:
        **options (float): Forwarded to ``make_rate_limit_dependency``.

    Returns:
        object: The constructed dependency.
    """
    defaults: dict[str, float] = {"max_requests": 5, "window_seconds": 60.0}
    defaults.update(options)
    return make_rate_limit_dependency(  # type: ignore[misc]
        store=MemoryRateLimitStore(),
        **defaults,  # type: ignore[arg-type]
    )


def _rule(**options: float) -> object:
    """Construct a rule with the given limit options.

    Args:
        **options (float): Forwarded to :class:`RateLimitRule`.

    Returns:
        object: The constructed rule.
    """
    defaults: dict[str, float] = {"max_requests": 5, "window_seconds": 60.0}
    defaults.update(options)
    return RateLimitRule(**defaults)  # type: ignore[arg-type]


BUILDERS: tuple[Callable[..., object], ...] = (_middleware, _dependency, _rule)


class TestNonFiniteLimits:
    """Every place that validates a window or a limit refuses nan and inf."""

    @pytest.mark.parametrize("build", BUILDERS)
    @pytest.mark.parametrize("value", NON_FINITE)
    def test_window_must_be_finite(
        self, build: Callable[..., object], value: float
    ) -> None:
        """``window_seconds`` of nan or inf is refused at construction."""
        with pytest.raises(ValueError, match="window_seconds"):
            build(window_seconds=value)

    @pytest.mark.parametrize("build", BUILDERS)
    @pytest.mark.parametrize("value", NON_FINITE)
    def test_limit_must_be_finite(
        self, build: Callable[..., object], value: float
    ) -> None:
        """``max_requests`` of nan or inf is refused at construction."""
        with pytest.raises(ValueError, match="max_requests"):
            build(max_requests=value)

    @pytest.mark.parametrize("value", NON_FINITE)
    def test_burst_must_be_finite(self, value: float) -> None:
        """A token-bucket capacity of nan or inf is refused."""
        with pytest.raises(ValueError, match="burst"):
            RateLimitRule(5, 60.0, burst=value)  # type: ignore[arg-type]

    def test_finite_values_are_still_accepted(self) -> None:
        """The usual configuration keeps constructing."""
        RateLimitMiddleware(FastAPI(), max_requests=1, window_seconds=0.5)
        RateLimitRule(1, 0.5, burst=1)


class _Down:
    """A backend that is unreachable, as Redis is during an incident."""

    async def hit(
        self, key: str, max_requests: int, window_seconds: float
    ) -> RateLimitResult:
        """Fail like an unreachable store.

        Args:
            key (str): Ignored.
            max_requests (int): Ignored.
            window_seconds (float): Ignored.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError("down")

    async def eval(self, *args: object) -> list[int]:
        """Fail like an unreachable Redis.

        Args:
            *args (object): Ignored.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError("down")


class TestFailOpenRemaining:
    """Both fail-open paths report the same ``remaining``."""

    def test_wrapper_and_redis_fail_open_agree(self) -> None:
        """``max_requests - 1``, as a first hit on an empty window reports."""
        wrapped = asyncio.run(FailOpenRateLimitStore(_Down()).hit("k", 10, 60.0))
        redis = asyncio.run(
            RedisRateLimitStore(_Down(), fail_open=True).hit("k", 10, 60.0)  # type: ignore[arg-type]
        )
        first_hit = asyncio.run(MemoryRateLimitStore().hit("k", 10, 60.0))
        assert wrapped.remaining == redis.remaining == first_hit.remaining == 9

    async def test_header_during_an_outage(self) -> None:
        """The response header carries the aligned value."""
        app = FastAPI()

        @app.get("/ping")
        async def ping() -> dict[str, str]:
            return {"ok": "yes"}

        app.add_middleware(
            RateLimitMiddleware,
            store=FailOpenRateLimitStore(_Down()),
            max_requests=10,
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            response = await c.get("/ping")
        assert response.status_code == 200
        assert response.headers["RateLimit-Remaining"] == "9"

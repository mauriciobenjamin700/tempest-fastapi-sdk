"""Auth and rate-limit scenarios: what a guard costs on top of the same route.

Every app answers the same constant from ``GET /me`` (or ``POST /me``), so
the gap between a scenario and its baseline is the price of the guard:
decoding a bearer JWT, resolving the user from it, comparing a shared
secret, counting the request in a rate-limit store (in memory or in Redis),
or checking the double-submit CSRF pair. The refusal paths (``401``,
``403``, ``429``) are measured on their own, because a guard is hit hardest
by the traffic it refuses.

The rate limits that must not refuse use a one-second window with a ceiling
no run reaches, so the sliding-window log holds at most one second of
requests; the ones that must refuse allow ten requests per hour, which the
warm-up spends before the first measured step.
"""

from __future__ import annotations

import os
from typing import Any

import jwt
from fastapi import Depends, FastAPI
from redis.asyncio import Redis

from scripts.bench.scenario import Probe, Scenario
from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import (
    CSRFMiddleware,
    MemoryRateLimitStore,
    RateLimitMiddleware,
    RedisRateLimitStore,
    key_by_jwt_subject,
    make_bearer_token_dependency,
    make_jwt_user_dependency,
    make_rate_limit_dependency,
    make_token_dependency,
)
from tempest_fastapi_sdk.utils import JWTUtils
from tempest_fastapi_sdk.utils.token_types import ACCESS_TOKEN_TYPE

SECRET: str = "bench-secret-0123456789abcdef0123456789abcdef"
"""HMAC key every scenario signs and verifies with."""

API_KEY: str = "bench-api-key-0123456789abcdef"
"""Shared secret for the ``X-Token`` scenario."""

CSRF_VALUE: str = "bench-csrf-0123456789abcdef0123456789abcdef"
"""Value sent as both the CSRF cookie and the CSRF header."""

VALID_TOKEN: str = jwt.encode(
    {"sub": "user-1", "typ": ACCESS_TOKEN_TYPE, "iat": 1767225600, "exp": 4102444800},
    SECRET,
    algorithm="HS256",
)
"""An access token valid until 2100, identical in every process."""

FORGED_TOKEN: str = jwt.encode(
    {"sub": "user-1", "typ": ACCESS_TOKEN_TYPE, "iat": 1767225600, "exp": 4102444800},
    "not-the-bench-secret-0123456789abcdef",
    algorithm="HS256",
)
"""Same claims signed with another key: the signature check refuses it."""

NO_LIMIT: int = 100_000_000
"""A ceiling no run reaches inside a one-second window."""

LOW_LIMIT: int = 10
"""Requests allowed per hour on the scenarios that measure the 429 path."""

USERS: dict[str, dict[str, str]] = {"user-1": {"id": "user-1", "name": "Bench"}}
"""The in-memory user table the JWT user loader reads."""


def _jwt() -> JWTUtils:
    """Build the JWT helper every scenario verifies with.

    Returns:
        JWTUtils: HS256 helper over :data:`SECRET`.
    """
    return JWTUtils(SECRET)


def _redis() -> Redis:
    """Connect to the bench Redis from ``BENCH_REDIS_URL``.

    Returns:
        Redis: An asyncio client; it connects on first use.
    """
    return Redis.from_url(os.environ["BENCH_REDIS_URL"])


def _plain(app: FastAPI) -> FastAPI:
    """Add the unguarded routes and the SDK exception handlers.

    Args:
        app (FastAPI): The app.

    Returns:
        FastAPI: The same app.
    """

    @app.get("/me")
    async def me() -> dict[str, str]:
        """Answer a constant."""
        return {"ok": "1"}

    @app.post("/me")
    async def me_post() -> dict[str, str]:
        """Answer a constant to an unsafe method."""
        return {"ok": "1"}

    register_exception_handlers(app)
    return app


def baseline() -> FastAPI:
    """Exception handlers and an unguarded route, nothing else.

    Returns:
        FastAPI: The app.
    """
    return _plain(FastAPI())


def bearer_jwt() -> FastAPI:
    """``GET /me`` behind ``make_bearer_token_dependency``.

    Returns:
        FastAPI: The app.
    """
    app = FastAPI()
    decode = make_bearer_token_dependency(_jwt())

    @app.get("/me")
    async def me(claims: dict[str, Any] | None = Depends(decode)) -> dict[str, str]:
        """Echo the subject of the decoded token."""
        return {"ok": str(claims["sub"]) if claims else "0"}

    register_exception_handlers(app)
    return app


async def _load_user(subject: str) -> dict[str, str] | None:
    """Resolve a subject from the in-memory table.

    Args:
        subject (str): The ``sub`` claim.

    Returns:
        dict[str, str] | None: The user, ``None`` when unknown.
    """
    return USERS.get(subject)


def jwt_user() -> FastAPI:
    """``GET /me`` behind ``make_jwt_user_dependency`` with a dict loader.

    Returns:
        FastAPI: The app.
    """
    app = FastAPI()
    current_user = make_jwt_user_dependency(_jwt(), _load_user)

    @app.get("/me")
    async def me(user: dict[str, str] = Depends(current_user)) -> dict[str, str]:
        """Echo the resolved user id."""
        return {"ok": user["id"]}

    register_exception_handlers(app)
    return app


def x_token() -> FastAPI:
    """``GET /me`` behind ``make_token_dependency`` (shared-secret header).

    Returns:
        FastAPI: The app.
    """
    app = FastAPI()
    require_token = make_token_dependency(API_KEY)

    @app.get("/me", dependencies=[Depends(require_token)])
    async def me() -> dict[str, str]:
        """Answer a constant."""
        return {"ok": "1"}

    register_exception_handlers(app)
    return app


def rate_limit_memory() -> FastAPI:
    """``RateLimitMiddleware`` with the in-memory store, never refusing.

    Returns:
        FastAPI: The app.
    """
    app = _plain(FastAPI())
    app.add_middleware(RateLimitMiddleware, max_requests=NO_LIMIT, window_seconds=1.0)
    return app


def rate_limit_memory_429() -> FastAPI:
    """``RateLimitMiddleware`` with the in-memory store, refusing.

    Returns:
        FastAPI: The app.
    """
    app = _plain(FastAPI())
    app.add_middleware(
        RateLimitMiddleware, max_requests=LOW_LIMIT, window_seconds=3600.0
    )
    return app


def rate_limit_jwt_subject() -> FastAPI:
    """In-memory ``RateLimitMiddleware`` keyed by the bearer token's ``sub``.

    Returns:
        FastAPI: The app.
    """
    app = _plain(FastAPI())
    app.add_middleware(
        RateLimitMiddleware,
        max_requests=NO_LIMIT,
        window_seconds=1.0,
        key_func=key_by_jwt_subject(_jwt()),
    )
    return app


def rate_limit_dependency() -> FastAPI:
    """``make_rate_limit_dependency`` on the route, in-memory store.

    Returns:
        FastAPI: The app.
    """
    app = FastAPI()
    limit = make_rate_limit_dependency(
        MemoryRateLimitStore(), max_requests=NO_LIMIT, window_seconds=1.0
    )

    @app.get("/me", dependencies=[Depends(limit)])
    async def me() -> dict[str, str]:
        """Answer a constant."""
        return {"ok": "1"}

    register_exception_handlers(app)
    return app


def rate_limit_redis() -> FastAPI:
    """``RateLimitMiddleware`` with the Redis store, never refusing.

    Returns:
        FastAPI: The app.
    """
    app = _plain(FastAPI())
    app.add_middleware(
        RateLimitMiddleware,
        max_requests=NO_LIMIT,
        window_seconds=1.0,
        store=RedisRateLimitStore(_redis(), namespace="bench-open"),
    )
    return app


def rate_limit_redis_429() -> FastAPI:
    """``RateLimitMiddleware`` with the Redis store, refusing.

    Returns:
        FastAPI: The app.
    """
    app = _plain(FastAPI())
    app.add_middleware(
        RateLimitMiddleware,
        max_requests=LOW_LIMIT,
        window_seconds=3600.0,
        store=RedisRateLimitStore(_redis(), namespace="bench-closed"),
    )
    return app


def csrf() -> FastAPI:
    """``CSRFMiddleware`` in front of the unguarded routes.

    Returns:
        FastAPI: The app.
    """
    app = _plain(FastAPI())
    app.add_middleware(CSRFMiddleware)
    return app


_HERE = "scripts.bench.scenarios.auth"
_BEARER: dict[str, str] = {"authorization": f"Bearer {VALID_TOKEN}"}
_CSRF_PAIR: dict[str, str] = {
    "cookie": f"csrf_token={CSRF_VALUE}",
    "x-csrf-token": CSRF_VALUE,
}

SCENARIOS: list[Scenario] = [
    Scenario(
        name="auth_baseline",
        area="auth",
        description="handlers + unguarded GET /me",
        factory=f"{_HERE}:baseline",
        probe=Probe("/me"),
    ),
    Scenario(
        name="auth_bearer_jwt",
        area="auth",
        description="make_bearer_token_dependency, valid HS256 token",
        factory=f"{_HERE}:bearer_jwt",
        probe=Probe("/me", headers=_BEARER),
        baseline="auth_baseline",
    ),
    Scenario(
        name="auth_bearer_jwt_forged",
        area="auth",
        description="make_bearer_token_dependency, bad signature (401 envelope)",
        factory=f"{_HERE}:bearer_jwt",
        probe=Probe(
            "/me",
            headers={"authorization": f"Bearer {FORGED_TOKEN}"},
            expect_status=401,
        ),
        baseline="auth_baseline",
    ),
    Scenario(
        name="auth_bearer_missing",
        area="auth",
        description="make_bearer_token_dependency, no Authorization (401)",
        factory=f"{_HERE}:bearer_jwt",
        probe=Probe("/me", expect_status=401),
        baseline="auth_baseline",
    ),
    Scenario(
        name="auth_jwt_user",
        area="auth",
        description="make_jwt_user_dependency, valid token + dict loader",
        factory=f"{_HERE}:jwt_user",
        probe=Probe("/me", headers=_BEARER),
        baseline="auth_bearer_jwt",
    ),
    Scenario(
        name="auth_x_token",
        area="auth",
        description="make_token_dependency, matching X-Token header",
        factory=f"{_HERE}:x_token",
        probe=Probe("/me", headers={"x-token": API_KEY}),
        baseline="auth_baseline",
    ),
    Scenario(
        name="auth_rate_limit_memory",
        area="auth",
        description="RateLimitMiddleware, memory store, under the limit (200)",
        factory=f"{_HERE}:rate_limit_memory",
        probe=Probe("/me"),
        baseline="auth_baseline",
    ),
    Scenario(
        name="auth_rate_limit_memory_429",
        area="auth",
        description="RateLimitMiddleware, memory store, over the limit (429)",
        factory=f"{_HERE}:rate_limit_memory_429",
        probe=Probe("/me", expect_status=429),
        baseline="auth_baseline",
    ),
    Scenario(
        name="auth_rate_limit_jwt_subject",
        area="auth",
        description="RateLimitMiddleware keyed by key_by_jwt_subject (decodes JWT)",
        factory=f"{_HERE}:rate_limit_jwt_subject",
        probe=Probe("/me", headers=_BEARER),
        baseline="auth_rate_limit_memory",
    ),
    Scenario(
        name="auth_rate_limit_dependency",
        area="auth",
        description="make_rate_limit_dependency on the route, memory store",
        factory=f"{_HERE}:rate_limit_dependency",
        probe=Probe("/me"),
        baseline="auth_baseline",
    ),
    Scenario(
        name="auth_rate_limit_redis",
        area="auth",
        description="RateLimitMiddleware, Redis store (Lua), under the limit",
        factory=f"{_HERE}:rate_limit_redis",
        probe=Probe("/me"),
        services=("redis",),
        baseline="auth_rate_limit_memory",
    ),
    Scenario(
        name="auth_rate_limit_redis_429",
        area="auth",
        description="RateLimitMiddleware, Redis store (Lua), over the limit (429)",
        factory=f"{_HERE}:rate_limit_redis_429",
        probe=Probe("/me", expect_status=429),
        services=("redis",),
        baseline="auth_rate_limit_memory_429",
    ),
    Scenario(
        name="auth_post_baseline",
        area="auth",
        description="handlers + unguarded POST /me",
        factory=f"{_HERE}:baseline",
        probe=Probe("/me", method="POST", headers=_CSRF_PAIR),
    ),
    Scenario(
        name="auth_csrf",
        area="auth",
        description="CSRFMiddleware, POST with matching cookie and header",
        factory=f"{_HERE}:csrf",
        probe=Probe("/me", method="POST", headers=_CSRF_PAIR),
        baseline="auth_post_baseline",
    ),
    Scenario(
        name="auth_csrf_reject",
        area="auth",
        description="CSRFMiddleware, POST without the header (403)",
        factory=f"{_HERE}:csrf",
        probe=Probe(
            "/me",
            method="POST",
            headers={"cookie": f"csrf_token={CSRF_VALUE}"},
            expect_status=403,
        ),
        baseline="auth_post_baseline",
    ),
]

__all__: list[str] = ["SCENARIOS"]

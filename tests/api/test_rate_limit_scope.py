"""``RateLimitMiddleware`` restricted to some paths and methods (#1232).

Without a scope the middleware counts every request, so limiting one public
route meant listing all the others in ``exempt_paths`` — and every new route
entered the budget without anyone noticing.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response

from tempest_fastapi_sdk.api import (
    MemoryQuotaStore,
    MemoryRateLimitStore,
    RateLimitMiddleware,
    RateLimitRule,
    StaticRateLimitPolicy,
    apply_cors,
)

REPORTS: str = "/api/app-errors"


def _app(**options: Any) -> FastAPI:
    """Build an app with a limited route and an unrelated one.

    Args:
        **options (Any): Forwarded to :class:`RateLimitMiddleware`.

    Returns:
        FastAPI: The app.
    """
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware, **options)

    @app.api_route("/{path:path}", methods=["GET", "POST"])
    async def anything(path: str) -> str:
        return path

    return app


async def _send(app: FastAPI, method: str, path: str, **options: Any) -> Response:
    """Send one request.

    Args:
        app (FastAPI): The app.
        method (str): HTTP method.
        path (str): Request path.
        **options (Any): Forwarded to ``httpx``.

    Returns:
        Response: The answer.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        return await client.request(method, path, **options)


def _is_limited(response: Response) -> bool:
    """Tell whether a response went through the limiter.

    Args:
        response (Response): The answer.

    Returns:
        bool: ``True`` when it carries a ``RateLimit-*`` header.
    """
    return any(name.startswith("ratelimit-") for name in response.headers)


SCOPE: dict[str, Any] = {
    "only_paths": (REPORTS,),
    "only_methods": ("post",),
    "name": "reports",
}
"""One route, one method; the method in lower case on purpose."""

WINDOW: dict[str, Any] = {"max_requests": 2, "window_seconds": 60}
"""The sliding-window mode."""


def _policy() -> dict[str, Any]:
    """Build the policy mode with the same ceiling as :data:`WINDOW`.

    Returns:
        dict[str, Any]: The middleware arguments.
    """
    rule = RateLimitRule(max_requests=2, window_seconds=60)
    return {"policy": StaticRateLimitPolicy([rule]), "quota_store": MemoryQuotaStore()}


@pytest.mark.parametrize("mode", ["window", "policy"])
class TestScope:
    def _limited(self, mode: str, **options: Any) -> FastAPI:
        """Build the scoped app in one of the two counting modes.

        Args:
            mode (str): ``"window"`` or ``"policy"``.
            **options (Any): Added to the scope.

        Returns:
            FastAPI: The app.
        """
        counting = WINDOW if mode == "window" else _policy()
        return _app(**counting, **SCOPE, **options)

    async def test_only_matching_requests_are_limited(self, mode: str) -> None:
        app = self._limited(mode)
        statuses = [(await _send(app, "POST", REPORTS)).status_code for _ in range(3)]
        assert statuses == [200, 200, 429]

    @pytest.mark.parametrize(
        ("method", "path"),
        [("GET", REPORTS), ("POST", "/api/other"), ("POST", f"{REPORTS}/1")],
    )
    async def test_the_rest_passes_uncounted_and_without_headers(
        self, mode: str, method: str, path: str
    ) -> None:
        app = self._limited(mode)
        for _ in range(5):
            response = await _send(app, method, path)
            assert response.status_code == 200
            assert not _is_limited(response)
        first = await _send(app, "POST", REPORTS)
        assert first.headers["ratelimit-remaining"] == "1"

    async def test_an_exemption_beats_the_scope(self, mode: str) -> None:
        app = self._limited(mode, exempt_paths=(REPORTS,))
        for _ in range(5):
            response = await _send(app, "POST", REPORTS)
            assert response.status_code == 200
            assert not _is_limited(response)


async def test_a_cors_preflight_does_not_spend_the_budget() -> None:
    app = _app(**WINDOW, **SCOPE)
    apply_cors(app, origins=["https://front.test"])
    preflight = {
        "origin": "https://front.test",
        "access-control-request-method": "POST",
    }
    for _ in range(5):
        await _send(app, "OPTIONS", REPORTS, headers=preflight)
    assert (await _send(app, "POST", REPORTS)).headers["ratelimit-remaining"] == "1"


async def test_a_preflight_reaching_the_limiter_is_not_counted() -> None:
    app = _app(**WINDOW, **SCOPE)
    for _ in range(5):
        assert not _is_limited(await _send(app, "OPTIONS", REPORTS))
    assert (await _send(app, "POST", REPORTS)).headers["ratelimit-remaining"] == "1"


async def test_two_scopes_on_one_store_do_not_share_a_counter() -> None:
    store = MemoryRateLimitStore()
    app = _app(store=store, **WINDOW, only_paths=("/a",), name="a")
    app.add_middleware(
        RateLimitMiddleware, store=store, **WINDOW, only_paths=("/b",), name="b"
    )
    for path in ("/a", "/b"):
        statuses = [(await _send(app, "GET", path)).status_code for _ in range(3)]
        assert statuses == [200, 200, 429]


@pytest.mark.parametrize("scope", [{"only_paths": ("/a",)}, {"only_methods": ("GET",)}])
def test_a_scope_without_a_name_is_refused(scope: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="need name="):
        RateLimitMiddleware(FastAPI(), **scope)


async def test_without_a_name_the_key_is_the_one_key_func_returned() -> None:
    """A deployment on Redis keeps its counters across the upgrade."""
    seen: list[str] = []

    class Recording(MemoryRateLimitStore):
        """Remembers the keys it was asked about."""

        async def hit(self, key: str, limit: int, window_seconds: float) -> Any:
            """Record ``key`` and count it.

            Args:
                key (str): The counter key.
                limit (int): The ceiling.
                window_seconds (float): The window.

            Returns:
                Any: The decision.
            """
            seen.append(key)
            return await super().hit(key, limit, window_seconds)

    def key(request: object) -> str:
        return "caller"

    await _send(_app(store=Recording(), key_func=key), "GET", "/a")
    await _send(_app(store=Recording(), key_func=key, name="n"), "GET", "/a")
    assert seen == ["caller", "n:caller"]

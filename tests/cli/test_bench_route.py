"""``tempest bench``: baselines by route (#1357) and the rate limit (#1358)."""

from __future__ import annotations

import json
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import (
    MemoryRateLimitStore,
    RateLimitMiddleware,
    RateLimitResult,
    make_rate_limit_dependency,
)
from tempest_fastapi_sdk.cli.main import app as cli
from tempest_fastapi_sdk.testing import RouteBenchmarkError, benchmark_route

SERVER: str = """
    from fastapi import APIRouter, FastAPI

    from tempest_fastapi_sdk.api import RateLimitMiddleware

    router = APIRouter(prefix="/items")


    @router.get("/{item_id}/children")
    async def children(item_id: str, page: int = 1) -> str:
        return item_id


    @router.get("/{item_id}/parents")
    async def parents(item_id: str) -> str:
        return item_id


    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.add_middleware(RateLimitMiddleware, max_requests=3, window_seconds=60)
"""


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Write a rate-limited service and stand in it.

    Yields:
        Path: Its root.
    """
    (tmp_path / "bench_route_app.py").write_text(textwrap.dedent(SERVER))
    monkeypatch.chdir(tmp_path)
    before = list(sys.path)
    yield tmp_path
    sys.modules.pop("bench_route_app", None)
    sys.path[:] = before


def bench(*args: str) -> tuple[int, str]:
    """Run the command.

    Args:
        *args (str): Arguments.

    Returns:
        tuple[int, str]: Exit code and stderr.
    """
    result = CliRunner().invoke(cli, ["bench", *args, "-a", "bench_route_app:app"])
    return result.exit_code, result.stderr


class TestCompareByRoute:
    def test_other_id_compares_and_says_so(self, project: Path) -> None:
        assert bench("/api/items/a/children", "--save", "b.json", "-n", "4")[0] == 0
        saved = json.loads(Path("b.json").read_text())
        assert saved["route"] == "GET /api/items/{item_id}/children"
        code, err = bench("/api/items/b/children", "--compare", "b.json", "-n", "4")
        assert (code, "note: b.json measured GET /api/items/a/children" in err) == (
            0,
            True,
        )

    @pytest.mark.parametrize(
        "other", ["/api/items/a/parents", "/api/items/a/children?page=2"]
    )
    def test_another_request_is_refused(self, project: Path, other: str) -> None:
        bench("/api/items/a/children", "--save", "b.json", "-n", "4")
        code, err = bench(other, "--compare", "b.json", "-n", "4")
        assert (code, "GET /api/items/a/children" in err) == (2, True)

    def test_query_values_may_differ(self, project: Path) -> None:
        bench("/api/items/a/children?page=1", "--save", "b.json", "-n", "4")
        args = ("/api/items/b/children?page=2", "--compare", "b.json", "-n", "4")
        assert bench(*args)[0] == 0

    def test_baseline_saved_before_the_template(self, project: Path) -> None:
        bench("/api/items/a/children", "--save", "b.json", "-n", "4")
        saved = json.loads(Path("b.json").read_text())
        del saved["route"]
        Path("b.json").write_text(json.dumps(saved))
        for item, expected in (("a", 0), ("b", 2)):
            args = (f"/api/items/{item}/children", "--compare", "b.json", "-n", "4")
            assert bench(*args)[0] == expected

    async def test_mounts_with_the_same_inner_route_differ(self) -> None:
        app = FastAPI()
        for prefix in ("/a", "/b"):
            child = FastAPI()

            @child.get("/{item_id}")
            async def read(item_id: str) -> str:
                return item_id

            app.mount(prefix, child)
        for prefix in ("/a", "/b"):
            result = await benchmark_route(app, f"{prefix}/1", repetitions=2, warmup=0)
            assert result.route == f"GET {prefix}/{{item_id}}"


class BrokenStore:
    """A store whose server is down."""

    async def hit(
        self, key: str, max_requests: int, window_seconds: float
    ) -> RateLimitResult:
        """Fail.

        Args:
            key (str): Unused.
            max_requests (int): Unused.
            window_seconds (float): Unused.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError("store down")


class TestRateLimit:
    def test_default_repetitions_pass(self, project: Path) -> None:
        assert bench("/api/items/a/children")[0] == 0

    def test_flag_keeps_the_limit(self, project: Path) -> None:
        code, err = bench("/api/items/a/children", "--with-rate-limit")
        assert (code, "answered 429" in err) == (1, True)

    async def test_store_is_not_touched(self) -> None:
        app = FastAPI()
        app.add_middleware(RateLimitMiddleware, store=BrokenStore())

        @app.get("/")
        async def root() -> int:
            return 1

        assert (await benchmark_route(app, "/", repetitions=2, warmup=0)).median_ms
        with pytest.raises(RouteBenchmarkError, match="store down"):
            await benchmark_route(app, "/", repetitions=2, rate_limit=True)

    async def test_dependency_is_skipped_too(self) -> None:
        limit = make_rate_limit_dependency(
            MemoryRateLimitStore(), max_requests=1, window_seconds=60
        )
        router = APIRouter(dependencies=[Depends(limit)])

        @router.get("/")
        async def root() -> int:
            return 1

        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(router, prefix="/x")
        await benchmark_route(app, "/x/", repetitions=3, warmup=0)
        with pytest.raises(RouteBenchmarkError, match="429"):
            await benchmark_route(app, "/x/", repetitions=3, rate_limit=True)

    def test_a_client_cannot_ask_for_it(self) -> None:
        from tempest_fastapi_sdk.api.middlewares._benchmark_mark import UNLIMITED_KEY

        app = FastAPI()
        app.add_middleware(RateLimitMiddleware, max_requests=1, window_seconds=60)

        @app.get("/")
        async def root(request: Request) -> bool:
            return UNLIMITED_KEY in request.scope

        client = TestClient(app, headers={UNLIMITED_KEY: "true"})
        first = client.get("/", params={UNLIMITED_KEY: "true"})
        assert (first.status_code, first.json()) == (200, False)
        assert client.get("/").status_code == 429

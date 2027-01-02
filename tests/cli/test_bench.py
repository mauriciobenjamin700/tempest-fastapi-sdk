"""``tempest bench`` and the benchmark helpers (#1342)."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from sqlalchemy import text
from typer.testing import CliRunner

from tempest_fastapi_sdk.cli.main import app as cli
from tempest_fastapi_sdk.testing import (
    RouteBenchmarkError,
    benchmark_async,
    benchmark_route,
    create_test_engine,
)

runner = CliRunner()

SERVER: str = """
    import asyncio, logging, os, sys
    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    from fastapi import FastAPI, Header, HTTPException, Request
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import StaticPool

    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    other = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    print("imported")


    async def relay() -> None:
        async with other.connect() as connection:
            while True:
                await connection.execute(text("SELECT 'relay'"))
                await asyncio.sleep(0)


    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[dict[str, str]]:
        task = asyncio.create_task(relay())
        yield {"greeting": "hi"}
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await engine.dispose()
        await other.dispose()


    app = FastAPI(lifespan=lifespan)
    writes: list[bytes] = []


    @app.get("/orders/{order_id}")
    async def orders(order_id: int, request: Request) -> str:
        print("noise")
        logging.getLogger("svc").warning("seen")
        async with engine.connect() as connection:
            for _ in range(int(os.environ.get("QUERIES", "1"))):
                await connection.execute(text("SELECT 1"))
        return request.state.greeting


    @app.get("/boom")
    async def boom() -> None:
        raise ValueError("inside the route")


    @app.get("/me")
    async def me(authorization: str = Header()) -> str:
        if authorization != "Bearer t":
            raise HTTPException(401, "who?")
        return "me"


    @app.post("/orders")
    async def create(body: dict[str, int]) -> int:
        writes.append(b"x")
        return len(writes)
"""


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Write a service and stand in it.

    Yields:
        Path: Its root.
    """
    (tmp_path / "src").mkdir()
    (tmp_path / "src/__init__.py").write_text("")
    (tmp_path / "src/server.py").write_text(textwrap.dedent(SERVER))
    monkeypatch.chdir(tmp_path)
    before = list(sys.path)
    saved = {
        name: sys.modules.pop(name)
        for name in list(sys.modules)
        if name.split(".")[0] == "src"
    }
    yield tmp_path
    for name in [n for n in sys.modules if n.split(".")[0] == "src"]:
        del sys.modules[name]
    sys.modules.update(saved)
    sys.path[:] = before


def bench(*args: str) -> tuple[int, str, str]:
    """Run the command with few requests.

    Args:
        *args (str): Arguments.

    Returns:
        tuple[int, str, str]: Exit code, stdout and stderr.
    """
    result = runner.invoke(cli, ["bench", *args, "-n", "4", "--warmup", "1"])
    return result.exit_code, result.stdout, result.stderr


class TestCommand:
    def test_report(self, project: Path) -> None:
        code, out, err = bench("GET /orders/1")
        assert code == 0, err
        assert "median" in out and "p95" in out and "1 queries per request" in out
        assert "no concurrency" in out
        assert "noise" in err and "noise" not in out

    def test_json_is_only_json(self, project: Path) -> None:
        code, out, _ = bench("/orders/1", "--json")
        report = json.loads(out)
        assert code == 0
        assert (report["name"], report["queries"]) == ("GET /orders/1", 1)

    def test_more_queries_fail_and_time_alone_does_not(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert bench("/orders/1", "--save", "base.json")[0] == 0
        saved = json.loads(Path("base.json").read_text())
        Path("fast.json").write_text(json.dumps({**saved, "median_ms": 0.0001}))
        assert bench("/orders/1", "--compare", "fast.json")[0] == 0
        code, _, err = bench(
            "/orders/1", "--compare", "fast.json", "--max-regression", "20%"
        )
        assert (code, "grew more than 20%" in err) == (1, True)
        monkeypatch.setenv("QUERIES", "5")
        code, out, err = bench("/orders/1", "--compare", "base.json")
        assert (code, "queries 1 -> 5" in err) == (1, True)
        assert "repeated 5x" in out and "src/server.py" in out

    def test_baseline_of_another_route_is_refused(self, project: Path) -> None:
        bench("/orders/1", "--save", "base.json")
        code, _, err = bench(
            "/me", "--compare", "base.json", "-H", "Authorization: Bearer t"
        )
        assert (code, "GET /orders/1" in err) == (2, True)

    def test_error_answer_stops(self, project: Path) -> None:
        code, _, err = bench("/me", "-H", "Authorization: Bearer no")
        assert (code, "answered 401" in err, "Bearer no" in err) == (1, True, False)
        assert bench("/me", "-H", "Authorization: Bearer t")[0] == 0

    def test_exception_of_the_route_is_not_invalid_usage(self, project: Path) -> None:
        code, _, err = bench("/boom")
        assert (code, "raised ValueError: inside the route" in err) == (1, True)

    def test_writes_need_the_flag(self, project: Path) -> None:
        Path("body.json").write_text('{"a": 1}')
        code, _, err = bench("POST /orders", "--body", "body.json")
        assert (code, "--allow-writes" in err) == (1, True)
        assert sys.modules["src.server"].writes == []
        code, _, err = bench("POST /orders", "--body", "body.json", "--allow-writes")
        assert code == 0, err
        assert len(sys.modules["src.server"].writes) == 6

    @pytest.mark.parametrize(
        "args",
        [
            ("/orders/{order_id}",),
            ("orders",),
            ("/orders/1", "--max-regression", "20%"),
            ("/orders/1", "--compare", "missing.json"),
            ("/orders/1", "--compare", "src/server.py"),
            ("/orders/1", "--compare", "x", "--max-regression", "lots"),
            ("/orders/1", "-H", "secret"),
        ],
    )
    def test_invalid_usage(self, project: Path, args: tuple[str, ...]) -> None:
        code, _, err = bench(*args)
        assert code == 2
        assert "secret" not in err

    def test_logging_is_given_back(self, project: Path) -> None:
        bench("/orders/1")
        assert logging.root.manager.disable == logging.NOTSET


class TestHelpers:
    async def test_benchmark_async_counts_calls_and_queries(self) -> None:
        engine = create_test_engine()
        calls: list[int] = []

        async def work() -> None:
            calls.append(1)
            await asyncio.sleep(0.005)
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))

        result = await benchmark_async(work, repetitions=5, warmup=2)
        await engine.dispose()
        assert len(calls) == 8
        assert result.queries == 1
        assert 5 <= result.median_ms <= result.p95_ms
        assert result.name.endswith("work")

    async def test_sync_callable_is_refused(self) -> None:
        with pytest.raises(TypeError, match="awaitable"):
            await benchmark_async(lambda: 1)  # type: ignore[arg-type,return-value]

    async def test_route_refuses_writes(self) -> None:
        with pytest.raises(RouteBenchmarkError, match="221 times"):
            await benchmark_route(FastAPI(), "DELETE /x")

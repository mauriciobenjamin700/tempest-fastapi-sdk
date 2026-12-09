"""Behaviour of ``LifespanDependencyMixin`` on FastAPI's lifespan dependencies.

Each test pins one property the docstrings and ``docs/recipes/lifespan-dependencies.md``
state about ``Depends(..., scope="lifespan")`` on FastAPI 0.166.0: dedup of
bound methods, ordering against ``lifespan=``, ``include_router``, mounted
sub-apps, startup failure and ``TestClient`` without ``with``.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

import pytest
import uvicorn
from fastapi import APIRouter, FastAPI
from fastapi.exceptions import DependencyScopeError
from fastapi.testclient import TestClient
from uvicorn.lifespan.on import LifespanOn

from tempest_fastapi_sdk.core import LifespanDependencyMixin


class ResourceUnavailableError(Exception):
    """Raised by :class:`FakeManager` when told to fail on connect."""


class FakeManager(LifespanDependencyMixin[str]):
    """A manager whose ``lifespan()`` records every open and close."""

    def __init__(self, name: str, log: list[str], *, fail: bool = False) -> None:
        """Store the name, the shared log and whether connect fails.

        Args:
            name (str): The value the lifespan yields.
            log (list[str]): Where opens and closes are appended.
            fail (bool): Raise on connect instead of opening.
        """
        self.name: str = name
        self.log: list[str] = log
        self.fail: bool = fail

    @asynccontextmanager
    async def lifespan(self) -> AsyncIterator[str]:
        """Open, yield the name, close.

        Yields:
            str: The manager's name.

        Raises:
            ResourceUnavailableError: When built with ``fail=True``.
        """
        if self.fail:
            self.log.append(f"fail {self.name}")
            raise ResourceUnavailableError(f"cannot open {self.name}")
        self.log.append(f"open {self.name}")
        try:
            yield self.name
        finally:
            self.log.append(f"close {self.name}")


class TestLifespanDependency:
    """The property opens the resource once per application lifespan."""

    def test_two_routes_share_one_open(self) -> None:
        """Two reads of the property on two routes open the resource once."""
        log: list[str] = []
        manager = FakeManager("db", log)
        app = FastAPI()

        @app.get("/a")
        async def a(value: Annotated[str, manager.lifespan_dependency]) -> str:
            return value

        @app.get("/b")
        async def b(value: Annotated[str, manager.lifespan_dependency]) -> str:
            return value

        with TestClient(app) as client:
            assert client.get("/a").json() == "db"
            assert client.get("/b").json() == "db"
            assert client.get("/a").json() == "db"
            assert log == ["open db"]
        assert log == ["open db", "close db"]

    def test_app_dependency_and_route_alias_share_one_open(self) -> None:
        """``FastAPI(dependencies=...)`` plus an alias on a route opens once."""
        log: list[str] = []
        manager = FakeManager("db", log)
        resource = Annotated[str, manager.lifespan_dependency]
        app = FastAPI(dependencies=[manager.lifespan_dependency])

        @app.get("/a")
        async def a(value: resource) -> str:
            return value

        with TestClient(app) as client:
            assert client.get("/a").json() == "db"
        assert log == ["open db", "close db"]

    def test_app_dependency_opens_without_any_route(self) -> None:
        """An app-wide lifespan dependency opens even when no route uses it."""
        log: list[str] = []
        manager = FakeManager("db", log)
        app = FastAPI(dependencies=[manager.lifespan_dependency])
        with TestClient(app):
            assert log == ["open db"]
        assert log == ["open db", "close db"]

    def test_several_open_in_order_and_close_in_reverse(self) -> None:
        """Declaration order opens; shutdown closes in reverse."""
        log: list[str] = []
        first = FakeManager("db", log)
        second = FakeManager("redis", log)
        app = FastAPI(
            dependencies=[first.lifespan_dependency, second.lifespan_dependency],
        )
        with TestClient(app):
            pass
        assert log == ["open db", "open redis", "close redis", "close db"]

    def test_app_lifespan_runs_inside_lifespan_dependencies(self) -> None:
        """``lifespan=`` enters after the dependencies open and exits before."""
        log: list[str] = []
        manager = FakeManager("db", log)

        @asynccontextmanager
        async def lifespan(_: FastAPI) -> AsyncIterator[None]:
            log.append("app lifespan enter")
            yield
            log.append("app lifespan exit")

        app = FastAPI(lifespan=lifespan, dependencies=[manager.lifespan_dependency])
        with TestClient(app):
            log.append("serving")
        assert log == [
            "open db",
            "app lifespan enter",
            "serving",
            "app lifespan exit",
            "close db",
        ]

    def test_included_router_route_is_served(self) -> None:
        """A route reached through ``include_router`` gets the resource."""
        log: list[str] = []
        manager = FakeManager("db", log)
        router = APIRouter()

        @router.get("/x")
        async def x(value: Annotated[str, manager.lifespan_dependency]) -> str:
            return value

        app = FastAPI()
        app.include_router(router, prefix="/api")
        with TestClient(app) as client:
            assert client.get("/api/x").json() == "db"
        assert log == ["open db", "close db"]

    def test_mounted_sub_app_route_is_not_initialized(self) -> None:
        """A mounted sub-app's lifespan never runs, so its route fails.

        Declaring the same dependency on the parent does not help: the
        parent's cache is keyed to the parent application.
        """
        log: list[str] = []
        manager = FakeManager("db", log)
        sub = FastAPI()

        @sub.get("/x")
        async def x(value: Annotated[str, manager.lifespan_dependency]) -> str:
            return value

        app = FastAPI(dependencies=[manager.lifespan_dependency])
        app.mount("/sub", sub)
        with TestClient(app) as client, pytest.raises(DependencyScopeError):
            client.get("/sub/x")

    def test_testclient_without_with_raises_scope_error(self) -> None:
        """Without ``with`` the lifespan never runs and the request fails."""
        log: list[str] = []
        manager = FakeManager("db", log)
        app = FastAPI()

        @app.get("/x")
        async def x(value: Annotated[str, manager.lifespan_dependency]) -> str:
            return value

        client = TestClient(app)
        with pytest.raises(DependencyScopeError, match="was not initialized"):
            client.get("/x")
        assert log == []


class TestStartupFailure:
    """A resource that fails to open stops the application from starting."""

    def test_error_propagates_and_opened_resources_close(self) -> None:
        """The second resource fails; the first is closed; the error surfaces."""
        log: list[str] = []
        good = FakeManager("db", log)
        bad = FakeManager("redis", log, fail=True)
        app = FastAPI(dependencies=[good.lifespan_dependency, bad.lifespan_dependency])
        with (
            pytest.raises(ResourceUnavailableError, match="cannot open redis"),
            TestClient(app),
        ):
            pass
        assert log == ["open db", "fail redis", "close db"]

    async def test_uvicorn_reports_startup_failed(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """uvicorn logs the exception and ``Application startup failed``.

        ``log_config=None`` keeps uvicorn from installing its own
        non-propagating handlers, so ``caplog`` sees the records.
        """
        log: list[str] = []
        bad = FakeManager("db", log, fail=True)
        app = FastAPI(dependencies=[bad.lifespan_dependency])
        uvicorn_logger = logging.getLogger("uvicorn.error")
        uvicorn_logger.addHandler(caplog.handler)
        try:
            lifespan = LifespanOn(uvicorn.Config(app, lifespan="on", log_config=None))
            await lifespan.startup()
        finally:
            uvicorn_logger.removeHandler(caplog.handler)
        assert lifespan.should_exit is True
        assert "Application startup failed. Exiting." in caplog.text
        assert "cannot open db" in caplog.text


class TestMixinContract:
    """The mixin's own guarantees."""

    def test_property_builds_a_lifespan_depends(self) -> None:
        """The marker carries ``scope="lifespan"`` and the cache stays on."""
        dependency = FakeManager("db", []).lifespan_dependency
        assert dependency.scope == "lifespan"
        assert dependency.use_cache is True

    def test_bound_method_reads_compare_equal(self) -> None:
        """Two reads wrap equal callables, which is what FastAPI dedups on."""
        manager = FakeManager("db", [])
        assert (
            manager.lifespan_dependency.dependency
            == manager.lifespan_dependency.dependency
        )

    def test_missing_lifespan_raises(self) -> None:
        """A subclass that never implements ``lifespan()`` fails at startup."""

        class Incomplete(LifespanDependencyMixin[str]):
            """Forgot to implement ``lifespan``."""

        app = FastAPI(dependencies=[Incomplete().lifespan_dependency])
        with pytest.raises(NotImplementedError, match="Incomplete"), TestClient(app):
            pass

"""Every refusal of the bridge answers with the SDK's status and ``code``.

The bridge lives in ``tempest-hostbridge`` and raises framework-free classes
(#1240). Unregistered, each one would reach FastAPI as a plain exception and
turn into a ``500``, so the routes are driven end to end here.

No test here starts a process: :func:`spawn` replaces
``asyncio.create_subprocess_exec`` for all of them. The power routes run
``shutdown.exe`` from ``PATH``, whatever ``powershell_binary`` and
``cmd_binary`` say, and under WSL that is the real Windows one.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient, MockTransport, Request, Response
from tempest_hostbridge import exceptions as core

from tempest_fastapi_sdk.api.handlers import register_exception_handlers
from tempest_fastapi_sdk.exceptions import AppException
from tempest_fastapi_sdk.hostbridge import (
    HostBridge,
    HostBridgeConfig,
    HostBridgeRemoteError,
    HostBridgeUnauthorizedError,
    HostCommandError,
    HostCommandTimeoutError,
    HostFileDecodeError,
    HostFileNotFoundError,
    HostFileTooLargeError,
    HostUnavailableError,
    InvalidHostPathError,
    RemoteHostBridge,
    make_hostbridge_router,
)
from tests.hostbridge.conftest import fake_process

CLASSES: list[tuple[type[AppException], int, str]] = [
    (InvalidHostPathError, 400, "HOST_INVALID_PATH"),
    (HostFileNotFoundError, 404, "HOST_FILE_NOT_FOUND"),
    (HostFileTooLargeError, 413, "HOST_FILE_TOO_LARGE"),
    (HostFileDecodeError, 400, "HOST_FILE_DECODE_FAILED"),
    (HostCommandError, 500, "HOST_COMMAND_FAILED"),
    (HostCommandTimeoutError, 504, "HOST_COMMAND_TIMEOUT"),
    (HostUnavailableError, 503, "HOST_UNAVAILABLE"),
    (HostBridgeUnauthorizedError, 503, "HOST_BRIDGE_UNAUTHORIZED"),
    (HostBridgeRemoteError, 502, "HOST_BRIDGE_REMOTE_ERROR"),
]
"""Each SDK exception with the status and the ``code`` it always had."""


def _allow_all() -> None:
    """Stand in for a service's real auth dependency."""


def _client(bridge: HostBridge, *, destructive: bool = True) -> AsyncClient:
    """Serve a bridge the way a service does.

    Args:
        bridge (HostBridge): The bridge behind the routes.
        destructive (bool): Whether the write side is mounted.

    Returns:
        AsyncClient: A client that gets a ``500`` answer instead of the raise.
    """
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(
        make_hostbridge_router(
            bridge, dependencies=[Depends(_allow_all)], destructive=destructive
        )
    )
    return AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test/system",
    )


@pytest.fixture(autouse=True)
def spawn(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Replace process creation in every test of this module.

    Args:
        monkeypatch (pytest.MonkeyPatch): Puts the original back.

    Returns:
        AsyncMock: The stand-in, which reports every executable as missing
        until a test gives it a process to return.
    """
    stand_in = AsyncMock(side_effect=FileNotFoundError("no such executable"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", stand_in)
    return stand_in


class TestEachClass:
    """The class a service catches is the one the bridge raises."""

    @pytest.mark.parametrize(("sdk_class", "status_code", "code"), CLASSES)
    def test_the_core_error_is_caught_by_the_sdk_class(
        self, sdk_class: type[AppException], status_code: int, code: str
    ) -> None:
        core_class = getattr(core, sdk_class.__name__)

        with pytest.raises(sdk_class) as caught:
            raise core.make_host_error(
                core_class,
                details={"reason": "x"},
                message_key="SOME_KEY",
                message_params={"path": "/srv"},
            )

        error = caught.value
        assert type(error) is sdk_class
        assert isinstance(error, core_class)
        assert (error.status_code, error.code) == (status_code, code)
        assert error.details == {"reason": "x"}
        assert (error.message_key, error.message_params) == (
            "SOME_KEY",
            {"path": "/srv"},
        )

    def test_a_refused_token_is_still_an_unavailable_host(self) -> None:
        with pytest.raises(HostUnavailableError):
            raise core.make_host_error(core.HostBridgeUnauthorizedError)

    @pytest.mark.parametrize(("sdk_class", "status_code", "code"), CLASSES)
    def test_a_service_builds_it_without_arguments(
        self, sdk_class: type[AppException], status_code: int, code: str
    ) -> None:
        error = sdk_class()

        assert (error.status_code, error.code) == (status_code, code)
        assert error.message == sdk_class.message


OUTSIDE: str = "/etc/hostname"
"""A path no test configuration allows."""

FILE_REFUSALS: list[tuple[str, str, dict[str, Any], int, str]] = [
    ("GET", "/files", {"params": {"path": OUTSIDE}}, 400, "HOST_INVALID_PATH"),
    ("GET", "/files/list", {"params": {"path": OUTSIDE}}, 400, "HOST_INVALID_PATH"),
    ("GET", "/files/pdf", {"params": {"path": OUTSIDE}}, 400, "HOST_INVALID_PATH"),
    ("DELETE", "/files", {"params": {"path": OUTSIDE}}, 400, "HOST_INVALID_PATH"),
    (
        "POST",
        "/files",
        {"json": {"path": OUTSIDE, "content": "x"}},
        400,
        "HOST_INVALID_PATH",
    ),
    ("GET", "/files", {"params": {"path": "{base}/no"}}, 404, "HOST_FILE_NOT_FOUND"),
    (
        "GET",
        "/files/list",
        {"params": {"path": "{base}/no"}},
        404,
        "HOST_FILE_NOT_FOUND",
    ),
    (
        "GET",
        "/files/pdf",
        {"params": {"path": "{base}/no"}},
        404,
        "HOST_FILE_NOT_FOUND",
    ),
    ("DELETE", "/files", {"params": {"path": "{base}/no"}}, 404, "HOST_FILE_NOT_FOUND"),
    ("GET", "/files", {"params": {"path": "{base}/big"}}, 413, "HOST_FILE_TOO_LARGE"),
    (
        "GET",
        "/files",
        {"params": {"path": "{base}/binary"}},
        400,
        "HOST_FILE_DECODE_FAILED",
    ),
]
"""Method, route, request, and the refusal: one per file route and reason."""

COMMAND_ROUTES: list[tuple[str, str, dict[str, Any]]] = [
    ("GET", "/info", {}),
    ("POST", "/files/pick", {"json": {}}),
    ("POST", "/shutdown", {"json": {}}),
    ("POST", "/restart", {"json": {}}),
    ("POST", "/abort", {}),
    ("POST", "/lock", {}),
    ("POST", "/logoff", {}),
]
"""Every route that starts a process of its own, ``/exec`` aside."""


POWER_BINARIES: tuple[str, ...] = ("shutdown.exe", "rundll32.exe")
"""What the power routes run by name, whatever the config says."""


@pytest.mark.parametrize("binary", [*POWER_BINARIES, "powershell.exe", "cmd.exe"])
def test_the_real_host_is_out_of_reach(binary: str) -> None:
    """``no_real_host`` holds: a test that forgot ``spawn`` finds no binary."""
    assert shutil.which(binary) is None


class TestEachRoute:
    """Status and ``code`` of a refusal, over HTTP."""

    @pytest.mark.parametrize(
        ("method", "route", "request_kwargs", "status_code", "code"), FILE_REFUSALS
    )
    async def test_a_file_route(
        self,
        tmp_path: Path,
        method: str,
        route: str,
        request_kwargs: dict[str, Any],
        status_code: int,
        code: str,
    ) -> None:
        (tmp_path / "big").write_text("x" * 65, encoding="utf-8")
        (tmp_path / "binary").write_bytes(b"\xff\xfe\x80")
        bridge = HostBridge(
            HostBridgeConfig(
                allowed_base_paths=(str(tmp_path),), max_file_read_bytes=64
            )
        )
        filled = {
            kind: {
                name: value.replace("{base}", str(tmp_path))
                for name, value in values.items()
            }
            for kind, values in request_kwargs.items()
        }

        async with _client(bridge) as client:
            response = await client.request(method, route, **filled)

        assert (response.status_code, response.json()["code"]) == (status_code, code)

    @pytest.mark.parametrize(("method", "route", "request_kwargs"), COMMAND_ROUTES)
    async def test_a_command_route_without_the_binary(
        self, spawn: AsyncMock, method: str, route: str, request_kwargs: dict[str, Any]
    ) -> None:
        async with _client(HostBridge()) as client:
            response = await client.request(method, route, **request_kwargs)

        spawn.assert_awaited_once()
        assert (response.status_code, response.json()["code"]) == (
            503,
            "HOST_UNAVAILABLE",
        )

    @pytest.mark.parametrize(("method", "route", "request_kwargs"), COMMAND_ROUTES)
    async def test_a_command_route_that_fails(
        self, spawn: AsyncMock, method: str, route: str, request_kwargs: dict[str, Any]
    ) -> None:
        spawn.side_effect = None
        spawn.return_value = fake_process(3)

        async with _client(HostBridge()) as client:
            response = await client.request(method, route, **request_kwargs)

        spawn.assert_awaited_once()
        assert (response.status_code, response.json()["code"]) == (
            500,
            "HOST_COMMAND_FAILED",
        )

    async def test_exec_past_its_timeout(self, spawn: AsyncMock) -> None:
        spawn.side_effect = None
        spawn.return_value = fake_process(times_out=True)

        async with _client(HostBridge()) as client:
            response = await client.post(
                "/exec", json={"command": "x", "shell": "powershell", "timeout": 1}
            )

        spawn.assert_awaited_once()
        assert (response.status_code, response.json()["code"]) == (
            504,
            "HOST_COMMAND_TIMEOUT",
        )

    @pytest.mark.parametrize(
        ("method", "route", "status_code"),
        [("DELETE", "/files", 405), ("POST", "/files", 405), ("POST", "/exec", 404)],
    )
    async def test_the_write_side_of_a_read_only_router(
        self, method: str, route: str, status_code: int
    ) -> None:
        """``GET /files`` exists, so its other methods are ``405``, not ``404``."""
        async with _client(HostBridge(), destructive=False) as client:
            response = await client.request(method, route)

        assert response.status_code == status_code


class TestRemote:
    """What the agent answers becomes the SDK class on this side."""

    @pytest.mark.parametrize(("sdk_class", "status_code", "code"), CLASSES)
    async def test_an_agent_failure(
        self, sdk_class: type[AppException], status_code: int, code: str
    ) -> None:
        def answer(request: Request) -> Response:
            if sdk_class is HostBridgeUnauthorizedError:
                return Response(401, json={"code": "UNAUTHORIZED"})
            if sdk_class is HostBridgeRemoteError:
                return Response(500, json={"code": "SOMETHING_ELSE"})
            return Response(status_code, json={"code": code, "detail": "agent says"})

        async with RemoteHostBridge(
            base_url="http://agent",
            token="t" * 32,
            transport=MockTransport(answer),
        ) as bridge:
            with pytest.raises(sdk_class) as caught:
                await bridge.host_info()

        assert type(caught.value) is sdk_class
        assert (caught.value.status_code, caught.value.code) == (status_code, code)

    async def test_an_agent_that_is_down(self) -> None:
        def refuse(request: Request) -> Response:
            raise httpx.ConnectError("refused")

        async with RemoteHostBridge(
            base_url="http://agent",
            token="t" * 32,
            transport=MockTransport(refuse),
        ) as bridge:
            with pytest.raises(HostUnavailableError):
                await bridge.host_info()

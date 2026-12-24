"""``tempest hostbridge serve`` refuses to front a shell without a real token."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from tempest_fastapi_sdk.cli.main import app

runner: CliRunner = CliRunner()

TOKEN: str = "c" * 40
"""A token long enough for the agent."""

HOST_ENV: tuple[str, ...] = (
    "HOST_BRIDGE_TOKEN",
    "HOST_BRIDGE_URL",
    "HOST_BRIDGE_BIND",
    "HOST_BRIDGE_PORT",
    "HOST_BRIDGE_DESTRUCTIVE",
    "HOST_ALLOWED_BASE_PATHS",
    "HOST_COMMAND_TIMEOUT",
)
"""Variables a developer's shell could leak into these tests."""


class RecordedServer:
    """Stand-in for ``run_server`` that keeps what it was given.

    Attributes:
        calls (list[tuple[FastAPI, dict[str, object]]]): App and keyword
            arguments of each call.
    """

    def __init__(self) -> None:
        """Start with no calls."""
        self.calls: list[tuple[FastAPI, dict[str, object]]] = []

    def __call__(self, target: FastAPI, **kwargs: object) -> None:
        """Record a call instead of booting uvicorn.

        Args:
            target (FastAPI): The app.
            **kwargs (object): ``host``, ``port``, ``reload``.
        """
        self.calls.append((target, kwargs))


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> RecordedServer:
    """Isolate the command from the shell and from uvicorn.

    Args:
        monkeypatch (pytest.MonkeyPatch): pytest's patcher.
        tmp_path (Path): An empty working directory, so no ``.env`` loads.

    Returns:
        RecordedServer: The recorder ``run_server`` was replaced with.
    """
    for name in HOST_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    recorded = RecordedServer()
    monkeypatch.setattr("tempest_fastapi_sdk.api.server.run_server", recorded)
    return recorded


def serves(target: FastAPI, method: str, path: str) -> bool:
    """Whether an app has a route at ``path``, probed without a token.

    A mounted route runs its auth dependency and answers ``401``; a path
    the app does not serve answers ``404`` before any dependency runs.

    Args:
        target (FastAPI): The app.
        method (str): HTTP method.
        path (str): Route path.

    Returns:
        bool: ``True`` when the route exists.
    """
    with TestClient(target) as client:
        return client.request(method, path).status_code != 404


class TestTokenIsRequired:
    """The command exits 2 before binding anything."""

    def test_no_token_exits_2(self, server: RecordedServer) -> None:
        """Nothing in the flag or the environment: refused."""
        result = runner.invoke(app, ["hostbridge", "serve"])
        assert result.exit_code == 2
        assert "requires a token" in result.output
        assert server.calls == []

    def test_a_short_token_exits_2(
        self, server: RecordedServer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``changeme`` is not a secret."""
        monkeypatch.setenv("HOST_BRIDGE_TOKEN", "changeme")
        result = runner.invoke(app, ["hostbridge", "serve"])
        assert result.exit_code == 2
        assert "at least 32 characters" in result.output
        assert server.calls == []

    def test_settings_that_do_not_load_exit_2(
        self, server: RecordedServer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A malformed ``HOST_*`` value is named, not a traceback."""
        monkeypatch.setenv("HOST_COMMAND_TIMEOUT", "soon")
        result = runner.invoke(app, ["hostbridge", "serve", "--token", TOKEN])
        assert result.exit_code == 2
        assert "HOST_* settings do not load" in result.output
        assert server.calls == []

    @pytest.mark.parametrize("source", ["flag", "environment"])
    def test_an_empty_allowed_path_exits_2(
        self, server: RecordedServer, monkeypatch: pytest.MonkeyPatch, source: str
    ) -> None:
        """``--allow "$DIR"`` with ``DIR`` unset is not the current directory."""
        flags: list[str] = []
        if source == "flag":
            flags = ["--allow", ""]
        else:
            monkeypatch.setenv("HOST_ALLOWED_BASE_PATHS", '[""]')
        result = runner.invoke(app, ["hostbridge", "serve", "--token", TOKEN, *flags])
        assert result.exit_code == 2
        assert "empty entry" in result.output
        assert server.calls == []


class TestServes:
    """With a token, the agent app is handed to uvicorn."""

    def test_defaults_are_loopback_and_read_only(
        self, server: RecordedServer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The token comes from the environment; nothing destructive is mounted."""
        monkeypatch.setenv("HOST_BRIDGE_TOKEN", TOKEN)
        result = runner.invoke(app, ["hostbridge", "serve"])
        assert result.exit_code == 0, result.output
        [(target, kwargs)] = server.calls
        assert kwargs == {"host": "127.0.0.1", "port": 8765, "reload": False}
        assert serves(target, "GET", "/system/info")
        assert not serves(target, "POST", "/system/exec")
        assert "no allowed base path" in result.output

    def test_flags_override_the_environment(
        self, server: RecordedServer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Bind, port, paths, binaries and the write side all come from flags."""
        monkeypatch.setenv("HOST_ALLOWED_BASE_PATHS", '["/mnt/d"]')
        result = runner.invoke(
            app,
            [
                "hostbridge",
                "serve",
                "--token",
                TOKEN,
                "--host",
                "0.0.0.0",
                "--port",
                "9911",
                "--allow",
                "/mnt/c/a",
                "--allow",
                "/mnt/c/b",
                "--destructive",
                "--powershell",
                "pwsh",
                "--cmd",
                "cmd2.exe",
                "--command-timeout",
                "77",
                "--locale",
                "en-US",
            ],
        )
        assert result.exit_code == 0, result.output
        [(target, kwargs)] = server.calls
        assert kwargs == {"host": "0.0.0.0", "port": 9911, "reload": False}
        assert serves(target, "POST", "/system/exec")
        assert "2 allowed base path(s)" in result.output
        assert "bound to every interface" in result.output

    def test_the_environment_configures_the_bridge(
        self, server: RecordedServer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``HOST_BRIDGE_*`` variables stand in for every flag."""
        monkeypatch.setenv("HOST_BRIDGE_TOKEN", TOKEN)
        monkeypatch.setenv("HOST_BRIDGE_BIND", "172.17.0.1")
        monkeypatch.setenv("HOST_BRIDGE_PORT", "8800")
        monkeypatch.setenv("HOST_BRIDGE_DESTRUCTIVE", "true")
        monkeypatch.setenv("HOST_ALLOWED_BASE_PATHS", '["/mnt/d"]')
        result = runner.invoke(app, ["hostbridge", "serve"])
        assert result.exit_code == 0, result.output
        [(target, kwargs)] = server.calls
        assert kwargs == {"host": "172.17.0.1", "port": 8800, "reload": False}
        assert serves(target, "POST", "/system/exec")
        assert "1 allowed base path(s)" in result.output


class TestUvicornIsNamed:
    """The SDK does not install uvicorn, so its absence is a hint, not a trace."""

    def test_a_missing_uvicorn_exits_2_with_the_install_line(
        self, server: RecordedServer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The install line names the extra and ``--with uvicorn``."""
        import importlib.util

        real = importlib.util.find_spec
        monkeypatch.setattr(
            importlib.util,
            "find_spec",
            lambda name, *args: None if name == "uvicorn" else real(name, *args),
        )
        monkeypatch.setenv("HOST_BRIDGE_TOKEN", TOKEN)
        result = runner.invoke(app, ["hostbridge", "serve"])
        assert result.exit_code == 2
        assert "--with uvicorn" in result.output
        assert server.calls == []

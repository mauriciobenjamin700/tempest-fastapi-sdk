"""``HOST_BRIDGE_URL`` decides which bridge a service holds."""

from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from tempest_fastapi_sdk.hostbridge import (
    HostBridge,
    RemoteHostBridge,
    hostbridge_from_settings,
)
from tempest_fastapi_sdk.settings import HostBridgeSettings

TOKEN: str = "s" * 40
"""A token long enough for the agent."""


class TestSettings:
    """The agent URL and its token are configured together or not at all."""

    def test_defaults_act_on_this_machine(self) -> None:
        """No URL, no token: the in-process bridge."""
        settings = HostBridgeSettings(_env_file=None)
        assert settings.HOST_BRIDGE_URL == ""
        assert settings.HOST_BRIDGE_TOKEN.get_secret_value() == ""

    def test_a_url_without_a_token_is_refused(self) -> None:
        """Every call would be refused, so the boot says so."""
        with pytest.raises(ValidationError, match="HOST_BRIDGE_TOKEN is empty"):
            HostBridgeSettings(_env_file=None, HOST_BRIDGE_URL="http://agent:8765")

    def test_the_token_never_prints(self) -> None:
        """``SecretStr`` keeps it out of a logged settings object."""
        settings = HostBridgeSettings(
            _env_file=None,
            HOST_BRIDGE_URL="http://agent:8765",
            HOST_BRIDGE_TOKEN=SecretStr(TOKEN),
        )
        assert TOKEN not in repr(settings)

    def test_remote_kwargs(self) -> None:
        """The command timeout travels so the HTTP timeout can cover it."""
        settings = HostBridgeSettings(
            _env_file=None,
            HOST_BRIDGE_URL="http://agent:8765",
            HOST_BRIDGE_TOKEN=SecretStr(TOKEN),
            HOST_COMMAND_TIMEOUT=90,
        )
        assert settings.remote_hostbridge_kwargs() == {
            "base_url": "http://agent:8765",
            "token": TOKEN,
            "default_command_timeout": 90,
        }


class TestFactory:
    """The same service code runs on the host and inside a container."""

    async def test_no_url_builds_the_local_bridge(self) -> None:
        """The ``HOST_*`` fields reach its config."""
        bridge = hostbridge_from_settings(
            HostBridgeSettings(_env_file=None, HOST_ALLOWED_BASE_PATHS=["/mnt/c"])
        )
        assert isinstance(bridge, HostBridge)
        assert bridge.config.allowed_base_paths == ("/mnt/c",)
        await bridge.aclose()

    async def test_a_url_builds_the_remote_bridge(self) -> None:
        """The URL and the command timeout reach it."""
        bridge = hostbridge_from_settings(
            HostBridgeSettings(
                _env_file=None,
                HOST_BRIDGE_URL="http://host.docker.internal:8765/",
                HOST_BRIDGE_TOKEN=SecretStr(TOKEN),
                HOST_COMMAND_TIMEOUT=45,
            )
        )
        assert isinstance(bridge, RemoteHostBridge)
        assert bridge.base_url == "http://host.docker.internal:8765"
        assert bridge.default_command_timeout == 45
        await bridge.aclose()

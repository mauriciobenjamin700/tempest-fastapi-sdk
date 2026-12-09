"""Host bridge settings mixin."""

from __future__ import annotations

from typing import Self

from pydantic import Field, SecretStr, model_validator

from tempest_fastapi_sdk.settings.base import BaseAppSettings
from tempest_fastapi_sdk.settings.kwargs import (
    HostBridgeKwargs,
    RemoteHostBridgeKwargs,
)


class HostBridgeSettings(BaseAppSettings):
    """Host control configuration, consumed by ``HostBridge``.

    Compose it into a service's settings and splat
    :meth:`hostbridge_kwargs` into
    :class:`~tempest_fastapi_sdk.hostbridge.HostBridgeConfig`.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    ``HOST_ALLOWED_BASE_PATHS`` has no permissive default on purpose. The
    surface it guards reads the host's disk and, with the write side
    enabled, runs commands as the host user — a bridge that allows
    everything because nobody configured it is the failure worth designing
    against. Empty denies every path.

    Attributes:
        HOST_ALLOWED_BASE_PATHS (list[str]): Directories the file surface may
            reach. Default: ``[]``, which denies everything.
        HOST_POWERSHELL_BINARY (str): PowerShell executable.
            Default: ``"powershell.exe"``.
        HOST_CMD_BINARY (str): ``cmd`` executable. Default: ``"cmd.exe"``.
        HOST_COMMAND_TIMEOUT (int): Seconds a command may run when the caller
            names no timeout. Default: ``30``.
        HOST_MAX_FILE_READ_BYTES (int): Ceiling for a single read.
            Default: ``10485760`` (10 MiB).
        HOST_BRIDGE_URL (str): Origin of a host agent
            (``tempest hostbridge serve``) to forward every call to.
            Default: ``""`` — act on this machine instead.
        HOST_BRIDGE_TOKEN (SecretStr): Shared secret the agent checks. The
            agent reads the same variable, so one value configures both
            sides. Required when ``HOST_BRIDGE_URL`` is set.
    """

    HOST_ALLOWED_BASE_PATHS: list[str] = Field(
        default_factory=list,
        title="Allowed base paths",
        description=(
            "Directories the host file surface may reach. A resolved path "
            "outside every one of them is refused. Empty denies everything."
        ),
        examples=[[], ["/mnt/c/Users/me/Documents"], ["/mnt/c", "/mnt/d"]],
    )
    HOST_POWERSHELL_BINARY: str = Field(
        default="powershell.exe",
        title="PowerShell binary",
        description=(
            "Executable used for PowerShell commands. ``powershell.exe`` "
            "reaches the Windows host from WSL; ``pwsh`` is PowerShell Core."
        ),
        examples=["powershell.exe", "pwsh"],
    )
    HOST_CMD_BINARY: str = Field(
        default="cmd.exe",
        title="cmd binary",
        description="Executable used for ``cmd`` commands.",
        examples=["cmd.exe"],
    )
    HOST_COMMAND_TIMEOUT: int = Field(
        default=30,
        ge=1,
        title="Default command timeout",
        description=(
            "Seconds a host command may run when the caller names no "
            "timeout of its own. The process is killed when it is reached."
        ),
        examples=[30, 120],
    )
    HOST_MAX_FILE_READ_BYTES: int = Field(
        default=10 * 1024 * 1024,
        ge=1,
        title="Maximum file read size",
        description=(
            "Ceiling for a single text or PDF read, in bytes. This is a "
            "text reader — the cap is what keeps one request from pinning "
            "the process's memory."
        ),
        examples=[10 * 1024 * 1024, 1024 * 1024],
    )
    HOST_BRIDGE_URL: str = Field(
        default="",
        title="Host agent URL",
        description=(
            "Origin of the host agent (``tempest hostbridge serve``) a "
            "service inside a container forwards every host call to. Empty "
            "acts on the machine this process runs on."
        ),
        examples=["", "http://host.docker.internal:8765"],
    )
    HOST_BRIDGE_TOKEN: SecretStr = Field(
        default=SecretStr(""),
        title="Host agent token",
        description=(
            "Shared secret sent to the host agent in ``X-Token``. The agent "
            "reads the same variable. Required when ``HOST_BRIDGE_URL`` is "
            "set; held as ``SecretStr`` so it never prints."
        ),
        examples=["<output of tempest secrets generate>"],
    )

    @model_validator(mode="after")
    def _require_host_bridge_token(self) -> Self:
        """Refuse an agent URL configured without the token it needs.

        Returns:
            Self: The validated settings, unchanged.

        Raises:
            ValueError: When ``HOST_BRIDGE_URL`` is set and
                ``HOST_BRIDGE_TOKEN`` is empty — every call would answer
                ``HOST_BRIDGE_UNAUTHORIZED``, so the boot is the place to say so.
        """
        if self.HOST_BRIDGE_URL.strip() and not (
            self.HOST_BRIDGE_TOKEN.get_secret_value().strip()
        ):
            raise ValueError(
                "HOST_BRIDGE_URL is set but HOST_BRIDGE_TOKEN is empty: the "
                "host agent refuses every request without its shared secret."
            )
        return self

    def hostbridge_kwargs(self) -> HostBridgeKwargs:
        """Map these settings onto :class:`HostBridgeConfig` kwargs.

        Returns:
            HostBridgeKwargs: Keyword arguments ready to splat into
            ``HostBridgeConfig(**settings.hostbridge_kwargs())``.
        """
        return {
            "allowed_base_paths": tuple(self.HOST_ALLOWED_BASE_PATHS),
            "powershell_binary": self.HOST_POWERSHELL_BINARY,
            "cmd_binary": self.HOST_CMD_BINARY,
            "default_command_timeout": self.HOST_COMMAND_TIMEOUT,
            "max_file_read_bytes": self.HOST_MAX_FILE_READ_BYTES,
        }

    def remote_hostbridge_kwargs(self) -> RemoteHostBridgeKwargs:
        """Map these settings onto :class:`RemoteHostBridge` kwargs.

        Returns:
            RemoteHostBridgeKwargs: Keyword arguments ready to splat into
            ``RemoteHostBridge(**settings.remote_hostbridge_kwargs())``.
        """
        return {
            "base_url": self.HOST_BRIDGE_URL,
            "token": self.HOST_BRIDGE_TOKEN.get_secret_value(),
            "default_command_timeout": self.HOST_COMMAND_TIMEOUT,
        }

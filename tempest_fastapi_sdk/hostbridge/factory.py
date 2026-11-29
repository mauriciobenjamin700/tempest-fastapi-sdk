"""Pick the bridge a service's settings describe.

The same service runs on the host in development and inside a container
in a deployment. What tells the two apart is configuration, so the choice
lives here instead of in an ``if`` every service writes:

    from tempest_fastapi_sdk.hostbridge import hostbridge_from_settings

    bridge = hostbridge_from_settings(settings)
    ...
    await bridge.aclose()

``HOST_BRIDGE_URL`` set: a
:class:`~tempest_fastapi_sdk.hostbridge.RemoteHostBridge` to the agent on
the host. Empty: a :class:`~tempest_fastapi_sdk.hostbridge.HostBridge`
acting on this machine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tempest_fastapi_sdk.hostbridge.bridge import HostBridge
from tempest_fastapi_sdk.hostbridge.config import HostBridgeConfig
from tempest_fastapi_sdk.hostbridge.remote import RemoteHostBridge

if TYPE_CHECKING:
    from tempest_fastapi_sdk.settings.mixins import HostBridgeSettings


def hostbridge_from_settings(
    settings: HostBridgeSettings,
) -> HostBridge | RemoteHostBridge:
    """Build the bridge the settings describe.

    Args:
        settings (HostBridgeSettings): A service's settings composing the
            ``HostBridgeSettings`` mixin.

    Returns:
        HostBridge | RemoteHostBridge: A remote bridge when
        ``HOST_BRIDGE_URL`` is set, an in-process one otherwise. Both have
        ``aclose()``, so a lifespan closes either without asking which.
    """
    if settings.HOST_BRIDGE_URL.strip():
        return RemoteHostBridge(**settings.remote_hostbridge_kwargs())
    return HostBridge(HostBridgeConfig(**settings.hostbridge_kwargs()))


__all__: list[str] = ["hostbridge_from_settings"]

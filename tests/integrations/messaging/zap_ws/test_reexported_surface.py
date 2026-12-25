"""The zap WebSocket surface is reachable from the SDK path.

The client and the frames come from ``tempest-integrations``, whose suite
checks them against the gateway's AsyncAPI document.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT: Path = Path(__file__).resolve().parents[4]


class TestTheSurfaceIsReachable:
    """What the document declares is importable from the package."""

    def test_every_exported_name_resolves(self) -> None:
        """A name in `__all__` that does not exist is an import error later."""
        from tempest_fastapi_sdk.integrations.messaging import zap_ws

        for name in zap_ws.__all__:
            assert hasattr(zap_ws, name), name

    def test_the_client_and_both_unions_are_exported(self) -> None:
        """A consumer imports from the package, not from inside it."""
        from tempest_fastapi_sdk.integrations.messaging import zap_ws

        for name in (
            "ZapStream",
            "ZapStreamClientFrame",
            "ZapStreamServerFrame",
            "ZapStreamFrameError",
            "DEFAULT_URL",
        ):
            assert name in zap_ws.__all__, name

    def test_the_directions_match_the_gateway(self) -> None:
        """The frames the client sends are the ones the server receives.

        Pinned against the real protocol rather than a fixture: `subscribe`
        is something a consumer sends, and `ack` is something it gets back.
        Reversed, both would still type-check.
        """
        import typing

        from tempest_fastapi_sdk.integrations.messaging import zap_ws

        outbound = typing.get_args(zap_ws.ZapStreamClientFrame)
        inbound = typing.get_args(zap_ws.ZapStreamServerFrame)
        assert zap_ws.SubscribeFrame in outbound
        assert zap_ws.SubscribeFrame not in inbound
        assert zap_ws.AckFrame in inbound
        assert zap_ws.AckFrame not in outbound


def test_without_websockets_the_import_raises_module_not_found() -> None:
    """``except ModuleNotFoundError`` keeps working without the extra."""
    code = (
        "import sys\n"
        "sys.modules['websockets'] = None\n"
        "try:\n"
        "    import tempest_fastapi_sdk.integrations.messaging.zap_ws\n"
        "except ImportError as error:\n"
        "    print(type(error).__name__)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "ModuleNotFoundError"

"""The grace window of a dropped player is held and named when it fails (#1227).

The registry is ``tempest-rooms``', whose suite covers the garbage collector and
the TCP pinger. This holds that the version the SDK installs has the correction.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest

from tempest_fastapi_sdk.rooms import RoomPolicy, RoomRegistry


class QuietPeer:
    """A connection that takes everything."""

    async def send_json(self, message: dict[str, Any], /) -> None:
        """Accept a message."""

    async def send_bytes(self, data: bytes, /) -> None:
        """Accept a frame."""

    async def close(self, code: int, reason: str, /) -> None:
        """Accept the close."""


async def test_a_failure_in_the_grace_window_is_logged_with_its_label(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: object) -> None:
        raise ValueError("boom")

    monkeypatch.setattr(RoomRegistry, "_announce_removal", broken)
    registry = RoomRegistry(RoomPolicy(reconnect_grace_seconds=0.01))
    peer = QuietPeer()
    room, member = await registry.create(peer)
    with caplog.at_level(logging.ERROR, logger="tempest_common.lifecycle"):
        await registry.disconnect(room, member, peer)
        async with asyncio.timeout(3):
            while not caplog.records:
                await asyncio.sleep(0.005)
    record = caplog.records[0]
    assert record.__dict__["background_task"] == "tempest-rooms grace window"
    assert record.exc_info is not None and record.exc_info[0] is ValueError

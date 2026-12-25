"""Guard: the SDK re-exports the ``tempest-rooms`` core, it does not copy it.

Since 1.11.0 (#1239) the framework-free game rooms live in ``tempest-rooms``,
and ``tempest_fastapi_sdk.rooms.<module>`` keeps its import path as a thin
module that re-exports ``tempest_rooms.<module>``. What keeps that honest:

* every name a converted module exports **is** the ``tempest-rooms`` object
  (``is``, not ``==``): two ``RoomError`` classes would not catch each other,
  and a room created over TCP has to exist for the WebSocket endpoint;
* a converted module has the ``__all__`` of its twin and defines nothing
  under a name the twin has;
* every module of ``rooms/`` is classified: re-export, the package
  ``__init__``, or the FastAPI edge (:data:`EDGE`);
* the package serves the ``tempest-rooms`` object under every shared name.

Blind spot: the behaviour of the objects is the ``tempest-rooms`` suite's job,
and the SDK's ``tests/rooms`` runs the same scenarios through these paths.
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
from pathlib import Path
from types import ModuleType

import pytest

from tests.test_geo_reexport_guard import local_definitions, not_shared

ROOT: Path = Path(__file__).resolve().parent.parent
"""Repository root."""

SDK: str = "tempest_fastapi_sdk.rooms"
"""Import name of the SDK package whose modules have a twin."""

CORE: str = "tempest_rooms"
"""Import name of the package the core moved to."""

EDGE: frozenset[str] = frozenset({"websocket"})
"""SDK modules with no ``tempest-rooms`` twin: the FastAPI endpoint."""

EDGE_NAMES: frozenset[str] = frozenset(
    {
        "DEFAULT_GAME_ROOM_PATH",
        "UNAUTHORIZED_CLOSE_CODE",
        "WebSocketRoomPeer",
        "make_game_room_router",
        "make_jwt_room_identity_resolver",
        "peer_address",
    }
)
"""Names of the package ``__all__`` that stay defined in the SDK."""


def rooms_modules() -> set[str]:
    """List every module of ``tempest_fastapi_sdk/rooms/``.

    Returns:
        set[str]: Module names such as ``registry``, ``__init__`` left out.
    """
    folder = ROOT / "tempest_fastapi_sdk" / "rooms"
    return {path.stem for path in folder.glob("*.py")} - {"__init__"}


REEXPORTS: tuple[str, ...] = tuple(sorted(rooms_modules() - EDGE))
"""Modules that are nothing but a re-export of their ``tempest-rooms`` twin."""


def _pair(name: str) -> tuple[ModuleType, ModuleType]:
    """Import an SDK rooms module and its ``tempest-rooms`` twin.

    Args:
        name (str): Module name under ``rooms``, e.g. ``registry``.

    Returns:
        tuple[ModuleType, ModuleType]: The SDK module and the twin.
    """
    return (
        importlib.import_module(f"{SDK}.{name}"),
        importlib.import_module(f"{CORE}.{name}"),
    )


@pytest.mark.parametrize("name", REEXPORTS)
def test_a_reexport_serves_the_objects_of_its_twin(name: str) -> None:
    sdk, core = _pair(name)

    assert sdk.__all__ == core.__all__
    assert not_shared(sdk, core, sdk.__all__) == []


@pytest.mark.parametrize("name", REEXPORTS)
def test_no_local_copy_of_a_core_name(name: str) -> None:
    sdk, core = _pair(name)
    names = {item for item in vars(core) if not item.startswith("__")}

    assert local_definitions(inspect.getsource(sdk), names) == []


def test_every_module_is_classified() -> None:
    without_twin = {
        name
        for name in rooms_modules()
        if importlib.util.find_spec(f"{CORE}.{name}") is None
    }

    assert without_twin == EDGE


def test_the_package_serves_the_core_objects() -> None:
    import tempest_rooms

    import tempest_fastapi_sdk.rooms as package

    shared = sorted(set(package.__all__) - EDGE_NAMES)

    assert set(package.__all__) >= EDGE_NAMES
    assert not_shared(package, tempest_rooms, shared) == []


class TestGuardFires:
    """Each check catches the form a broken re-export would ship."""

    def test_a_local_copy_is_caught(self) -> None:
        source = (
            "from tempest_rooms.errors import RoomError as RoomError\n"
            "class RoomFullError(RoomError):\n"
            "    code = 'room_full'\n"
        )

        assert local_definitions(source, {"RoomError", "RoomFullError"}) == [
            "RoomFullError"
        ]

    def test_a_copied_object_is_caught(self) -> None:
        sdk, core = ModuleType("fake_sdk"), ModuleType("fake_rooms")
        sdk.RoomError = type("RoomError", (Exception,), {})  # type: ignore[attr-defined]
        core.RoomError = type("RoomError", (Exception,), {})  # type: ignore[attr-defined]

        assert not_shared(sdk, core, ["RoomError", "Gone"]) == [
            "RoomError: not the fake_rooms object",
            "Gone: missing from fake_rooms",
        ]

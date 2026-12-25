"""Guard: the SDK re-exports the ``tempest-hostbridge`` core, not a copy.

Since 1.11.0 (#1240) the framework-free host bridge lives in
``tempest-hostbridge``, and ``tempest_fastapi_sdk.hostbridge.<module>`` keeps
its import path as a thin module that re-exports
``tempest_hostbridge.<module>``. What keeps that honest:

* every name a converted module exports **is** the ``tempest-hostbridge``
  object (``is``, not ``==``);
* a converted module has the ``__all__`` of its twin and defines nothing
  under a name the twin has;
* every module of ``hostbridge/`` is classified: re-export, the package
  ``__init__``, the FastAPI edge (:data:`EDGE`), or ``exceptions``, whose HTTP
  classes subclass their namesakes;
* the package serves the ``tempest-hostbridge`` object under every shared
  name that is not an exception.

Blind spot: the behaviour of the objects is the ``tempest-hostbridge``
suite's job. The status and ``code`` of each refusal are in
``tests/hostbridge/test_refusal_statuses.py``.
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

SDK: str = "tempest_fastapi_sdk.hostbridge"
"""Import name of the SDK package whose modules have a twin."""

CORE: str = "tempest_hostbridge"
"""Import name of the package the core moved to."""

EDGE: frozenset[str] = frozenset({"agent", "factory", "router"})
"""SDK modules with no ``tempest-hostbridge`` twin: app, settings and routes."""

SUBCLASSED: frozenset[str] = frozenset({"exceptions"})
"""Modules whose names subclass the twin's instead of being them."""

EDGE_NAMES: frozenset[str] = frozenset(
    {
        "MIN_AGENT_TOKEN_LENGTH",
        "hostbridge_from_settings",
        "make_hostbridge_agent_app",
        "make_hostbridge_router",
        "validate_agent_token",
    }
)
"""Names of the package ``__all__`` that stay defined in the SDK."""


def hostbridge_modules() -> set[str]:
    """List every module of ``tempest_fastapi_sdk/hostbridge/``.

    Returns:
        set[str]: Module names such as ``bridge``, ``__init__`` left out.
    """
    folder = ROOT / "tempest_fastapi_sdk" / "hostbridge"
    return {path.stem for path in folder.glob("*.py")} - {"__init__"}


REEXPORTS: tuple[str, ...] = tuple(sorted(hostbridge_modules() - EDGE - SUBCLASSED))
"""Modules that are nothing but a re-export of their ``tempest-hostbridge`` twin."""


def _pair(name: str) -> tuple[ModuleType, ModuleType]:
    """Import an SDK hostbridge module and its ``tempest-hostbridge`` twin.

    Args:
        name (str): Module name under ``hostbridge``, e.g. ``bridge``.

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
        for name in hostbridge_modules()
        if importlib.util.find_spec(f"{CORE}.{name}") is None
    }

    assert without_twin == EDGE


def test_the_package_serves_the_core_objects() -> None:
    import tempest_hostbridge

    import tempest_fastapi_sdk.hostbridge as package

    subclassed = importlib.import_module(f"{SDK}.exceptions").__all__
    shared = sorted(set(package.__all__) - EDGE_NAMES - set(subclassed))

    assert set(package.__all__) >= EDGE_NAMES
    assert not_shared(package, tempest_hostbridge, shared) == []


def test_the_exceptions_subclass_their_namesakes() -> None:
    sdk, core = _pair("exceptions")

    assert set(core.__all__) - set(sdk.__all__) == {
        "HostBridgeError",
        "make_host_error",
    }
    assert all(
        issubclass(getattr(sdk, name), getattr(core, name)) for name in sdk.__all__
    )


class TestGuardFires:
    """Each check catches the form a broken re-export would ship."""

    def test_a_local_copy_is_caught(self) -> None:
        source = (
            "from tempest_hostbridge.config import (\n"
            "    HostBridgeConfig as HostBridgeConfig,\n"
            ")\n"
            "class CommandSchema(HostBridgeConfig):\n"
            "    command = ''\n"
        )

        assert local_definitions(source, {"HostBridgeConfig", "CommandSchema"}) == [
            "CommandSchema"
        ]

    def test_a_copied_object_is_caught(self) -> None:
        sdk, core = ModuleType("fake_sdk"), ModuleType("fake_core")
        sdk.HostBridgeConfig = type("HostBridgeConfig", (Exception,), {})  # type: ignore[attr-defined]
        core.HostBridgeConfig = type("HostBridgeConfig", (Exception,), {})  # type: ignore[attr-defined]

        assert not_shared(sdk, core, ["HostBridgeConfig", "Gone"]) == [
            "HostBridgeConfig: not the fake_core object",
            "Gone: missing from fake_core",
        ]

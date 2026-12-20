"""Guard: the SDK re-exports the ``tempest-geo`` core, it does not copy it.

Since 1.3.5 (#1104) the framework-free geolocation core lives in
``tempest-geo``, and ``tempest_fastapi_sdk.geo.<module>`` keeps its import
path as a thin module that re-exports ``tempest_geo.<module>``. What keeps
that honest:

* every name a converted module exports **is** the ``tempest-geo`` object
  (``is``, not ``==``). The ``lru_cache`` of the municipality, trip-intent
  and map tables, the ``RoadGraph`` cache of ``osm`` and the module tables a
  service may extend (``UF_CENTROIDS``, ``BR_CITY_NICKNAMES``...) are state:
  a copy would split it, and a test clearing one cache would leave the other
  warm;
* no converted module defines a class, function or binding under a name the
  ``tempest-geo`` module exports, so a divergent copy cannot come back next
  to the re-export;
* every module of ``geo/`` is classified: a full re-export
  (:data:`REEXPORTS`), a partial one that keeps an SDK edge next to the
  re-exported names (:data:`PARTIAL`), the lazy package ``__init__``
  (:data:`PACKAGES`), or SDK edge with no ``tempest-geo`` counterpart
  (:data:`EDGE`);
* the SDK's ``SSEBroker`` satisfies ``tempest_geo.EventPublisher``, the
  protocol ``LivePositionStore`` and ``TrafficAggregator`` take as
  ``broker``, under ``mypy --strict``.

Blind spot: a private helper the SDK re-exports outside ``__all__`` is
checked by the ``is`` test only when it is named in the module's
``from tempest_geo... import X as X`` lines, which is how every one of them
is written; behaviour of the objects is the ``tempest-geo`` suite's job.
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import importlib.util
import inspect
import subprocess
import sys
import tempfile
from pathlib import Path
from types import ModuleType

import pytest

ROOT: Path = Path(__file__).resolve().parent.parent
"""Repository root."""

SDK: str = "tempest_fastapi_sdk.geo"
"""Import name of the SDK package whose modules have a twin."""

GEO: str = "tempest_geo"
"""Import name of the package the core moved to."""

PACKAGES: frozenset[str] = frozenset({"__init__"})
"""The lazy ``geo/__init__``: its map points at SDK paths, which serve the
``tempest-geo`` objects (checked by :func:`test_the_package_serves_the_geo_objects`).
"""

PARTIAL: dict[str, frozenset[str]] = {
    "location": frozenset({"BRLocationMixin", "br_location_distribution"}),
}
"""Module → the names of its ``__all__`` that stay SDK edge (SQLAlchemy)."""

EDGE: frozenset[str] = frozenset({"db", "live_router", "traffic_router"})
"""SDK modules with no ``tempest-geo`` twin: SQLAlchemy/PostGIS and routers."""


def geo_modules() -> set[str]:
    """List every module of ``tempest_fastapi_sdk/geo/``.

    Returns:
        set[str]: Module names such as ``municipalities``, ``__init__`` too.
    """
    return {path.stem for path in (ROOT / "tempest_fastapi_sdk" / "geo").glob("*.py")}


REEXPORTS: tuple[str, ...] = tuple(
    sorted(geo_modules() - PACKAGES - set(PARTIAL) - EDGE)
)
"""Modules that are nothing but a re-export of their ``tempest-geo`` twin."""

SHARED_STATE: dict[str, tuple[str, ...]] = {
    "br": ("UF_CENTROIDS",),
    "br_map": ("br_state_outlines", "_frame", "_state_paths"),
    "estimate": ("DEFAULT_MODE_DURATION_FACTORS",),
    "municipalities": (
        "BR_CITY_NICKNAMES",
        "br_municipalities",
        "_by_code",
        "_name_index",
        "_state_names",
    ),
    "osm": ("_cache", "load_road_graph"),
    "routing": ("DEFAULT_MODE_PROFILES",),
    "trip_intent": ("_country_index", "_state_names"),
    "trip_vocabulary": ("WEEKDAYS", "MONTHS", "PERIODS", "ROMAN_ORDINALS"),
}
"""Module → the caches and mutable tables that must exist once.

The private ``lru_cache`` and ``_cache`` names are not re-exported: the SDK
module must not bind them at all (the ``tempest-geo`` function reads its own
module), or bind the same object.
"""


def reexported_names(source: str) -> list[str]:
    """Return the names a module binds by importing them from ``tempest_geo``.

    Args:
        source (str): Python source of a converted SDK module.

    Returns:
        list[str]: Every ``Y`` of a top-level ``from tempest_geo... import
        X as Y``.
    """
    names: list[str] = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(GEO):
            names.extend(alias.asname or alias.name for alias in node.names)
    return names


def exported(module: ModuleType) -> set[str]:
    """Return the names a ``tempest-geo`` module exports.

    Args:
        module (ModuleType): A ``tempest-geo`` module.

    Returns:
        set[str]: Its ``__all__``, or, for a module without one, every public
        name bound in it.
    """
    names: list[str] | None = getattr(module, "__all__", None)
    if names is not None:
        return set(names)
    return {name for name in vars(module) if not name.startswith("_")}


def not_shared(sdk: ModuleType, geo: ModuleType, names: list[str]) -> list[str]:
    """Return the ``names`` of ``sdk`` that are not the ``geo`` object.

    Args:
        sdk (ModuleType): The converted SDK module.
        geo (ModuleType): Its ``tempest-geo`` twin.
        names (list[str]): The names to compare.

    Returns:
        list[str]: ``name: reason`` per name missing from ``geo`` or bound to
        a different object; empty when all match.
    """
    problems: list[str] = []
    for name in names:
        if not hasattr(geo, name):
            problems.append(f"{name}: missing from {geo.__name__}")
        elif getattr(sdk, name) is not getattr(geo, name):
            problems.append(f"{name}: not the {geo.__name__} object")
    return problems


def local_definitions(source: str, names: set[str]) -> list[str]:
    """Return the top-level ``class``/``def``/binding of ``source`` in ``names``.

    Args:
        source (str): Python source of a converted SDK module.
        names (set[str]): Every name the ``tempest-geo`` twin exports.

    Returns:
        list[str]: The names ``source`` defines itself instead of importing.
    """
    found: list[str] = []
    for node in ast.parse(source).body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in names:
                found.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets: list[ast.expr] = (
                node.targets if isinstance(node, ast.Assign) else [node.target]
            )
            found.extend(
                target.id
                for target in targets
                if isinstance(target, ast.Name) and target.id in names
            )
    return found


def _pair(name: str) -> tuple[ModuleType, ModuleType]:
    """Import an SDK geo module and its ``tempest-geo`` twin.

    Args:
        name (str): Module name under ``geo``, e.g. ``distance``.

    Returns:
        tuple[ModuleType, ModuleType]: The SDK module and the twin.
    """
    return (
        importlib.import_module(f"{SDK}.{name}"),
        importlib.import_module(f"{GEO}.{name}"),
    )


@pytest.mark.parametrize("name", REEXPORTS)
def test_every_reexported_name_is_the_geo_object(name: str) -> None:
    sdk, geo = _pair(name)
    names = list(
        dict.fromkeys(
            [*getattr(sdk, "__all__", []), *reexported_names(inspect.getsource(sdk))]
        )
    )

    assert names, f"{name} re-exports nothing"
    assert not_shared(sdk, geo, names) == []


@pytest.mark.parametrize("name", REEXPORTS)
def test_a_full_reexport_keeps_the_geo_all(name: str) -> None:
    """Same ``__all__`` as the twin, so ``from x import *`` serves the same."""
    sdk, geo = _pair(name)

    assert getattr(sdk, "__all__", None) == getattr(geo, "__all__", None)


WITHOUT_ALL: tuple[str, ...] = ("distance", "estimate")
"""Twins that declare no ``__all__``: their public definitions are the surface."""


def defined_public(source: str) -> set[str]:
    """Return the public names a module defines (not the ones it imports).

    Args:
        source (str): Python source of a ``tempest-geo`` module.

    Returns:
        set[str]: Top-level ``class``/``def``/binding names without ``_``.
    """
    names: set[str] = set()
    for node in ast.parse(source).body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return {name for name in names if not name.startswith("_")}


@pytest.mark.parametrize("name", WITHOUT_ALL)
def test_a_module_without_all_reexports_every_public_definition(name: str) -> None:
    sdk, geo = _pair(name)

    assert getattr(geo, "__all__", None) is None
    assert set(reexported_names(inspect.getsource(sdk))) == defined_public(
        inspect.getsource(geo)
    )


@pytest.mark.parametrize("name", sorted(PARTIAL))
def test_a_partial_module_reexports_all_but_its_edge(name: str) -> None:
    sdk, geo = _pair(name)
    edge = PARTIAL[name]
    core = [item for item in sdk.__all__ if item not in edge]

    assert edge <= set(sdk.__all__)
    assert set(core) == set(geo.__all__)
    assert not_shared(sdk, geo, core) == []


@pytest.mark.parametrize("name", [*REEXPORTS, *sorted(PARTIAL)])
def test_no_local_copy_of_a_geo_name(name: str) -> None:
    sdk, geo = _pair(name)
    private = {
        item
        for item in vars(geo)
        if item.startswith("_") and not (item.startswith("__") and item.endswith("__"))
    }

    assert local_definitions(inspect.getsource(sdk), exported(geo) | private) == []


def test_every_module_is_classified() -> None:
    """A twin for every converted module; none for the edge."""
    missing_twin = [
        name
        for name in [*REEXPORTS, *PARTIAL]
        if importlib.util.find_spec(f"{GEO}.{name}") is None
    ]
    twin_in_edge = [
        name for name in EDGE if importlib.util.find_spec(f"{GEO}.{name}") is not None
    ]

    assert missing_twin == []
    assert twin_in_edge == []
    assert set(PARTIAL) | PACKAGES | EDGE <= geo_modules()


@pytest.mark.parametrize(
    ("name", "attribute"),
    [(name, attribute) for name, items in SHARED_STATE.items() for attribute in items],
)
def test_shared_state_exists_once(name: str, attribute: str) -> None:
    sdk, geo = _pair(name)

    assert hasattr(geo, attribute), f"{GEO}.{name} lost {attribute}"
    if attribute.startswith("_"):
        assert getattr(sdk, attribute, getattr(geo, attribute)) is getattr(
            geo, attribute
        )
    else:
        assert getattr(sdk, attribute) is getattr(geo, attribute)


def test_clearing_a_cache_through_the_sdk_clears_the_geo_one() -> None:
    """The ``lru_cache`` a test clears is the one ``tempest-geo`` fills."""
    import tempest_geo.municipalities as geo_municipalities

    from tempest_fastapi_sdk.geo import municipalities

    municipalities.br_municipalities()
    assert geo_municipalities.br_municipalities.cache_info().currsize == 1
    municipalities.br_municipalities.cache_clear()
    assert geo_municipalities.br_municipalities.cache_info().currsize == 0


def test_the_package_serves_the_geo_objects() -> None:
    """The lazy ``geo`` package hands out the same objects, edge included."""
    import tempest_geo

    import tempest_fastapi_sdk.geo as package

    shared = [name for name in package.__all__ if name in tempest_geo.__all__]
    edge = set(package.__all__) - set(tempest_geo.__all__)

    assert not_shared(package, tempest_geo, shared) == []
    assert edge == {
        "BRLocationMixin",
        "GeoPointMixin",
        "GeoRepositoryMixin",
        "LIVE_POSITION_INACTIVE_ERROR",
        "LivePositionPublishResponseSchema",
        "NearbyMatch",
        "PostGISRepositoryMixin",
        "RoadGraphTileSchema",
        "TRAFFIC_INVALID_BBOX_ERROR",
        "br_location_distribution",
        "haversine_distance_sql",
        "make_geo_point_model",
        "make_live_position_router",
        "make_match_quality_router",
        "make_traffic_router",
    }


def test_importing_the_package_loads_no_submodule() -> None:
    """``import tempest_fastapi_sdk.geo`` is lazy: no SQLAlchemy, no table."""
    code = (
        "import sys\n"
        "import tempest_fastapi_sdk.geo\n"
        "print(sorted(m for m in sys.modules if m.startswith("
        "('tempest_fastapi_sdk.geo.', 'tempest_geo'))))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )

    assert completed.stdout.strip() == "[]"


CONFORMANCE: str = """
from __future__ import annotations

from tempest_geo.publisher import EventPublisher

from tempest_fastapi_sdk.sse import SSEBroker

broker: EventPublisher = SSEBroker()
"""
"""The SDK broker assigned to the protocol the geo stores take as ``broker``."""

DIVERGENT_BROKER: str = """
from __future__ import annotations

from tempest_geo.publisher import EventPublisher


class RenamedBroker:
    async def publish(self, *, channel: str, data: dict[str, object]) -> None:
        return None


broker: EventPublisher = RenamedBroker()
"""
"""A broker whose ``publish`` takes keyword-only arguments: what mypy refuses."""


def _mypy_errors(source: str, tmp_path: Path, label: str) -> list[str]:
    """Run ``mypy --strict`` on ``source`` in a clean subprocess.

    A subprocess, not ``mypy.api.run``, so a ``src/`` path an earlier CLI test
    left on ``sys.path`` cannot leak into the analysis (#855).

    Args:
        source (str): The module to check.
        tmp_path (Path): Where to write it.
        label (str): Suffix of the module and cache directory names.

    Returns:
        list[str]: The ``error:`` lines mypy printed.
    """
    pytest.importorskip("mypy", reason="mypy is a dev-group dependency")
    module = tmp_path / f"geo_conformance_{label}.py"
    module.write_text(source, encoding="utf-8")
    digest: str = hashlib.sha256(str(ROOT).encode("utf-8")).hexdigest()[:12]
    cache: Path = Path(tempfile.gettempdir()) / f"tempest-mypy-{digest}-geo"
    completed: subprocess.CompletedProcess[str] = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            str(module),
            "--strict",
            "--follow-imports=silent",
            "--no-error-summary",
            "--hide-error-context",
            "--no-color-output",
            "--cache-dir",
            str(cache),
            "--python-executable",
            sys.executable,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return [line for line in completed.stdout.splitlines() if ": error:" in line]


def test_the_sse_broker_satisfies_the_event_publisher(tmp_path: Path) -> None:
    assert _mypy_errors(CONFORMANCE, tmp_path, "broker") == []


class TestGuardFires:
    """Each check catches the form a broken re-export would ship."""

    def test_a_local_copy_is_caught(self) -> None:
        source = (
            "from tempest_geo.distance import EARTH_RADIUS_KM as EARTH_RADIUS_KM\n"
            "def haversine_km(origin, destination):\n"
            "    return 0.0\n"
        )

        assert local_definitions(source, {"EARTH_RADIUS_KM", "haversine_km"}) == [
            "haversine_km"
        ]

    def test_a_copied_table_is_caught(self) -> None:
        source = "UF_CENTROIDS: dict[str, object] = {}\n_cache = {}\n"

        assert local_definitions(source, {"UF_CENTROIDS", "_cache"}) == [
            "UF_CENTROIDS",
            "_cache",
        ]

    def test_a_copied_object_is_caught(self) -> None:
        sdk = ModuleType("fake_sdk")
        geo = ModuleType("fake_geo")
        geo.haversine_km = lambda: 0.0  # type: ignore[attr-defined]
        sdk.haversine_km = lambda: 0.0  # type: ignore[attr-defined]

        assert not_shared(sdk, geo, ["haversine_km", "Gone"]) == [
            "haversine_km: not the fake_geo object",
            "Gone: missing from fake_geo",
        ]

    def test_reexported_names_reads_the_as_imports(self) -> None:
        source = (
            "from tempest_geo.cache import CachedGeocodingBackend as "
            "CachedGeocodingBackend\n"
            "from tempest_geo.cache import _GeocodeRedisClient as _GeocodeRedisClient\n"
            "from typing import Any\n"
        )

        assert reexported_names(source) == [
            "CachedGeocodingBackend",
            "_GeocodeRedisClient",
        ]

    def test_a_broker_with_other_parameter_kinds_fails_mypy(
        self, tmp_path: Path
    ) -> None:
        errors = _mypy_errors(DIVERGENT_BROKER, tmp_path, "renamed")

        assert any("EventPublisher" in line for line in errors), errors

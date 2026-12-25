"""Guard: the SDK re-exports the ``tempest-modelops`` core, it does not copy it.

Since #1238 the framework-free model-ops core lives in ``tempest-modelops``,
and ``tempest_fastapi_sdk.modelops.<module>`` keeps its import path as a thin
module that re-exports ``tempest_modelops.<module>``. What keeps that honest:

* every name a converted module imports **is** the ``tempest-modelops`` object
  (``is``, not ``==``), so an ``isinstance`` check, an enum comparison or an
  ``except UnsupportedEstimatorError`` works across both import paths;
* a converted module defines nothing of its own besides ``__all__``, so a
  divergent copy cannot come back next to the re-export;
* every module of ``modelops/`` is classified: a re-export
  (:data:`REEXPORTS`), the package ``__init__`` (:data:`PACKAGES`), the lazy
  :data:`LAZY` module, or SDK edge with no twin (:data:`EDGE`);
* the package serves the same objects as ``tempest_modelops``, plus exactly
  the names of the router, and keeps ``fuse_detect_classify`` in its
  ``__all__`` although the twin leaves it out.

Blind spot: the behaviour of the objects is the ``tempest-modelops`` suite's
job, and so is the text of their error messages.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import inspect
from pathlib import Path
from types import ModuleType

import pytest

ROOT: Path = Path(__file__).resolve().parent.parent
"""Repository root."""

SDK: str = "tempest_fastapi_sdk.modelops"
"""Import name of the SDK package whose modules have a twin."""

MODELOPS: str = "tempest_modelops"
"""Import name of the package the core moved to."""

PACKAGES: frozenset[str] = frozenset({"__init__"})
"""Checked by :func:`test_the_package_serves_the_modelops_objects`."""

LAZY: frozenset[str] = frozenset({"compose"})
"""Resolves its only name on access, because it needs ``ort-vision-sdk``."""

EDGE: frozenset[str] = frozenset({"router"})
"""SDK modules with no ``tempest-modelops`` twin: the FastAPI router."""

ROUTER_NAMES: frozenset[str] = frozenset(
    {
        "DEFAULT_MAX_PREDICT_ROWS",
        "PredictRequestSchema",
        "PredictResponseSchema",
        "RegistryModelSource",
        "make_prediction_router",
    }
)
"""The names of ``modelops.__all__`` that stay in the SDK."""


def modelops_modules() -> set[str]:
    """List every module of ``tempest_fastapi_sdk/modelops/``.

    Returns:
        set[str]: Module names such as ``bench``, ``__init__`` too.
    """
    folder: Path = ROOT / "tempest_fastapi_sdk" / "modelops"
    return {path.stem for path in folder.glob("*.py")}


REEXPORTS: tuple[str, ...] = tuple(sorted(modelops_modules() - PACKAGES - LAZY - EDGE))
"""Modules that are nothing but a re-export of their twin."""


def reexports(source: str) -> list[tuple[str, str, str]]:
    """Return what a module imports from ``tempest_modelops``.

    Args:
        source (str): Python source of a converted SDK module.

    Returns:
        list[tuple[str, str, str]]: ``(module, name, bound name)`` per
        top-level ``from tempest_modelops... import X as Y``.
    """
    return [
        (node.module or "", alias.name, alias.asname or alias.name)
        for node in ast.parse(source).body
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(MODELOPS)
        for alias in node.names
    ]


def not_shared(sdk: ModuleType, source: str) -> list[str]:
    """Return the re-exported names of ``sdk`` that are not the twin's object.

    Args:
        sdk (ModuleType): The converted SDK module.
        source (str): Its Python source.

    Returns:
        list[str]: The offending bound names; empty when all match.
    """
    return [
        bound
        for module, name, bound in reexports(source)
        if getattr(sdk, bound, None)
        is not getattr(importlib.import_module(module), name)
    ]


def local_definitions(source: str) -> list[str]:
    """Return what a module defines itself, other than ``__all__``.

    Args:
        source (str): Python source of a converted SDK module.

    Returns:
        list[str]: Names of the top-level classes, functions and bindings.
    """
    found: list[str] = []
    for node in ast.parse(source).body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            found.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets: list[ast.expr] = (
                node.targets if isinstance(node, ast.Assign) else [node.target]
            )
            found.extend(t.id for t in targets if isinstance(t, ast.Name))
    return [name for name in found if name != "__all__"]


@pytest.mark.parametrize("name", REEXPORTS)
def test_every_reexported_name_is_the_modelops_object(name: str) -> None:
    sdk = importlib.import_module(f"{SDK}.{name}")
    source = inspect.getsource(sdk)
    bound = {item for _, _, item in reexports(source)}

    assert bound, f"{name} re-exports nothing"
    assert set(sdk.__all__) <= bound
    assert not_shared(sdk, source) == []


@pytest.mark.parametrize(
    "name", [name for name in REEXPORTS if not name.startswith("_")]
)
def test_a_reexport_covers_the_all_of_its_twin(name: str) -> None:
    """A name the twin publishes later is not forgotten on the SDK side."""
    sdk = importlib.import_module(f"{SDK}.{name}")
    twin = importlib.import_module(f"{MODELOPS}.{name}")

    assert set(getattr(twin, "__all__", sdk.__all__)) == set(sdk.__all__)


@pytest.mark.parametrize("name", REEXPORTS)
def test_a_reexport_defines_nothing(name: str) -> None:
    sdk = importlib.import_module(f"{SDK}.{name}")

    assert local_definitions(inspect.getsource(sdk)) == []


def test_every_module_is_classified() -> None:
    """A twin for every converted module; none for the edge."""
    without_twin = [
        name
        for name in [*REEXPORTS, *LAZY]
        if importlib.util.find_spec(f"{MODELOPS}.{name}") is None
    ]
    twin_in_edge = [
        name
        for name in EDGE
        if importlib.util.find_spec(f"{MODELOPS}.{name}") is not None
    ]

    assert without_twin == []
    assert twin_in_edge == []
    assert modelops_modules() >= PACKAGES | LAZY | EDGE


def test_the_package_serves_the_modelops_objects() -> None:
    """Same objects from both packages, router names included only here."""
    import tempest_modelops

    import tempest_fastapi_sdk.modelops as package

    core = set(package.__all__) - ROUTER_NAMES - {"fuse_detect_classify"}

    assert set(package.__all__) >= ROUTER_NAMES | {"fuse_detect_classify"}
    assert core == set(tempest_modelops.__all__) - {"__version__"}
    assert [
        name
        for name in sorted(core)
        if getattr(package, name) is not getattr(tempest_modelops, name)
    ] == []


class TestTheGuardFires:
    """Each check fails on the shape it exists to refuse."""

    def test_on_a_copied_object(self) -> None:
        fake = ModuleType("fake")
        fake.__dict__["size_mb"] = lambda path: 0.0
        source = "from tempest_modelops._fs import size_mb as size_mb\n"

        assert not_shared(fake, source) == ["size_mb"]

    def test_on_a_local_definition(self) -> None:
        source = (
            "from tempest_modelops.edge import EdgeFile as EdgeFile\n"
            "class EdgeManifest: ...\n"
            "def edge_pipeline(): ...\n"
            "LIMIT: int = 1\n"
            "__all__: list[str] = []\n"
        )

        assert local_definitions(source) == ["EdgeManifest", "edge_pipeline", "LIMIT"]

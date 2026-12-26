"""Guard: the SDK re-exports the ``tempest-faces`` code, it does not copy it.

Since 1.15.0 (#1241) face detection and recognition live in ``tempest-faces``,
and ``tempest_fastapi_sdk.faces.<module>`` keeps its import path as a thin
module that re-exports ``tempest_faces.<module>``. What keeps that honest:

* every name a module imports **is** the ``tempest-faces`` object (``is``, not
  ``==``), so ``PACKS`` is one registry across both import paths;
* a module defines nothing of its own besides ``__all__``;
* the package serves the same names as ``tempest_faces``;
* the page and the package docstring say the default weights are not for
  commercial use, in both languages.

Blind spot: the behaviour of the objects is the ``tempest-faces`` suite's job,
and so is the text of their error messages.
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

SDK: str = "tempest_fastapi_sdk.faces"
"""Import name of the SDK package whose modules have a twin."""

FACES: str = "tempest_faces"
"""Import name of the package the core moved to."""

PACKAGES: frozenset[str] = frozenset({"__init__"})
"""Checked by :func:`test_the_package_serves_the_faces_objects`."""


def faces_modules() -> set[str]:
    """List every module of ``tempest_fastapi_sdk/faces/``.

    Returns:
        set[str]: Module names such as ``detector``, ``__init__`` too.
    """
    folder: Path = ROOT / "tempest_fastapi_sdk" / "faces"
    return {path.stem for path in folder.glob("*.py")}


REEXPORTS: tuple[str, ...] = tuple(sorted(faces_modules() - PACKAGES))
"""Modules that are nothing but a re-export of their twin."""


def reexports(source: str) -> list[tuple[str, str, str]]:
    """Return what a module imports from ``tempest_faces``.

    Args:
        source (str): Python source of a converted SDK module.

    Returns:
        list[tuple[str, str, str]]: ``(module, name, bound name)`` per
        top-level ``from tempest_faces... import X as Y``.
    """
    return [
        (node.module or "", alias.name, alias.asname or alias.name)
        for node in ast.parse(source).body
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(FACES)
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
def test_every_reexported_name_is_the_faces_object(name: str) -> None:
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
    twin = importlib.import_module(f"{FACES}.{name}")

    assert set(getattr(twin, "__all__", sdk.__all__)) == set(sdk.__all__)


@pytest.mark.parametrize("name", REEXPORTS)
def test_a_reexport_defines_nothing(name: str) -> None:
    sdk = importlib.import_module(f"{SDK}.{name}")

    assert local_definitions(inspect.getsource(sdk)) == []


def test_every_module_has_a_twin() -> None:
    without_twin = [
        name
        for name in REEXPORTS
        if importlib.util.find_spec(f"{FACES}.{name}") is None
    ]

    assert REEXPORTS
    assert without_twin == []


def test_the_package_serves_the_faces_objects() -> None:
    import tempest_faces

    import tempest_fastapi_sdk.faces as package

    names = set(tempest_faces.__all__) - {"__version__"}

    assert set(package.__all__) == names
    assert [
        name
        for name in sorted(names)
        if getattr(package, name) is not getattr(tempest_faces, name)
    ] == []


@pytest.mark.parametrize(
    ("relative", "notice"),
    [
        ("docs/recipes/faces.md", "uso interno e não comercial"),
        ("docs/recipes/faces.en.md", "internal, non-commercial use only"),
        ("tempest_fastapi_sdk/faces/__init__.py", "internal, non-commercial use only"),
        ("README.md", "non-commercial"),
    ],
)
def test_the_weights_notice_stays(relative: str, notice: str) -> None:
    assert notice in (ROOT / relative).read_text(encoding="utf-8")


class TestTheGuardFires:
    """Each check fails on the shape it exists to refuse."""

    def test_on_a_copied_object(self) -> None:
        fake = ModuleType("fake")
        fake.__dict__["compare_faces"] = lambda left, right: 0.0
        source = "from tempest_faces.recognizer import compare_faces as compare_faces\n"

        assert not_shared(fake, source) == ["compare_faces"]

    def test_on_a_local_definition(self) -> None:
        source = (
            "from tempest_faces.schemas import FaceMatch as FaceMatch\n"
            "class BoundingBox: ...\n"
            "def align_face(): ...\n"
            "LIMIT: int = 1\n"
            "__all__: list[str] = []\n"
        )

        assert local_definitions(source) == ["BoundingBox", "align_face", "LIMIT"]

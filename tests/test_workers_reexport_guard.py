"""Guard: the SDK re-exports the ``tempest-workers`` code, it does not copy it.

Since 1.14.0 (#1236) queues and the task core live in ``tempest-workers``, and
``tempest_fastapi_sdk.queue`` / ``tempest_fastapi_sdk.tasks`` keep their import
paths. What keeps that honest:

* every name a converted module imports **is** the ``tempest-workers`` object
  (``is``, not ``==``), so an ``except ConcurrentDeliveryError`` or an enum
  comparison works across both import paths;
* a converted module defines nothing besides ``__all__``, except the thin
  subclasses of :data:`SUBCLASSES`, whose body is a docstring and whose only
  addition is ``lifespan_dependency``;
* every module of both trees is classified: a re-export, a package
  ``__init__`` or SDK edge with no twin (:data:`EDGE`);
* each package serves every name of its twin.

Blind spot: the behaviour of the objects is the ``tempest-workers`` suite's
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

from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin

ROOT: Path = Path(__file__).resolve().parent.parent
"""Repository root."""

SDK: str = "tempest_fastapi_sdk"
"""Import name of the SDK."""

WORKERS: str = "tempest_workers"
"""Import name of the package the code moved to."""

PACKAGES: tuple[str, ...] = ("queue", "tasks", "tasks.heartbeat")
"""Packages of the SDK that have a twin package."""

EDGE: frozenset[str] = frozenset(
    {
        "tasks._job_models",
        "tasks._job_recovery",
        "tasks._job_slots",
        "tasks.dead_letter",
        "tasks.jobs",
    }
)
"""SDK modules with no twin: the ``JobStore`` and the dead-letter table."""

ENTRY_POINTS: frozenset[str] = frozenset({"tasks.heartbeat.__main__"})
"""``python -m`` entry points, which run and export nothing."""

SUBCLASSES: dict[str, str] = {
    "queue.broker": "MessageBroker",
    "queue.manager": "AsyncQueueManager",
    "tasks.manager": "AsyncTaskBrokerManager",
    "tasks.queue": "TaskQueue",
    "tasks.scheduler": "AsyncTaskScheduler",
}
"""Module to the one class it subclasses to add ``lifespan_dependency``."""

TYPE_ALIAS: str = "_Resource"
"""The private alias a manager module may bind for the mixin's parameter."""


def converted_modules() -> list[str]:
    """List the modules of both trees that must be re-exports.

    Returns:
        list[str]: Dotted names below the SDK, such as ``queue.dedup``.
    """
    base: Path = ROOT / SDK
    names: list[str] = [
        ".".join(path.relative_to(base).with_suffix("").parts)
        for tree in ("queue", "tasks")
        for path in (base / tree).rglob("*.py")
        if path.name != "__init__.py"
    ]
    return sorted(set(names) - EDGE - ENTRY_POINTS)


def reexports(source: str) -> list[tuple[str, str, str]]:
    """Return what a module imports from ``tempest_workers``.

    Args:
        source (str): Python source of a converted SDK module.

    Returns:
        list[tuple[str, str, str]]: ``(module, name, bound name)`` per
        top-level ``from tempest_workers... import X as Y``.
    """
    return [
        (node.module or "", alias.name, alias.asname or alias.name)
        for node in ast.parse(source).body
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(WORKERS)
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

    A class whose body is only a docstring is reported by name, and one with
    any other statement as ``<name> (with a body)``, so a subclass cannot grow
    behaviour of its own unnoticed.

    Args:
        source (str): Python source of a converted SDK module.

    Returns:
        list[str]: The definitions found.
    """
    found: list[str] = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.ClassDef):
            thin: bool = len(node.body) == 1 and ast.get_docstring(node) is not None
            found.append(node.name if thin else f"{node.name} (with a body)")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets: list[ast.expr] = (
                node.targets if isinstance(node, ast.Assign) else [node.target]
            )
            found.extend(t.id for t in targets if isinstance(t, ast.Name))
    return [name for name in found if name not in {"__all__", TYPE_ALIAS}]


@pytest.mark.parametrize("name", converted_modules())
def test_a_reexport_serves_the_workers_objects(name: str) -> None:
    sdk = importlib.import_module(f"{SDK}.{name}")
    source = inspect.getsource(sdk)

    assert reexports(source), f"{name} re-exports nothing"
    assert not_shared(sdk, source) == []


@pytest.mark.parametrize("name", converted_modules())
def test_a_reexport_covers_the_all_of_its_twin(name: str) -> None:
    """A name the twin publishes later is not forgotten on the SDK side."""
    sdk = importlib.import_module(f"{SDK}.{name}")
    twin = importlib.import_module(f"{WORKERS}.{name}")

    assert set(getattr(twin, "__all__", sdk.__all__)) <= set(vars(sdk))


@pytest.mark.parametrize("name", converted_modules())
def test_a_reexport_defines_only_its_thin_subclass(name: str) -> None:
    sdk = importlib.import_module(f"{SDK}.{name}")
    expected = [SUBCLASSES[name]] if name in SUBCLASSES else []

    assert local_definitions(inspect.getsource(sdk)) == expected


@pytest.mark.parametrize(("module", "name"), sorted(SUBCLASSES.items()))
def test_a_subclass_adds_only_the_lifespan_dependency(module: str, name: str) -> None:
    sdk = getattr(importlib.import_module(f"{SDK}.{module}"), name)
    twin = getattr(importlib.import_module(f"{WORKERS}.{module}"), name)
    added = {
        item for item in set(dir(sdk)) - set(dir(twin)) if not item.startswith("_")
    }

    assert issubclass(sdk, twin)
    assert issubclass(sdk, LifespanDependencyMixin)
    assert added == {"lifespan_dependency"}


def test_every_module_is_classified() -> None:
    """A twin for every converted module; none for the edge."""
    without_twin = [
        name
        for name in converted_modules()
        if importlib.util.find_spec(f"{WORKERS}.{name}") is None
    ]
    twin_in_edge = [
        name
        for name in sorted(EDGE)
        if importlib.util.find_spec(f"{WORKERS}.{name}") is not None
    ]
    missing = [
        name
        for name in sorted(EDGE | ENTRY_POINTS)
        if importlib.util.find_spec(f"{SDK}.{name}") is None
    ]

    assert without_twin == []
    assert twin_in_edge == []
    assert missing == []


@pytest.mark.parametrize("name", PACKAGES)
def test_the_package_serves_every_name_of_its_twin(name: str) -> None:
    sdk = importlib.import_module(f"{SDK}.{name}")
    twin = importlib.import_module(f"{WORKERS}.{name}")
    names = set(twin.__all__)
    copies = {
        item for item in names if getattr(sdk, item, None) is not getattr(twin, item)
    }

    assert names <= set(sdk.__all__)
    assert copies <= set(SUBCLASSES.values())


class TestTheGuardFires:
    """Each check fails on the shape it exists to refuse."""

    def test_on_a_copied_object(self) -> None:
        fake = ModuleType("fake")
        fake.__dict__["message_key"] = lambda message: None
        source = "from tempest_workers.queue.dedup import message_key as message_key\n"

        assert not_shared(fake, source) == ["message_key"]

    def test_on_a_local_definition(self) -> None:
        source = (
            "class TaskQueue(_TaskQueue):\n"
            '    """Thin."""\n'
            "class Grown(_TaskQueue):\n"
            '    """Not thin."""\n'
            "    extra: int = 1\n"
            "def helper(): ...\n"
            "LIMIT: int = 1\n"
            '_Resource: TypeAlias = "AsyncBroker"\n'
            "__all__: list[str] = []\n"
        )

        assert local_definitions(source) == [
            "TaskQueue",
            "Grown (with a body)",
            "helper",
            "LIMIT",
        ]

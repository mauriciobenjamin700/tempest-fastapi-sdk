"""Guard: the SDK re-exports the ``tempest-agents`` core, it does not copy it.

Since 1.3.1 (#1099) the framework-free AI core lives in ``tempest-agents``,
and ``tempest_fastapi_sdk.genai.*`` / ``tempest_fastapi_sdk.agents.*`` keep
their import paths as thin modules that re-export it. What keeps that
honest:

* every name a converted module exports **is** the ``tempest-agents``
  object (``is``, not ``==``). ``isinstance`` against an SDK path, a
  ``Protocol`` an SDK store must satisfy, the error-factory registry and the
  ``ModelLifecycle`` state all rely on there being one class;
* no converted module defines a class, function or binding under a name the
  ``tempest-agents`` module exports, so a divergent copy cannot come back
  next to the re-export;
* every module of the two trees is classified: a full re-export
  (:data:`REEXPORTS`), a partial one that keeps an SDK edge next to the
  re-exported names (:data:`PARTIAL`), a lazy package ``__init__``
  (:data:`PACKAGES`), or SDK edge with no ``tempest-agents`` counterpart
  (:data:`EDGE`);
* the SDK's persistence edge (``PgChatMemory``, ``PgVectorStore``,
  ``DbFactStore``, ``RedisFactStore``, ``DbAgentRunSink``,
  ``VoiceProfileService``) satisfies the ``tempest-agents`` protocols and
  the SDK exceptions satisfy ``ErrorFactory``, under ``mypy --strict``.

Blind spot: a private helper the SDK re-exports outside ``__all__`` is
checked by the ``is`` test only when it is named in the module's
``from tempest_agents... import X as X`` lines, which is how every one of
them is written.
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

SDK: str = "tempest_fastapi_sdk"
"""Import name of this package."""

AGENTS: str = "tempest_agents"
"""Import name of the package the core moved to."""

TREES: tuple[str, ...] = ("genai", "agents")
"""Subpackages of the SDK whose modules have a ``tempest-agents`` twin."""

PACKAGES: frozenset[str] = frozenset(
    {
        "genai",
        "genai.audio",
        "genai.ollama",
        "genai.rag",
        "agents",
    }
)
"""Package ``__init__`` files: lazy maps over SDK paths, plus SDK edge names.

Their names are checked by ``test_ai_core_framework_free_guard`` (each one
is the object its submodule serves); the submodules are checked here.
"""

PARTIAL: dict[str, frozenset[str]] = {
    "agents.search_tools": frozenset({"municipality_search_tool"}),
    "genai.pipeline": frozenset(
        {"AIChatRequestSchema", "AIChatTurnSchema", "make_ai_chat_router"}
    ),
    "genai.rag.vectorstore": frozenset({"AnnIndex", "PgVectorStore"}),
}
"""Module → the names of its ``__all__`` that stay SDK edge (geo, HTTP, Pg)."""

EDGE: frozenset[str] = frozenset(
    {
        "agents.fact_stores",
        "agents.router",
        "agents.storage",
        "genai._pipeline_router",
        "genai.admin",
        "genai.audio.profiles",
        "genai.audio.router",
        "genai.rag.pg_memory",
        "genai.router",
        "genai.usage",
    }
)
"""SDK modules with no ``tempest-agents`` twin: routers, admin, SQLAlchemy."""


MOVED: tuple[tuple[str, str, str], ...] = (
    ("agents.fact_stores", "agents.memory", "RedisFactStore"),
    ("genai.audio.profiles", "genai.audio.voiceprint", "VoiceMatch"),
    ("genai.audio.profiles", "genai.audio.voiceprint", "pack_embedding"),
    ("genai.audio.profiles", "genai.audio.voiceprint", "unpack_embedding"),
    ("mcp.client", "mcp.client", "DEFAULT_MCP_CALL_TIMEOUT"),
    ("mcp.client", "mcp.client", "MCPToolset"),
)
"""SDK module, ``tempest-agents`` module and name of each piece moved in #1243.

``agents.fact_stores`` and ``genai.audio.profiles`` stay :data:`EDGE` (the
SQLAlchemy half did not move) and ``mcp`` is outside :data:`TREES`, so the
tests over :data:`REEXPORTS` do not reach these names.
"""


def tree_modules() -> set[str]:
    """List every module under :data:`TREES`, relative to the package.

    Returns:
        set[str]: Dotted names such as ``genai.rag.memory``.
    """
    found: set[str] = set()
    for tree in TREES:
        for path in (ROOT / SDK / tree).rglob("*.py"):
            parts = list(path.relative_to(ROOT / SDK).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            found.add(".".join(parts))
    return found


REEXPORTS: tuple[str, ...] = tuple(
    sorted(tree_modules() - PACKAGES - set(PARTIAL) - EDGE)
)
"""Modules that are nothing but a re-export of their ``tempest-agents`` twin."""


def reexported_names(source: str) -> list[str]:
    """Return the names a module binds by importing them from ``tempest_agents``.

    Args:
        source (str): Python source of a converted SDK module.

    Returns:
        list[str]: Every ``Y`` of a top-level ``from tempest_agents... import
        X as Y``.
    """
    names: list[str] = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(AGENTS):
            names.extend(alias.asname or alias.name for alias in node.names)
    return names


def exported(module: ModuleType) -> set[str]:
    """Return the names a ``tempest-agents`` module exports.

    Args:
        module (ModuleType): A ``tempest-agents`` module.

    Returns:
        set[str]: Its ``__all__``, or, for a module without one, every public
        name bound in it.
    """
    names: list[str] | None = getattr(module, "__all__", None)
    if names is not None:
        return set(names)
    return {name for name in vars(module) if not name.startswith("_")}


def not_shared(sdk: ModuleType, agents: ModuleType, names: list[str]) -> list[str]:
    """Return the ``names`` of ``sdk`` that are not the ``agents`` object.

    Args:
        sdk (ModuleType): The converted SDK module.
        agents (ModuleType): Its ``tempest-agents`` twin.
        names (list[str]): The names to compare.

    Returns:
        list[str]: ``name: reason`` per name missing from ``agents`` or bound
        to a different object; empty when all match.
    """
    problems: list[str] = []
    for name in names:
        if not hasattr(agents, name):
            problems.append(f"{name}: missing from {agents.__name__}")
        elif getattr(sdk, name) is not getattr(agents, name):
            problems.append(f"{name}: not the {agents.__name__} object")
    return problems


def local_definitions(source: str, names: set[str]) -> list[str]:
    """Return the top-level ``class``/``def``/binding of ``source`` in ``names``.

    Args:
        source (str): Python source of a converted SDK module.
        names (set[str]): Every name the ``tempest-agents`` twin exports.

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


def _pair(relative: str) -> tuple[ModuleType, ModuleType]:
    """Import an SDK module and its ``tempest-agents`` twin.

    Args:
        relative (str): Dotted name under the package, e.g. ``genai.text``.

    Returns:
        tuple[ModuleType, ModuleType]: The SDK module and the twin.
    """
    return (
        importlib.import_module(f"{SDK}.{relative}"),
        importlib.import_module(f"{AGENTS}.{relative}"),
    )


@pytest.mark.parametrize("relative", REEXPORTS)
def test_every_reexported_name_is_the_agents_object(relative: str) -> None:
    sdk, agents = _pair(relative)
    names = list(
        dict.fromkeys(
            [*getattr(sdk, "__all__", []), *reexported_names(inspect.getsource(sdk))]
        )
    )

    assert names, f"{relative} re-exports nothing"
    assert not_shared(sdk, agents, names) == []


@pytest.mark.parametrize("relative", REEXPORTS)
def test_a_full_reexport_keeps_the_agents_all(relative: str) -> None:
    """Same ``__all__`` as the twin, so ``from x import *`` serves the same."""
    sdk, agents = _pair(relative)

    assert getattr(sdk, "__all__", None) == getattr(agents, "__all__", None)


@pytest.mark.parametrize("relative", sorted(PARTIAL))
def test_a_partial_module_reexports_all_but_its_edge(relative: str) -> None:
    sdk, agents = _pair(relative)
    edge = PARTIAL[relative]
    core = [name for name in sdk.__all__ if name not in edge]

    assert edge <= set(sdk.__all__)
    assert set(core) == set(agents.__all__)
    assert not_shared(sdk, agents, core) == []


@pytest.mark.parametrize("relative", [*REEXPORTS, *sorted(PARTIAL)])
def test_no_local_copy_of_an_agents_name(relative: str) -> None:
    sdk, agents = _pair(relative)

    assert local_definitions(inspect.getsource(sdk), exported(agents)) == []


@pytest.mark.parametrize(("sdk_path", "agents_path", "name"), MOVED)
def test_a_moved_name_is_the_agents_object(
    sdk_path: str, agents_path: str, name: str
) -> None:
    sdk = importlib.import_module(f"{SDK}.{sdk_path}")
    agents = importlib.import_module(f"{AGENTS}.{agents_path}")

    assert name in sdk.__all__
    assert not_shared(sdk, agents, [name]) == []
    assert local_definitions(inspect.getsource(sdk), {name}) == []


def test_every_module_is_classified() -> None:
    """A twin for every converted module; none for the edge."""
    missing_twin = [
        relative
        for relative in [*REEXPORTS, *PARTIAL, *PACKAGES]
        if importlib.util.find_spec(f"{AGENTS}.{relative}") is None
    ]
    twin_in_edge = [
        relative
        for relative in EDGE
        if importlib.util.find_spec(f"{AGENTS}.{relative}") is not None
    ]

    assert missing_twin == []
    assert twin_in_edge == []
    assert set(PARTIAL) | PACKAGES | EDGE <= tree_modules()


def test_the_agents_core_builds_the_sdk_exception_of_every_kind() -> None:
    """``tempest-agents`` 0.1.1 raises through the common registry (#1104)."""
    import tempest_agents.errors as errors
    import tempest_common.errors as common

    import tempest_fastapi_sdk.genai  # noqa: F401
    from tempest_fastapi_sdk._extracted_errors import (
        CATEGORY_ERRORS,
        resolve_error_class,
    )

    assert errors.make_error is common.make_error
    assert errors.ErrorKindEnum is common.ErrorKindEnum
    sdk_classes = {
        resolve_error_class(error_path): resolve_error_class(sdk_path)
        for error_path, sdk_path in CATEGORY_ERRORS.items()
    }
    assert set(sdk_classes) == set(common.DEFAULT_ERRORS.values())
    assert {kind: type(errors.make_error(kind)) for kind in errors.ErrorKindEnum} == {
        kind: sdk_classes[category] for kind, category in common.DEFAULT_ERRORS.items()
    }


CONFORMANCE: str = """
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession
from tempest_agents.agents._run_sinks import AgentRunSink
from tempest_agents.agents.memory import FactStore
from tempest_agents.errors import ErrorFactory, ErrorKindEnum, register_error_factory
from tempest_agents.genai.audio.conversation import VoiceIdentifier
from tempest_agents.genai.rag import ChatMemoryStore, VectorStore

from tempest_fastapi_sdk.agents.fact_stores import DbFactStore, RedisFactStore
from tempest_fastapi_sdk.agents.storage import DbAgentRunSink
from tempest_fastapi_sdk.exceptions import (
    FileTooLargeException,
    ForbiddenException,
    NotFoundException,
    ValidationException,
)
from tempest_fastapi_sdk.genai.audio.profiles import VoiceProfileService
from tempest_fastapi_sdk.genai.rag import PgChatMemory, PgVectorStore


def check(
    pg_memory: PgChatMemory,
    pg_vectors: PgVectorStore,
    voices: VoiceProfileService,
    db_facts: DbFactStore,
    redis_facts: RedisFactStore,
    db_sink: DbAgentRunSink,
) -> None:
    memory: ChatMemoryStore = pg_memory
    vectors: VectorStore = pg_vectors
    identifier: VoiceIdentifier[AsyncSession] = voices
    facts: list[FactStore] = [db_facts, redis_facts]
    sink: AgentRunSink = db_sink
    factories: list[ErrorFactory] = [
        ValidationException,
        NotFoundException,
        ForbiddenException,
        FileTooLargeException,
    ]
    register_error_factory(ErrorKindEnum.INVALID_INPUT, ValidationException)
    _ = (memory, vectors, identifier, facts, sink, factories)
"""
"""The SDK edge assigned to the ``tempest-agents`` protocols it implements.

Before the re-export each assignment but the exceptions failed: the SDK's
``MemoryHit``, ``Chunk``, ``Fact`` and ``AgentRun`` were not the
``tempest-agents`` classes the protocols name.
"""

DIVERGENT_COPY: str = """
from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel
from tempest_agents.genai.rag import VectorStore


class Chunk(BaseModel):
    text: str


class CopiedStore:
    async def add(
        self, chunks: Sequence[Chunk], vectors: Sequence[list[float]]
    ) -> None:
        return None

    async def search(self, vector: list[float], *, top_k: int = 5) -> list[Chunk]:
        return []


store: VectorStore = CopiedStore()
"""
"""A store written against a local copy of ``Chunk``: what a copy breaks."""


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
    module = tmp_path / f"agents_conformance_{label}.py"
    module.write_text(source, encoding="utf-8")
    digest: str = hashlib.sha256(str(ROOT).encode("utf-8")).hexdigest()[:12]
    cache: Path = Path(tempfile.gettempdir()) / f"tempest-mypy-{digest}-agents"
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


def test_the_sdk_edge_satisfies_the_agents_protocols(tmp_path: Path) -> None:
    assert _mypy_errors(CONFORMANCE, tmp_path, "edge") == []


class TestGuardFires:
    """Each check catches the form a broken re-export would ship."""

    def test_a_local_copy_is_caught(self) -> None:
        source = (
            "from tempest_agents.genai.rag.schemas import Chunk as Chunk\n"
            "class SearchResult:\n"
            "    pass\n"
        )

        assert local_definitions(source, {"Chunk", "SearchResult"}) == ["SearchResult"]

    def test_a_copied_object_is_caught(self) -> None:
        sdk = ModuleType("fake_sdk")
        agents = ModuleType("fake_agents")
        agents.Chunk = type("Chunk", (), {})  # type: ignore[attr-defined]
        sdk.Chunk = type("Chunk", (), {})  # type: ignore[attr-defined]

        assert not_shared(sdk, agents, ["Chunk", "Gone"]) == [
            "Chunk: not the fake_agents object",
            "Gone: missing from fake_agents",
        ]

    def test_reexported_names_reads_the_as_imports(self) -> None:
        source = (
            "from tempest_agents.genai.text import TextGenerator as TextGenerator\n"
            "from tempest_agents.genai.text import _decode as _decode\n"
            "from typing import Any\n"
        )

        assert reexported_names(source) == ["TextGenerator", "_decode"]

    def test_a_store_on_a_copied_class_fails_mypy(self, tmp_path: Path) -> None:
        errors = _mypy_errors(DIVERGENT_COPY, tmp_path, "copy")

        assert any("VectorStore" in line for line in errors), errors

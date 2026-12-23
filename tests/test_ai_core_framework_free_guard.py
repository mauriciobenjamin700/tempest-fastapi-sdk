"""Guard: the AI core imports without FastAPI, Starlette, SQLAlchemy or Alembic (#1099).

``genai``, ``agents`` and ``chat`` are on their way to a framework-free
``tempest-agents`` package that a Django project can use. Until 1.3.0,
``import tempest_fastapi_sdk.genai`` loaded the admin panel and the ORM
(the eager ``__init__`` imported ``genai.admin`` first), and every module
under it paid for that: on 1.3.0, with the blocker below, none of the 112
modules of the three trees imported, each failing in its parent
``__init__``. The ``__init__`` files are lazy now, and nothing keeps them
that way but this guard.

Each module of the three trees is in exactly one list:

* :data:`CORE_MODULES` — imports in a fresh interpreter whose ``meta_path``
  refuses :data:`BLOCKED`. Checked in one subprocess.
* :data:`NOT_YET_FREE` — core, but still blocked, with the reason. Each
  entry must still fail: one that imports clean is stale and fails, so it
  moves to :data:`CORE_MODULES`.
* :data:`EDGE_MODULES` — the HTTP and persistence edge (routers, admin,
  SQLAlchemy tables) that stays in the SDK, with what it is.

A new module in any of the trees fails :class:`TestClassification` until it
is listed.

Since 1.3.1 the core modules of ``genai`` and ``agents`` re-export
``tempest-agents``, which runs its own guard against importing a framework
(``tests/test_no_framework_import_guard.py`` there), and
``tests/test_agents_reexport_guard.py`` checks the re-exports here. This
guard stays because what it measures is still SDK code: the lazy package
``__init__`` files, the error-factory registration they run
(``tempest_fastapi_sdk/_agents_errors.py``, whose factories import the SDK
exceptions only when the core raises), the ``chat`` tree and the edge
classification. A module-level FastAPI import in any of those breaks
``import tempest_fastapi_sdk.genai`` without FastAPI even though
``tempest-agents`` stays clean.

Blind spot: an import of a blocked module inside a function runs only when
the function does, so a core path that imports FastAPI at call time passes
here. A ``try: import fastapi / except ImportError`` at module level is
caught by :meth:`TestCore.test_the_frameworks_stay_unloaded`, which imports
the core with the frameworks installed and checks none got loaded.
"""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
import textwrap
import warnings
from pathlib import Path

import pytest

ROOT: Path = Path(__file__).resolve().parent.parent
"""Repository root."""

TREES: tuple[str, ...] = ("genai", "agents", "chat")
"""Subpackages of ``tempest_fastapi_sdk`` the guard classifies."""

BLOCKED: tuple[str, ...] = ("fastapi", "starlette", "sqlalchemy", "alembic")
"""Top-level packages the core must import without."""

CORE_MODULES: tuple[str, ...] = (
    "tempest_fastapi_sdk.genai",
    "tempest_fastapi_sdk.genai._anthropic_wire",
    "tempest_fastapi_sdk.genai._hardware_cgroup",
    "tempest_fastapi_sdk.genai._openai_embedder",
    "tempest_fastapi_sdk.genai._openai_wire",
    "tempest_fastapi_sdk.genai._pipeline_types",
    "tempest_fastapi_sdk.genai._text_decoding",
    "tempest_fastapi_sdk.genai._text_sampling",
    "tempest_fastapi_sdk.genai._text_workers",
    "tempest_fastapi_sdk.genai.anthropic",
    "tempest_fastapi_sdk.genai.audio",
    "tempest_fastapi_sdk.genai.audio.backends",
    "tempest_fastapi_sdk.genai.audio.bark",
    "tempest_fastapi_sdk.genai.audio.conversation",
    "tempest_fastapi_sdk.genai.audio.decoding",
    "tempest_fastapi_sdk.genai.audio.diarization",
    "tempest_fastapi_sdk.genai.audio.language",
    "tempest_fastapi_sdk.genai.audio.pcm",
    "tempest_fastapi_sdk.genai.audio.schemas",
    "tempest_fastapi_sdk.genai.audio.speaker_count",
    "tempest_fastapi_sdk.genai.audio.stt",
    "tempest_fastapi_sdk.genai.audio.tts",
    "tempest_fastapi_sdk.genai.audio.voiceprint",
    "tempest_fastapi_sdk.genai.audio.xtts_tuning",
    "tempest_fastapi_sdk.genai.audio_generation",
    "tempest_fastapi_sdk.genai.batching",
    "tempest_fastapi_sdk.genai.calibration",
    "tempest_fastapi_sdk.genai.catalog",
    "tempest_fastapi_sdk.genai.completion",
    "tempest_fastapi_sdk.genai.embedding_prefixes",
    "tempest_fastapi_sdk.genai.embeddings",
    "tempest_fastapi_sdk.genai.generation_cache",
    "tempest_fastapi_sdk.genai.grounding",
    "tempest_fastapi_sdk.genai.hardware",
    "tempest_fastapi_sdk.genai.hosted",
    "tempest_fastapi_sdk.genai.hub",
    "tempest_fastapi_sdk.genai.image",
    "tempest_fastapi_sdk.genai.inventory",
    "tempest_fastapi_sdk.genai.metrics",
    "tempest_fastapi_sdk.genai.moderation",
    "tempest_fastapi_sdk.genai.music_generation",
    "tempest_fastapi_sdk.genai.ollama",
    "tempest_fastapi_sdk.genai.ollama._client",
    "tempest_fastapi_sdk.genai.ollama._constants",
    "tempest_fastapi_sdk.genai.ollama._requests",
    "tempest_fastapi_sdk.genai.ollama._truncation",
    "tempest_fastapi_sdk.genai.ollama._validation",
    "tempest_fastapi_sdk.genai.ollama.embedder",
    "tempest_fastapi_sdk.genai.ollama.errors",
    "tempest_fastapi_sdk.genai.ollama.generator",
    "tempest_fastapi_sdk.genai.ollama.schema",
    "tempest_fastapi_sdk.genai.ollama_speech",
    "tempest_fastapi_sdk.genai.onnx_embed",
    "tempest_fastapi_sdk.genai.openai_compat",
    "tempest_fastapi_sdk.genai.openai_compat_speech",
    "tempest_fastapi_sdk.genai.pipeline",
    "tempest_fastapi_sdk.genai.providers",
    "tempest_fastapi_sdk.genai.rag",
    "tempest_fastapi_sdk.genai.rag.chroma",
    "tempest_fastapi_sdk.genai.rag.chunking",
    "tempest_fastapi_sdk.genai.rag.context",
    "tempest_fastapi_sdk.genai.rag.extract",
    "tempest_fastapi_sdk.genai.rag.fusion",
    "tempest_fastapi_sdk.genai.rag.hybrid",
    "tempest_fastapi_sdk.genai.rag.memory",
    "tempest_fastapi_sdk.genai.rag.name_search",
    "tempest_fastapi_sdk.genai.rag.pdf",
    "tempest_fastapi_sdk.genai.rag.pg_memory",
    "tempest_fastapi_sdk.genai.rag.rerank",
    "tempest_fastapi_sdk.genai.rag.retriever",
    "tempest_fastapi_sdk.genai.rag.schemas",
    "tempest_fastapi_sdk.genai.rag.search",
    "tempest_fastapi_sdk.genai.rag.vectorstore",
    "tempest_fastapi_sdk.genai.registry",
    "tempest_fastapi_sdk.genai.schemas",
    "tempest_fastapi_sdk.genai.structured",
    "tempest_fastapi_sdk.genai.text",
    "tempest_fastapi_sdk.genai.tokens",
    "tempest_fastapi_sdk.genai.tool_streaming",
    "tempest_fastapi_sdk.genai.tracing",
    "tempest_fastapi_sdk.genai.vision_text",
    "tempest_fastapi_sdk.agents",
    "tempest_fastapi_sdk.agents._run_sinks",
    "tempest_fastapi_sdk.agents._tool_calls",
    "tempest_fastapi_sdk.agents.agent",
    "tempest_fastapi_sdk.agents.builtin",
    "tempest_fastapi_sdk.agents.loop",
    "tempest_fastapi_sdk.agents.memory",
    "tempest_fastapi_sdk.agents.multi",
    "tempest_fastapi_sdk.agents.protocols",
    "tempest_fastapi_sdk.agents.schemas",
    "tempest_fastapi_sdk.agents.search_tools",
    "tempest_fastapi_sdk.agents.skills",
    "tempest_fastapi_sdk.agents.structured",
    "tempest_fastapi_sdk.agents.testing",
    "tempest_fastapi_sdk.agents.tools",
    "tempest_fastapi_sdk.agents.typed",
    "tempest_fastapi_sdk.chat",
    "tempest_fastapi_sdk.chat.constants",
    "tempest_fastapi_sdk.chat.schemas",
)
"""Core modules that import with :data:`BLOCKED` refused."""

_EXCEPTIONS_BLOCKER: str = (
    "imports the SDK exceptions at module level, and AppException inherits "
    "from fastapi.HTTPException — etapa 2"
)

NOT_YET_FREE: dict[str, str] = {
    "tempest_fastapi_sdk.chat._service_core": _EXCEPTIONS_BLOCKER,
    "tempest_fastapi_sdk.chat._service_members": _EXCEPTIONS_BLOCKER,
    "tempest_fastapi_sdk.chat._service_messages": _EXCEPTIONS_BLOCKER,
    "tempest_fastapi_sdk.chat.service": (
        _EXCEPTIONS_BLOCKER + "; also db.pages, whose package __init__ imports Alembic"
    ),
}
"""Core modules still blocked → why."""

EDGE_MODULES: dict[str, str] = {
    "tempest_fastapi_sdk.agents.fact_stores": (
        "DbFactStore (SQLAlchemy) and RedisFactStore; the FactStore protocol "
        "is agents.memory"
    ),
    "tempest_fastapi_sdk.agents.router": "FastAPI router",
    "tempest_fastapi_sdk.agents.storage": (
        "DbAgentRunSink and its SQLAlchemy table; the AgentRunSink protocol "
        "is agents._run_sinks"
    ),
    "tempest_fastapi_sdk.chat.models": "SQLAlchemy tables of the messenger",
    "tempest_fastapi_sdk.chat.router": "FastAPI router",
    "tempest_fastapi_sdk.genai._pipeline_router": "FastAPI router of AIChatPipeline",
    "tempest_fastapi_sdk.genai.admin": "admin panel model cards (SQLAlchemy)",
    "tempest_fastapi_sdk.genai.audio.profiles": "SQLAlchemy voice-profile table",
    "tempest_fastapi_sdk.genai.audio.router": "FastAPI router",
    "tempest_fastapi_sdk.genai.router": "FastAPI router",
    "tempest_fastapi_sdk.genai.usage": "SQLAlchemy usage table and store",
}
"""HTTP and persistence edge that stays in the SDK → what it is."""

PROBE: str = textwrap.dedent(
    """
    import importlib, json, sys

    class _Blocker:
        def find_spec(self, name, path=None, target=None):
            if name.split(".")[0] in BLOCKED:
                raise ImportError(f"blocked: {name}")
            return None

    BLOCKED = set(json.loads(sys.argv[1]))
    sys.meta_path.insert(0, _Blocker())
    errors = {}
    for module in json.loads(sys.argv[2]):
        try:
            importlib.import_module(module)
        except Exception as exc:
            errors[module] = f"{type(exc).__name__}: {exc}"
    print(json.dumps(errors))
    """
)
"""Imports each module with :data:`BLOCKED` refused; prints module → error."""


def _blocked_imports(
    modules: list[str], extra_path: Path | None = None
) -> dict[str, str]:
    """Import ``modules`` in a fresh interpreter that refuses :data:`BLOCKED`.

    Args:
        modules (list[str]): Dotted module names, imported in order.
        extra_path (Path | None): A directory prepended to ``sys.path``, for
            the fixture packages of :class:`TestGuardFires`.

    Returns:
        dict[str, str]: Module → the error its import raised, for the
        modules that failed; empty when all imported.
    """
    code = PROBE
    if extra_path is not None:
        code = f"import sys\nsys.path.insert(0, {str(extra_path)!r})\n" + code
    completed = subprocess.run(
        [sys.executable, "-c", code, json.dumps(BLOCKED), json.dumps(modules)],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )
    errors: dict[str, str] = json.loads(completed.stdout)
    return errors


def _tree_modules() -> set[str]:
    """List every module under :data:`TREES`.

    Returns:
        set[str]: Dotted names, packages included.
    """
    found: set[str] = set()
    for tree in TREES:
        for path in (ROOT / "tempest_fastapi_sdk" / tree).rglob("*.py"):
            parts = list(path.relative_to(ROOT).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            found.add(".".join(parts))
    return found


def _stale(errors: dict[str, str], pending: dict[str, str]) -> list[str]:
    """Return the :data:`NOT_YET_FREE`-style entries that now import clean.

    Args:
        errors (dict[str, str]): What :func:`_blocked_imports` reported.
        pending (dict[str, str]): Module → reason it is still blocked.

    Returns:
        list[str]: The pending modules absent from ``errors``.
    """
    return sorted(module for module in pending if module not in errors)


class TestCore:
    """Measured in a subprocess: nothing imported before, the blocker first."""

    def test_core_modules_import_without_the_frameworks(self) -> None:
        assert _blocked_imports(list(CORE_MODULES)) == {}

    def test_every_not_yet_free_entry_is_still_blocked(self) -> None:
        errors = _blocked_imports(list(NOT_YET_FREE))
        assert _stale(errors, NOT_YET_FREE) == []

    def test_the_frameworks_stay_unloaded(self) -> None:
        """No core module loads a blocked package behind a ``try``."""
        code = (
            "import importlib, sys\n"
            f"for m in {list(CORE_MODULES)!r}:\n"
            "    importlib.import_module(m)\n"
            f"print(','.join(b for b in {BLOCKED!r} if b in sys.modules))\n"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
            cwd=ROOT,
        )
        assert completed.stdout.strip() == ""


class TestClassification:
    def test_every_module_is_in_exactly_one_list(self) -> None:
        listed = [*CORE_MODULES, *NOT_YET_FREE, *EDGE_MODULES]
        assert len(listed) == len(set(listed))
        assert set(listed) == _tree_modules()

    def test_every_reason_is_written(self) -> None:
        reasons = [*NOT_YET_FREE.values(), *EDGE_MODULES.values()]
        assert all(reason.strip() for reason in reasons)


class TestGuardFires:
    """The probe catches the forms that would ship broken."""

    def test_a_module_importing_sqlalchemy_at_the_top_is_caught(
        self, tmp_path: Path
    ) -> None:
        package = tmp_path / "fixture_core"
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "store.py").write_text(
            "from sqlalchemy import select\n", encoding="utf-8"
        )
        errors = _blocked_imports(["fixture_core.store"], tmp_path)
        assert "blocked: sqlalchemy" in errors["fixture_core.store"]

    def test_the_eager_genai_init_of_1_3_0_is_caught(self, tmp_path: Path) -> None:
        """The first line of the eager ``genai/__init__`` that shipped to 1.3.0."""
        package = tmp_path / "fixture_genai"
        package.mkdir()
        (package / "__init__.py").write_text(
            "from tempest_fastapi_sdk.genai.admin import "
            "make_model_cards as make_model_cards\n",
            encoding="utf-8",
        )
        (package / "catalog.py").write_text("", encoding="utf-8")
        errors = _blocked_imports(["fixture_genai.catalog"], tmp_path)
        assert "blocked: sqlalchemy" in errors["fixture_genai.catalog"]

    def test_a_stale_not_yet_free_entry_is_caught(self) -> None:
        pending = {"tempest_fastapi_sdk.genai.catalog": "was blocked once"}
        errors = _blocked_imports(list(pending))
        assert _stale(errors, pending) == ["tempest_fastapi_sdk.genai.catalog"]

    def test_an_unlisted_module_is_caught(self) -> None:
        listed = set(CORE_MODULES) - {"tempest_fastapi_sdk.genai.catalog"}
        assert _tree_modules() - listed - set(NOT_YET_FREE) - set(EDGE_MODULES) == {
            "tempest_fastapi_sdk.genai.catalog"
        }


LAZY_PACKAGES: tuple[str, ...] = (
    "tempest_fastapi_sdk.agents",
    "tempest_fastapi_sdk.chat",
    "tempest_fastapi_sdk.genai",
    "tempest_fastapi_sdk.genai.audio",
    "tempest_fastapi_sdk.schemas",
)
"""Packages whose ``__init__`` became lazy in #1099."""


@pytest.mark.parametrize("package", LAZY_PACKAGES)
def test_every_exported_name_is_the_object_its_submodule_defines(
    package: str,
) -> None:
    """Same names, same objects: the lazy ``__init__`` changed no import.

    The name map was generated from the eager ``from x import Y as Y``
    lines, so each name still resolves through the module it was imported
    from, with no warning.
    """
    module = importlib.import_module(package)
    mapping: dict[str, str] = module._LAZY_ATTRIBUTES
    assert set(module.__all__) == set(mapping)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        drifted = [
            name
            for name in module.__all__
            if getattr(module, name)
            is not getattr(importlib.import_module(mapping[name]), name)
        ]
    assert drifted == []


@pytest.mark.parametrize("module", sorted(EDGE_MODULES))
def test_edge_modules_are_really_the_edge(module: str) -> None:
    """An edge module that imports clean belongs in :data:`CORE_MODULES`."""
    errors = _blocked_imports([module])
    assert module in errors

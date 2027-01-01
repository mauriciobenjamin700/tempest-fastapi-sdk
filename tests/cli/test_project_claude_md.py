"""The scaffolded ``CLAUDE.md`` must be correct, not just present.

It is the file every AI agent reads before touching a generated project,
so a stale symbol or a broken example there teaches the wrong thing at
scale. These tests parse the document the CLI actually writes: every
Python block must compile, and every SDK symbol it imports must exist.
"""

from __future__ import annotations

import ast
import importlib
import re
import textwrap
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tempest_fastapi_sdk.cli.main import app as cli_app

runner = CliRunner()

_BLOCK = re.compile(r"```python\n(.*?)```", re.DOTALL)
_SDK_IMPORT = re.compile(
    r"^from (tempest_fastapi_sdk[\w.]*) import (\([^)]*\)|.+)$", re.MULTILINE
)


@pytest.fixture(scope="module")
def claude_md(tmp_path_factory: pytest.TempPathFactory) -> str:
    """Scaffold a project and return its rendered ``CLAUDE.md``.

    Args:
        tmp_path_factory (pytest.TempPathFactory): Pytest's temporary
            directory factory.

    Returns:
        str: The rendered document.
    """
    tmp_path = tmp_path_factory.mktemp("claude-md")
    result = runner.invoke(
        cli_app,
        ["new", "demo", "--path", str(tmp_path), "--extras", "ssr,admin"],
    )
    assert result.exit_code == 0, result.stdout + result.stderr
    return (tmp_path / "demo" / "CLAUDE.md").read_text(encoding="utf-8")


def test_is_written_and_fully_rendered(claude_md: str) -> None:
    assert claude_md.startswith("# CLAUDE.md — demo")
    assert "__PROJECT_NAME__" not in claude_md
    assert "__SDK_DEP__" not in claude_md
    assert "__SDK_EXTRAS__" not in claude_md
    assert "tempest-fastapi-sdk[admin,auth,ssr]" in claude_md


def test_every_python_block_parses(claude_md: str) -> None:
    """Blocks nested in a list are dedented first, as a reader would copy them."""
    blocks = _BLOCK.findall(claude_md)
    assert len(blocks) >= 8
    for index, block in enumerate(blocks):
        source = textwrap.dedent(block)
        try:
            ast.parse(source)
        except SyntaxError as exc:  # pragma: no cover - failure path
            pytest.fail(f"block {index} does not parse: {exc}\n{source}")


def test_every_sdk_symbol_it_imports_exists(claude_md: str) -> None:
    """A renamed export must fail here, not in a user's project."""
    checked = 0
    for module_name, names in _SDK_IMPORT.findall(claude_md):
        module = importlib.import_module(module_name)
        listed = (item.strip() for item in names.strip("()").split(","))
        for name in (item for item in listed if item):
            assert hasattr(module, name), f"{module_name}.{name} does not exist"
            checked += 1
    assert checked >= 10


def test_states_the_rules_that_keep_services_uniform(claude_md: str) -> None:
    for rule in (
        "map_to_response",
        "BasePaginationSchema",
        "register_exception_handlers",
        "HTTPException",
        "tempest check",
        "Do not reimplement",
        "__all__",
    ):
        assert rule in claude_md


def test_states_the_service_layer_rules(claude_md: str) -> None:
    """The service rules are written as rules, not left to the example (#520).

    A service built from this file reimplemented ``BaseService``, wrapped
    ``BaseRepository.list`` and kept helpers beside three services in one
    module, because the only mention of ``BaseService`` was an example.
    """
    for rule in (
        "Every service subclasses `BaseService[Repository, ResponseSchema]`",
        "No `__init__` that only stores the repository",
        "One public class per module in `services/`",
        "goes to `src/utils/`",
        "No repository method that only forwards to the base",
    ):
        assert rule in claude_md


def test_documents_the_ui_layer(claude_md: str) -> None:
    for symbol in ("form_for", "parse_form", "STYLESHEET", "Stack", "body()"):
        assert symbol in claude_md


def test_readme_points_at_it(tmp_path: Path) -> None:
    result = runner.invoke(cli_app, ["new", "svc", "--path", str(tmp_path)])
    assert result.exit_code == 0, result.stdout + result.stderr
    readme = (tmp_path / "svc" / "README.md").read_text(encoding="utf-8")
    assert "CLAUDE.md" in readme


def test_scaffolds_ai_memory_marker_and_guidance(tmp_path: Path) -> None:
    """``tempest new`` writes ``.ai-memory.toml`` with project scope and docs.

    Cenário: um novo serviço é criado via ``tempest new --agent-memory``.
    Esperado: ``.ai-memory.toml`` existe sem placeholders com o nome do
    projeto, e ``CLAUDE.md`` aponta para ele e para o fluxo de memória.
    """
    result = runner.invoke(
        cli_app, ["new", "svc", "--path", str(tmp_path), "--agent-memory"]
    )
    assert result.exit_code == 0, result.stdout + result.stderr
    marker = (tmp_path / "svc" / ".ai-memory.toml").read_text(encoding="utf-8")
    assert 'workspace = "default"' in marker
    assert 'project = "svc"' in marker
    assert "__PROJECT_NAME__" not in marker
    claude_doc = (tmp_path / "svc" / "CLAUDE.md").read_text(encoding="utf-8")
    assert ".ai-memory.toml" in claude_doc
    assert "ai-memory" in claude_doc

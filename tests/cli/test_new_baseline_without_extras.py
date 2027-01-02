"""``tempest new`` writes the baseline with only the CLI extra installed."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from tempest_fastapi_sdk.cli import new
from tempest_fastapi_sdk.cli.main import app

BLOCKED: tuple[str, ...] = ("aiosqlite", "jinja2", "bcrypt", "jwt", "faststream")
"""Distributions ``tempest-fastapi-sdk[cli]`` does not bring."""


@pytest.mark.parametrize("extras", ["", "admin", "auth,admin,queue,tasks,ssr"])
def test_baseline_needs_no_library_of_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extras: str
) -> None:
    """Cenário: a CLI foi instalada só com ``[cli]``, como a doc manda.

    Esperado: o projeto sai com a migração inicial, sem ``aiosqlite`` nem as
    bibliotecas dos extras que ele fixa.
    """
    block = "import sys\n" + "".join(
        f"sys.modules[{name!r}] = None\n" for name in BLOCKED
    )
    monkeypatch.setattr(new, "_BASELINE_SCRIPT", block + new._BASELINE_SCRIPT)

    result = CliRunner().invoke(
        app, ["new", "svc", "--path", str(tmp_path), "--extras", extras]
    )

    assert result.exit_code == 0, result.output
    revisions = list((tmp_path / "svc" / "alembic" / "versions").glob("*baseline.py"))
    assert len(revisions) == 1
    assert ("create_table" in revisions[0].read_text(encoding="utf-8")) is bool(extras)

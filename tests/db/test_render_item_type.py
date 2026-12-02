"""Guard: ``render_enum_types`` is assignable to Alembic's ``render_item``.

Through 0.335.0 it was annotated ``-> str | bool | None``, while Alembic
types ``render_item`` as ``RenderItemFn`` — ``str | Literal[False]`` — in
both 1.19.1 (our floor) and 1.20.0. ``render_item=render_enum_types`` in a
consumer's ``env.py``, the wiring the docstring prescribes, was an
``arg-type`` error under mypy. Measured in the punk-store service, which
carried a ``type: ignore[arg-type]`` for it.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
import sqlalchemy as sa

from tempest_fastapi_sdk.db.enum_migrations import render_enum_types

PACKAGE_ROOT: Path = Path(__file__).resolve().parent.parent.parent
"""The repository root."""

CONSUMER_SNIPPET: str = """from alembic.runtime.environment import RenderItemFn

from tempest_fastapi_sdk.db.enum_migrations import render_enum_types

render_item: RenderItemFn = render_enum_types
"""
"""What an ``env.py`` hands to ``context.configure(render_item=...)``."""

MISTYPED_CONSUMER_SNIPPET: str = """from alembic.runtime.environment import RenderItemFn


def wrong_render_item(
    type_: str,
    obj: object,
    autogen_context: object,
) -> str | bool | None:
    return None


render_item: RenderItemFn = wrong_render_item
"""
"""A deliberately mistyped ``render_item`` matching the pre-0.336.0 signature."""


def _run_mypy(
    source: str,
    tmp_path: Path,
    *,
    cache_tag: str = "render-item",
) -> list[str]:
    """Run ``mypy --strict`` in an isolated subprocess over ``source``.

    Running mypy as a fresh child process with ``PYTHONPATH`` and ``MYPYPATH``
    removed prevents in-process ``sys.path`` mutations from earlier tests on
    the same xdist worker (such as a temporary project containing
    ``src/core/settings.py``) from leaking into mypy's search path (#931).

    Args:
        source (str): Python module source to type-check.
        tmp_path (Path): Per-test temporary directory for the snippet file.
        cache_tag (str): Suffix separating the mypy cache per scenario.

    Returns:
        list[str]: Every ``: error:`` line reported by mypy.
    """
    pytest.importorskip("mypy", reason="mypy is a dev-group dependency")
    tmp_path.mkdir(parents=True, exist_ok=True)
    module: Path = tmp_path / "consumer_env.py"
    module.write_text(source, encoding="utf-8")
    digest: str = hashlib.sha256(str(PACKAGE_ROOT).encode("utf-8")).hexdigest()[:12]
    cache: Path = Path(tempfile.gettempdir()) / f"tempest-mypy-{digest}-{cache_tag}"
    clean_env: dict[str, str] = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYTHONPATH", "MYPYPATH"}
    }
    completed: subprocess.CompletedProcess[str] = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            str(module),
            "--strict",
            "--no-error-summary",
            "--hide-error-context",
            "--no-color-output",
            "--cache-dir",
            str(cache),
            "--python-executable",
            sys.executable,
        ],
        cwd=PACKAGE_ROOT,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode in (0, 1), (
        f"mypy crashed with exit code {completed.returncode}:\n"
        f"{completed.stdout}\n{completed.stderr}"
    )
    return [line for line in completed.stdout.splitlines() if ": error:" in line]


def test_render_enum_types_is_a_render_item_fn(tmp_path: Path) -> None:
    """mypy --strict accepts the function where Alembic expects ``RenderItemFn``.

    Args:
        tmp_path (Path): pytest's per-test temporary directory.
    """
    errors: list[str] = _run_mypy(CONSUMER_SNIPPET, tmp_path)
    assert not errors, "\n".join(errors)


def test_render_item_mypy_ignores_leaked_src_core_settings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Leaked ``src/core/settings.py`` on ``sys.path`` does not break the check.

    In-process ``mypy.api.run`` reads the worker's ``sys.path[1:]`` via
    ``mypy.pyinfo.getsyspath()``, so a temporary project containing an
    untyped ``src/core/settings.py`` caused false ``unused-ignore`` and
    ``import-untyped`` errors in ``tempest_fastapi_sdk/db/migrations.py``
    (#931). The isolated subprocess ignores the leaked path while still
    rejecting a consumer whose ``render_item`` does not match ``RenderItemFn``.

    Args:
        tmp_path (Path): pytest's per-test temporary directory.
        monkeypatch (pytest.MonkeyPatch): Restores ``sys.path`` and env vars.
    """
    leaked: Path = tmp_path / "leaked_project"
    settings_pkg: Path = leaked / "src" / "core"
    settings_pkg.mkdir(parents=True)
    (leaked / "src" / "__init__.py").write_text("", encoding="utf-8")
    (settings_pkg / "__init__.py").write_text("", encoding="utf-8")
    (settings_pkg / "settings.py").write_text("settings = object()\n", encoding="utf-8")

    polluted_path: list[str] = [
        str(PACKAGE_ROOT),
        str(leaked),
        *[
            entry
            for entry in sys.path
            if entry not in {"", str(PACKAGE_ROOT), str(leaked)}
        ],
    ]
    monkeypatch.setattr(sys, "path", polluted_path)
    monkeypatch.setenv("PYTHONPATH", str(leaked))
    monkeypatch.setenv("MYPYPATH", str(leaked))

    good_errors: list[str] = _run_mypy(CONSUMER_SNIPPET, tmp_path / "good")
    assert not good_errors, "\n".join(good_errors)

    bad_errors: list[str] = _run_mypy(MISTYPED_CONSUMER_SNIPPET, tmp_path / "bad")
    assert bad_errors, "Expected mypy to reject a mistyped render_item consumer"
    assert any("consumer_env.py" in line for line in bad_errors), "\n".join(bad_errors)


def test_type_bound_check_is_still_omitted() -> None:
    """The omit answer is still ``None`` at runtime, which Alembic drops."""
    table = sa.Table(
        "t",
        sa.MetaData(),
        sa.Column("state", sa.Enum("a", "b", name="state", create_constraint=True)),
    )
    bound: list[sa.CheckConstraint] = [
        constraint
        for constraint in table.constraints
        if isinstance(constraint, sa.CheckConstraint)
        and getattr(constraint, "_type_bound", False)
    ]
    assert bound, "SQLAlchemy no longer marks the enum CHECK as type bound"
    assert render_enum_types("check", bound[0], None) is None  # type: ignore[arg-type]
    assert render_enum_types("check", sa.CheckConstraint("1 = 1"), None) is False  # type: ignore[arg-type]

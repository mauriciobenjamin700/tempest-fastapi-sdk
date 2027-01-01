"""``make smoke`` resolves the names taken from the ``tempest-*`` packages."""

from __future__ import annotations

from pathlib import Path

from scripts.smoke_sibling_imports import problem, sibling_imports

ROOT: Path = Path(__file__).resolve().parent.parent


def test_reports_the_name_that_broke_payment() -> None:
    """A name that left its module is reported; one that is there is not."""
    assert problem("tempest_integrations.payment.base", "PixCharge") is None
    assert problem("tempest_integrations.payment.base", "_Gone") is not None
    assert problem("tempest_integrations.payment.base", "*") is None
    assert problem("tempest_integrations.payment.gone", "*") is not None


def test_reads_every_form_of_import(tmp_path: Path) -> None:
    """Parenthesised and function-level imports count; the SDK's own do not."""
    (tmp_path / "a.py").write_text(
        "from tempest_common.x import (\n    A as A,\n    B,\n)\n"
        "from tempest_fastapi_sdk.y import C\n"
        "def f() -> None:\n    from tempest_geo import D\n",
        encoding="utf-8",
    )
    found = {(module, name) for _, module, name in sibling_imports(tmp_path)}
    assert found == {
        ("tempest_common.x", "A"),
        ("tempest_common.x", "B"),
        ("tempest_geo", "D"),
    }


def test_smoke_target_runs_it() -> None:
    """The check only helps in the venv that has the newest packages."""
    recipe = (ROOT / "Makefile").read_text(encoding="utf-8").split("\nsmoke:")[1]
    assert "scripts/smoke_sibling_imports.py" in recipe.split("\n\n")[0]

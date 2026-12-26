"""Guard: the shortcuts around the suite skip only what they may.

* ``scripts/changed_tests.py`` (``make test-changed``) reaches the test that
  imports what changed, through a re-export too, and falls back to the whole
  suite for a file that alters every test.
* ``scripts/tested_tree.py`` answers yes only for a committed tree that passed:
  not for a dirty one, nor for one edited while the tests ran.

Blind spot: that the selection catches every test a change can break. It does
not, by design, which is why a merge and a release still need ``make check``.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT: Path = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import changed_tests  # noqa: E402
import tested_tree  # noqa: E402


def write(root: Path, files: dict[str, str]) -> None:
    """Write files under ``root``.

    Args:
        root (Path): Directory.
        files (dict[str, str]): Relative path → content.
    """
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Return a small repository layout with one re-export."""
    write(
        tmp_path,
        {
            "tempest_fastapi_sdk/__init__.py": "",
            "tempest_fastapi_sdk/pay/__init__.py": (
                "from tempest_fastapi_sdk.pay.card import Card as Card\n"
                "from tempest_fastapi_sdk.pay.pix import Pix as Pix\n"
            ),
            "tempest_fastapi_sdk/pay/card.py": "class Card: ...\n",
            "tempest_fastapi_sdk/pay/pix.py": "class Pix: ...\n",
            "tempest_fastapi_sdk/shop.py": (
                "from tempest_fastapi_sdk.pay import Card\n"
            ),
            "tests/orders/test_card.py": "from tempest_fastapi_sdk.pay import Card\n",
            "tests/orders/test_pix.py": "from tempest_fastapi_sdk.pay import Pix\n",
            "tests/orders/test_shop.py": "import tempest_fastapi_sdk.shop\n",
            "tests/orders/test_text.py": 'CODE = "import tempest_fastapi_sdk.shop"\n',
            "tests/pay/test_area.py": "",
            "tests/test_some_guard.py": "",
        },
    )
    return tmp_path


def test_a_reexported_name_leads_to_its_module(project: Path) -> None:
    assert changed_tests.select(project, ["tempest_fastapi_sdk/pay/card.py"]) == [
        "tests/orders/test_card.py",
        "tests/orders/test_shop.py",
        "tests/orders/test_text.py",
        "tests/pay/test_area.py",
        "tests/test_some_guard.py",
    ]


def test_the_depth_limits_the_reach(project: Path) -> None:
    chosen = changed_tests.select(project, ["tempest_fastapi_sdk/pay/card.py"], depth=1)

    assert "tests/orders/test_card.py" in chosen
    assert "tests/orders/test_shop.py" not in chosen


def test_a_file_that_alters_everything_runs_everything(project: Path) -> None:
    assert changed_tests.select(project, ["uv.lock"]) == ["tests"]


def test_nothing_changed_runs_nothing(project: Path) -> None:
    assert changed_tests.select(project, []) == []


def test_everything_names_files_that_exist() -> None:
    assert [p for p in changed_tests.EVERYTHING if not (ROOT / p).exists()] == []


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """Return a git repository with one commit."""
    write(tmp_path, {"a.txt": "one\n"})
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    for command in (["init", "-q"], ["add", "-A"], [*identity, "commit", "-qm", "a"]):
        subprocess.run(["git", *command], cwd=tmp_path, check=True)
    return tmp_path


def test_a_tested_tree_is_recognised(repository: Path) -> None:
    started = tested_tree.current(repository)

    assert started is not None
    assert not tested_tree.passed(repository)
    assert tested_tree.remember(repository, started)
    assert tested_tree.passed(repository)


def test_one_version_does_not_stand_for_another_nor_for_the_gate(
    repository: Path,
) -> None:
    started = tested_tree.current(repository)
    assert started is not None
    assert tested_tree.remember(repository, started, "3.13")

    assert tested_tree.passed(repository, "3.13")
    assert not tested_tree.passed(repository, "3.14")
    assert not tested_tree.passed(repository)


def test_a_dirty_tree_is_never_recorded_nor_accepted(repository: Path) -> None:
    started = tested_tree.current(repository)
    assert started is not None
    tested_tree.remember(repository, started)
    write(repository, {"a.txt": "two\n"})

    assert tested_tree.current(repository) is None
    assert not tested_tree.passed(repository)
    assert not tested_tree.remember(repository, "")


def test_an_edit_during_the_run_is_not_recorded(repository: Path) -> None:
    started = tested_tree.current(repository)
    assert started is not None
    write(repository, {"b.txt": "new\n"})

    assert not tested_tree.remember(repository, started)
    assert not tested_tree.record_path(repository).exists()

"""Guard: every extra installs what the installation page says it does (#1252).

Extras point at the packages extracted from the SDK
(``[pdf]`` → ``tempest-common[pdf]``). When the extra on the other side is
renamed, or stops requiring a library, the install command still succeeds: the
installer warns about an unknown extra and goes on. The user finds out at the
first call. So this follows the metadata of the installed packages, extra by
extra, and holds that:

* the table of ``docs/installation.md`` and of its English mirror has a row for
  every extra of ``pyproject.toml``, and no other;
* every distribution the "Pulls" column of a row names is in what
  ``pip install tempest-fastapi-sdk[<extra>]`` resolves, transitively;
* no requirement names an extra its package does not declare.

Blind spot: nothing is installed and no surface is called, so a library that is
installed and does not import, or a missing system library, passes. Versions
are not compared either.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable
from importlib import metadata
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT: Path = Path(__file__).resolve().parent.parent
PROJECT: dict[str, object] = tomllib.loads(
    (ROOT / "pyproject.toml").read_text(encoding="utf-8")
)["project"]
EXTRAS: dict[str, list[str]] = PROJECT["optional-dependencies"]  # type: ignore[assignment]
BASE: list[str] = PROJECT["dependencies"]  # type: ignore[assignment]
PAGES: tuple[str, ...] = ("installation.md", "installation.en.md")
ROW: re.Pattern[str] = re.compile(
    r"^\| `\[([a-z0-9-]+)\]`[^|]*\| ([^|]*) \|", re.MULTILINE
)


def promised(page: str) -> dict[str, list[str]]:
    """Read the extras table, which ends at the ``[all]`` row.

    Args:
        page (str): File name under ``docs/``.

    Returns:
        dict[str, list[str]]: Extra → the requirements its row names.
    """
    text = (ROOT / "docs" / page).read_text(encoding="utf-8")
    rows: dict[str, list[str]] = {}
    for extra, pulls in ROW.findall(text):
        rows[extra] = re.findall(r"`([A-Za-z][^`]*)`", pulls)
        if extra == "all":
            break
    return rows


def resolve(requirements: Iterable[str]) -> tuple[set[str], set[str]]:
    """Follow requirements through the metadata of what is installed.

    Args:
        requirements (Iterable[str]): Requirement strings.

    Returns:
        tuple[set[str], set[str]]: The distributions reached, and each
        ``name[extra]`` that names an extra the distribution does not declare.
    """
    seen: set[tuple[str, str]] = set()
    unknown: set[str] = set()
    pending = [Requirement(item) for item in requirements]
    while pending:
        requirement = pending.pop()
        name = canonicalize_name(requirement.name)
        for extra in {"", *requirement.extras}:
            if (name, extra) in seen:
                continue
            seen.add((name, extra))
            declared = metadata.metadata(name).get_all("Provides-Extra") or []
            if extra and canonicalize_name(extra) not in map(
                canonicalize_name, declared
            ):
                unknown.add(f"{name}[{extra}]")
            for line in metadata.requires(name) or []:
                child = Requirement(line)
                if child.marker is None or child.marker.evaluate({"extra": extra}):
                    pending.append(child)
    return {name for name, _ in seen}, unknown


@pytest.mark.parametrize("page", PAGES)
def test_the_table_lists_every_extra(page: str) -> None:
    assert set(promised(page)) == set(EXTRAS)


@pytest.mark.parametrize("extra", sorted(EXTRAS))
def test_the_extra_installs_what_the_page_names(extra: str) -> None:
    installed, unknown = resolve([*BASE, *EXTRAS[extra]])
    assert unknown == set()
    for page in PAGES:
        named = {
            canonicalize_name(Requirement(item).name) for item in promised(page)[extra]
        }
        assert named <= installed, page


def test_the_guard_fires_on_a_renamed_extra() -> None:
    """The form no installer refuses: the extra on the other side is gone."""
    installed, unknown = resolve(["tempest-common[pdf-gone]"])
    assert unknown == {"tempest-common[pdf-gone]"}
    assert "weasyprint" not in installed

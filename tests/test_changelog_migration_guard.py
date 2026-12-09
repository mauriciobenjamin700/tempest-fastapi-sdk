"""Guard: a CHANGELOG entry that marks a break carries its migration.

The CHANGELOG marks a breaking change with bold prose that starts with
``**Quebra`` (``**Quebra quem fazia `except S3Error`**``, ``**Quebra de
tipo**``, ``**Quebra compatibilidade:**``). Until #1065 the migration lived
wherever the author put it, sometimes in the same sentence, sometimes
nowhere, and a consumer upgrading across several releases had to read every
entry to find what to change.

The rule: an entry (a top-level ``- `` bullet with its indented lines, or a
loose paragraph) whose text contains ``**Quebra`` also contains a line that
starts with ``**Migração:**``, saying what to change in the calling code::

    - **`AsyncMinIOClient` não deixa mais vazar `S3Error`** (#852). ...
      **Quebra quem fazia `except S3Error`.**
      **Migração:** troque por `except StorageException` e leia `s3_code`.

The marker inside inline code is a mention, not a break, so an entry that
describes the rule itself does not trip it.

It applies to ``[Unreleased]`` and to every release after
``MIGRATION_RULE_AFTER``; the history before the rule is not rewritten.

Blind spot: a break written without the ``**Quebra`` marker, and a
``**Migração:**`` line that says nothing useful — both are editorial
judgement, read in review.
"""

from __future__ import annotations

import re
from pathlib import Path

CHANGELOG: Path = Path(__file__).resolve().parents[1] / "CHANGELOG.md"
"""The changelog the guard reads."""

BREAK_MARKER: str = "**Quebra"
"""Prose that marks an entry as breaking."""

MIGRATION_MARKER: re.Pattern[str] = re.compile(r"^\s*(?:- )?\*\*Migração:\*\*\s*\S")
"""A line that opens the migration of a breaking entry, followed by text."""

MIGRATION_RULE_AFTER: tuple[int, int, int] = (0, 389, 0)
"""Releases newer than this one, and ``[Unreleased]``, follow the rule."""

_CODE_SPAN: re.Pattern[str] = re.compile(r"`[^`]*`")
"""Inline code, stripped before looking for the marker: an entry that only
*names* the marker (``describes the `**Quebra` rule``) is not breaking."""

_HEADING: re.Pattern[str] = re.compile(r"^## \[(?P<name>[^\]]+)\]")
"""A release heading: ``## [Unreleased]`` or ``## [X.Y.Z] — date``."""


def _governed(name: str) -> bool:
    """Tell whether a release section follows the migration rule.

    Args:
        name (str): The text inside the heading's brackets.

    Returns:
        bool: ``True`` for ``Unreleased`` and versions after the cut-off.
    """
    if name == "Unreleased":
        return True
    parts = name.split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        return False
    return (int(parts[0]), int(parts[1]), int(parts[2])) > MIGRATION_RULE_AFTER


def sections(text: str) -> dict[str, list[str]]:
    """Split a changelog into its release sections.

    Args:
        text (str): The changelog.

    Returns:
        dict[str, list[str]]: Heading name to the lines under it.
    """
    found: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        match = _HEADING.match(line)
        if match:
            current = found.setdefault(match.group("name"), [])
            continue
        if current is not None:
            current.append(line)
    return found


def entries(lines: list[str]) -> list[list[str]]:
    """Group a section's lines into entries.

    A ``- `` bullet at column 0, a ``#`` heading, or an unindented line after
    a blank line opens an entry; every other line continues the current one.

    Args:
        lines (list[str]): The section body.

    Returns:
        list[list[str]]: The entries, each a list of lines.
    """
    grouped: list[list[str]] = []
    previous_blank = True
    for line in lines:
        opens = line.startswith(("- ", "#")) or (
            previous_blank and bool(line) and not line[0].isspace()
        )
        if opens or not grouped:
            grouped.append([])
        grouped[-1].append(line)
        previous_blank = not line.strip()
    return grouped


def violations(text: str) -> list[str]:
    """List the breaking entries of governed sections with no migration line.

    Args:
        text (str): The changelog.

    Returns:
        list[str]: ``[section] first line of the entry`` per violation.
    """
    problems: list[str] = []
    for name, body in sections(text).items():
        if not _governed(name):
            continue
        for entry in entries(body):
            joined = _CODE_SPAN.sub("", "\n".join(entry))
            if BREAK_MARKER not in joined:
                continue
            if not any(MIGRATION_MARKER.match(line) for line in entry):
                problems.append(f"[{name}] {entry[0].strip()}")
    return problems


SHIPPED_0_389_0: str = """\
### Changed

- **`AsyncMinIOClient` não deixa mais vazar `minio.error.S3Error`** (#852).
  Todo método traduz `S3Error` para exceções novas do SDK.
  `503` (`MaxRetryError`). **Quebra quem fazia `except S3Error`**: troque por
  `except StorageException` (ou `FileNotFoundError` para chave ausente) e
  leia `s3_code` no lugar de `code`.
- O log da área de indicadores que falha sai agora pelo logger
  `tempest_fastapi_sdk.admin.metrics_page`.
"""
"""The 0.389.0 entry that motivated the rule, cut down: break marked, no
``**Migração:**`` line."""


def _changelog(unreleased: str, released: str = "") -> str:
    """Build a changelog with the given ``[Unreleased]`` and 0.389.0 bodies.

    Args:
        unreleased (str): Body of ``[Unreleased]``.
        released (str): Body of ``[0.389.0]``.

    Returns:
        str: The changelog text.
    """
    return (
        "# Changelog\n\n## [Unreleased]\n\n"
        f"{unreleased}\n## [0.389.0] — 2026-12-07\n\n{released}"
    )


class TestChangelog:
    def test_breaking_entries_carry_a_migration(self) -> None:
        assert violations(CHANGELOG.read_text(encoding="utf-8")) == []

    def test_unreleased_section_exists(self) -> None:
        assert "Unreleased" in sections(CHANGELOG.read_text(encoding="utf-8"))


class TestGuardFires:
    def test_the_shipped_shape_fails_in_unreleased(self) -> None:
        assert violations(_changelog(SHIPPED_0_389_0)) == [
            "[Unreleased] - **`AsyncMinIOClient` não deixa mais vazar "
            "`minio.error.S3Error`** (#852)."
        ]

    def test_a_future_release_is_governed(self) -> None:
        text = _changelog("").replace(
            "## [0.389.0]",
            f"## [0.390.0] — 2026-12-10\n\n{SHIPPED_0_389_0}\n## [0.389.0]",
        )
        assert len(violations(text)) == 1

    def test_history_is_not_rewritten(self) -> None:
        assert violations(_changelog("", SHIPPED_0_389_0)) == []

    def test_migration_line_satisfies_the_rule(self) -> None:
        fixed = SHIPPED_0_389_0.replace(
            "- O log",
            "  **Migração:** troque `except S3Error` por `except StorageException`.\n"
            "- O log",
        )
        assert violations(_changelog(fixed)) == []

    def test_migration_in_another_entry_does_not_count(self) -> None:
        moved = SHIPPED_0_389_0 + "  **Migração:** troque o import.\n"
        assert violations(_changelog(moved)) == [
            "[Unreleased] - **`AsyncMinIOClient` não deixa mais vazar "
            "`minio.error.S3Error`** (#852)."
        ]

    def test_empty_migration_line_fails(self) -> None:
        empty = SHIPPED_0_389_0.replace("- O log", "  **Migração:**\n- O log")
        assert len(violations(_changelog(empty))) == 1

    def test_loose_paragraph_is_an_entry(self) -> None:
        paragraph = "Texto solto. **Quebra compatibilidade** para quem usava X.\n"
        assert violations(_changelog(paragraph)) == [
            "[Unreleased] Texto solto. **Quebra compatibilidade** para quem usava X."
        ]

    def test_marker_inside_inline_code_is_only_a_mention(self) -> None:
        mention = "- **Guard novo** exige migração em entrada marcada com `**Quebra`.\n"
        assert violations(_changelog(mention)) == []

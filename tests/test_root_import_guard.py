"""Guard: nothing in the repository imports a non-core name from the root.

Since 1.0.0 ``tempest_fastapi_sdk`` resolves only the core
(``tempest_fastapi_sdk._root_exports.CORE_NAMES``); every other name comes
from the subpackage of its domain (#1085). From 0.392.0 a root import of
one warned with ``TempestDeprecationWarning``; since 1.0.0 it raises
``ImportError``. A doc example, a README snippet or a ``tempest new``
template that still writes ``from tempest_fastapi_sdk import
UserAuthService`` teaches an import that fails, and an SDK module or test
that does it fails at import time. The names are the ones the 0.x root
resolved (``tests/_root_names.py``).

Scanned: every ``.py`` of ``tempest_fastapi_sdk/`` (docstrings and code
strings included, since the CLI writes code from them), the CLI templates
and the package's ``.md`` files, ``tests/``, ``docs/**/*.md``,
``README.md``, ``mkdocs_hooks/`` and ``scripts/``. Two forms count:

- ``from tempest_fastapi_sdk import ...`` naming a non-core name, on one
  line or parenthesized across lines, anywhere on the line (prose in
  backticks, a doctest, a string literal);
- ``tempest_fastapi_sdk.<Name>`` with ``Name`` a non-core root name (a
  docstring cross-reference, a ``monkeypatch.setattr`` target, an
  ``autorefs`` link).

A file that uses a removed root name on purpose is listed in
:data:`ALLOWED_FILES` with the reason; an entry whose file no longer has a
hit fails as stale.

Blind spot: ``import tempest_fastapi_sdk as sdk`` followed by
``sdk.UserAuthService`` (the alias is not resolved), ``getattr`` with a
computed name, ``monkeypatch.setattr(tempest_fastapi_sdk, "X", ...)`` with
the name as a separate argument (two scaffold tests patched
``configure_logging`` that way; the suite's error filter caught them),
and the root's own ``__init__.py`` / ``_root_exports.py``, which define
the names.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from tests._root_names import former_root_names

ROOT: Path = Path(__file__).resolve().parent.parent
"""Repository root."""

DEPRECATED_ROOT_NAMES: frozenset[str] = former_root_names()
"""Names the 0.x root resolved besides the core; 1.0.0 removed them."""

SKIPPED_FILES: frozenset[str] = frozenset(
    {
        "tempest_fastapi_sdk/__init__.py",
        "tempest_fastapi_sdk/_root_exports.py",
    }
)
"""The files that define the root names, not import them."""

ALLOWED_FILES: dict[str, str] = {
    "tests/core/test_root_surface.py": (
        "imports UserAuthService and PasswordUtils from the root on purpose, "
        "to check the error and that the type checker refuses it"
    ),
    "tests/test_root_import_guard.py": "the firing samples of this guard",
    "docs/deprecation.md": (
        "quotes the warning 0.392.0 printed for a root import 1.0.0 removed"
    ),
    "docs/deprecation.en.md": (
        "quotes the warning 0.392.0 printed for a root import 1.0.0 removed"
    ),
    "docs/migration/1-0.md": (
        "the 1.0 migration guide shows the old root import, the warning and "
        "the error it gives and the diff that replaces it"
    ),
    "docs/migration/1-0.en.md": (
        "the 1.0 migration guide shows the old root import, the warning and "
        "the error it gives and the diff that replaces it"
    ),
    "tempest_fastapi_sdk/mypy.py": (
        "METADATA_KEY 'tempest_fastapi_sdk.enum_values' is a mypy metadata "
        "key, not a reference to the enum_values function"
    ),
}
"""File → why it may name a removed root name."""

_IMPORT_RE: re.Pattern[str] = re.compile(
    r"from tempest_fastapi_sdk import (\((?:[^)]*)\)|[^\n]*)"
)
_ATTR_RE: re.Pattern[str] = re.compile(r"(?<![\w.])tempest_fastapi_sdk\.(\w+)")
_NAME_RE: re.Pattern[str] = re.compile(r"[A-Za-z_]\w*")


def scanned_files(root: Path) -> list[Path]:
    """List the files the guard reads.

    Args:
        root (Path): Repository root.

    Returns:
        list[Path]: The files, sorted.
    """
    patterns: Iterable[str] = (
        "tempest_fastapi_sdk/**/*.py",
        "tempest_fastapi_sdk/**/*.tmpl",
        "tempest_fastapi_sdk/**/*.md",
        "tests/**/*.py",
        "docs/**/*.md",
        "mkdocs_hooks/**/*.py",
        "scripts/**/*.py",
    )
    found = {path for pattern in patterns for path in root.glob(pattern)}
    found.add(root / "README.md")
    return sorted(
        path
        for path in found
        if path.is_file() and path.relative_to(root).as_posix() not in SKIPPED_FILES
    )


def _imported_names(body: str) -> list[str]:
    """Return the names a ``from tempest_fastapi_sdk import`` body imports.

    Args:
        body (str): What follows ``import``: one line, or a parenthesized
            group that may span lines, doctest prompts, string literals or
            the ``@@if extra@@`` / ``@@endif@@`` markers of a ``tempest new``
            template (read as a name, ``if`` hid the next one, and the
            ``resources.py`` template shipped importing ``EmailUtils`` and
            ``AsyncMinIOClient`` from the root into 1.0.0's branch).

    Returns:
        list[str]: The imported names, aliases (``as x``) dropped.
    """
    if not body.startswith("("):
        body = re.split(r"[\"'`#]|\\n", body, maxsplit=1)[0]
    body = re.sub(r"@@[^@\n]*@@", " ", body)
    cleaned = re.sub(r"\\n|\.\.\.|>>>|#[^\n]*|[\"'()]", " ", body)
    names: list[str] = []
    for chunk in cleaned.split(","):
        match = _NAME_RE.search(chunk)
        if match:
            names.append(match.group(0))
    return names


def root_import_hits(text: str, deprecated: frozenset[str]) -> list[str]:
    """Find the deprecated root names a text imports or references.

    Args:
        text (str): The file contents.
        deprecated (frozenset[str]): The root names that warn.

    Returns:
        list[str]: ``"<line>: <name>"`` per hit, in file order.
    """
    hits: list[tuple[int, str]] = []
    for match in _IMPORT_RE.finditer(text):
        line = text.count("\n", 0, match.start()) + 1
        hits += [
            (line, name)
            for name in _imported_names(match.group(1))
            if name in deprecated
        ]
    for match in _ATTR_RE.finditer(text):
        if match.group(1) in deprecated:
            hits.append((text.count("\n", 0, match.start()) + 1, match.group(1)))
    return [f"{line}: {name}" for line, name in sorted(set(hits))]


def repository_hits(root: Path, deprecated: frozenset[str]) -> dict[str, list[str]]:
    """Scan the repository for root imports of deprecated names.

    Args:
        root (Path): Repository root.
        deprecated (frozenset[str]): The root names that warn.

    Returns:
        dict[str, list[str]]: Relative path → its hits, for files with any.
    """
    found: dict[str, list[str]] = {}
    for path in scanned_files(root):
        hits = root_import_hits(path.read_text(encoding="utf-8"), deprecated)
        if hits:
            found[path.relative_to(root).as_posix()] = hits
    return found


class TestRepository:
    def test_nothing_imports_a_deprecated_root_name(self) -> None:
        found = repository_hits(ROOT, DEPRECATED_ROOT_NAMES)
        offending = {
            path: hits for path, hits in found.items() if path not in ALLOWED_FILES
        }
        assert offending == {}, (
            "import these names from their subpackage "
            "(docs/migration/1-0.md lists each one): "
            f"{offending}"
        )

    def test_every_allowed_file_still_needs_its_entry(self) -> None:
        found = repository_hits(ROOT, DEPRECATED_ROOT_NAMES)
        assert sorted(set(ALLOWED_FILES) - set(found)) == []

    def test_the_scan_reaches_every_area(self) -> None:
        scanned = {p.relative_to(ROOT).parts[0] for p in scanned_files(ROOT)}
        assert {"tempest_fastapi_sdk", "tests", "docs", "README.md"} <= scanned


SAMPLE_NAMES: frozenset[str] = frozenset({"UserAuthService", "PasswordUtils"})
"""Two removed root names for the firing tests."""


class TestGuardFires:
    def test_a_one_line_import_is_caught(self) -> None:
        text = "from tempest_fastapi_sdk import BaseModel, UserAuthService\n"
        assert root_import_hits(text, SAMPLE_NAMES) == ["1: UserAuthService"]

    def test_a_parenthesized_import_is_caught(self) -> None:
        text = (
            "x = 1\n"
            "from tempest_fastapi_sdk import (\n"
            "    BaseModel,\n"
            "    PasswordUtils as PU,\n"
            ")\n"
        )
        assert root_import_hits(text, SAMPLE_NAMES) == ["2: PasswordUtils"]

    def test_a_templated_import_is_caught(self) -> None:
        text = (
            "from tempest_fastapi_sdk import (\n"
            "    BaseModel,\n"
            "@@if email@@\n"
            "    PasswordUtils,\n"
            "@@endif@@\n"
            ")\n"
        )
        assert root_import_hits(text, SAMPLE_NAMES) == ["1: PasswordUtils"]

    def test_a_doc_prose_mention_is_caught(self) -> None:
        text = "Use it (`from tempest_fastapi_sdk import PasswordUtils`).\n"
        assert root_import_hits(text, SAMPLE_NAMES) == ["1: PasswordUtils"]

    def test_a_doctest_is_caught(self) -> None:
        text = "    >>> from tempest_fastapi_sdk import UserAuthService\n"
        assert root_import_hits(text, SAMPLE_NAMES) == ["1: UserAuthService"]

    def test_a_code_string_is_caught(self) -> None:
        """The form ``openapi_fix.HELPER_IMPORT`` wrote into a user's file."""
        text = 'HELPER = "from tempest_fastapi_sdk import PasswordUtils"\n'
        assert root_import_hits(text, SAMPLE_NAMES) == ["1: PasswordUtils"]

    def test_a_multi_line_code_string_is_caught(self) -> None:
        text = (
            '    "from tempest_fastapi_sdk import (\\n"\n'
            '    "    BaseModel,\\n"\n'
            '    "    UserAuthService,\\n"\n'
            '    ")\\n"\n'
        )
        assert root_import_hits(text, SAMPLE_NAMES) == ["1: UserAuthService"]

    def test_an_attribute_reference_is_caught(self) -> None:
        text = 'monkeypatch.setattr("tempest_fastapi_sdk.PasswordUtils", Fake)\n'
        assert root_import_hits(text, SAMPLE_NAMES) == ["1: PasswordUtils"]

    def test_core_and_subpackage_paths_pass(self) -> None:
        text = (
            "from tempest_fastapi_sdk import BaseModel\n"
            "from tempest_fastapi_sdk.auth import UserAuthService\n"
            ":class:`~tempest_fastapi_sdk.utils.PasswordUtils`\n"
        )
        assert root_import_hits(text, SAMPLE_NAMES) == []

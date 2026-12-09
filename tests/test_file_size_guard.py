"""Guard: no Python file of the package or the suite grows past 1000 lines (#1064).

On 2026-12-07 (``main`` at ``86f84e57``) 37 hand-written modules of the
package and 11 test files were above 1000 lines; ``admin/router.py`` alone
had 8491. A file that size is expensive to review and to change, and it
conflicts more between parallel PRs. #1064 split ``admin/router.py`` into
the ``admin/_router_*`` and ``admin/_routes_*`` modules and put the rest
behind this ratchet.

:data:`MAX_LINES` is the ceiling for a file not listed in
:data:`OVERSIZED_FILES`. A listed file is pinned to its exact line count:

- a file not listed that passes the ceiling fails;
- a listed file that grows fails;
- a listed file that shrinks fails too, asking for its number to go down,
  so the room it freed cannot be spent again later;
- an entry for a file that no longer exists, or that is back at or under
  the ceiling, fails as stale.

Generated modules (``Do not edit by hand`` in the module docstring, the
same marker :mod:`tests.test_enum_suffix_guard` reads) are exempt: their
size follows the provider's spec.

The guard proves it fires: the ``TestGuardFires`` cases run the same check
against a synthetic tree in ``tmp_path`` holding each of the four shapes.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT: Path = Path(__file__).resolve().parents[1]

SCANNED_DIRS: tuple[str, ...] = ("tempest_fastapi_sdk", "tests")
"""Directories under the repository root whose ``.py`` files are measured."""

MAX_LINES: int = 1000
"""Ceiling, in lines, for a Python file not in :data:`OVERSIZED_FILES`."""

GENERATED_MARKER: str = "Do not edit by hand"
"""Phrase in the module docstring of every generated module."""

OVERSIZED_FILES: dict[str, int] = {
    "tempest_fastapi_sdk/__init__.py": 4630,
    "tempest_fastapi_sdk/admin/config.py": 1459,
    "tempest_fastapi_sdk/admin/storage.py": 1072,
    "tempest_fastapi_sdk/api/handlers.py": 1333,
    "tempest_fastapi_sdk/api/oauth.py": 1190,
    "tempest_fastapi_sdk/api/routers/logs.py": 1025,
    "tempest_fastapi_sdk/auth/pages.py": 1160,
    "tempest_fastapi_sdk/auth/router.py": 2799,
    "tempest_fastapi_sdk/auth/schemas.py": 1520,
    "tempest_fastapi_sdk/auth/service.py": 5134,
    "tempest_fastapi_sdk/chat/service.py": 1752,
    "tempest_fastapi_sdk/cli/layer_lint.py": 3081,
    "tempest_fastapi_sdk/cli/main.py": 1424,
    "tempest_fastapi_sdk/cli/openapi_errors.py": 1456,
    "tempest_fastapi_sdk/cli/user.py": 2721,
    "tempest_fastapi_sdk/db/enum_migrations.py": 2707,
    "tempest_fastapi_sdk/db/migrations.py": 1576,
    "tempest_fastapi_sdk/db/repository.py": 3576,
    "tempest_fastapi_sdk/genai/anthropic.py": 1145,
    "tempest_fastapi_sdk/genai/hardware.py": 1087,
    "tempest_fastapi_sdk/genai/openai_compat.py": 1246,
    "tempest_fastapi_sdk/genai/pipeline.py": 1064,
    "tempest_fastapi_sdk/genai/text.py": 1741,
    "tempest_fastapi_sdk/integrations/payment/adapters/mercado_pago.py": 1474,
    "tempest_fastapi_sdk/modelops/monitoring.py": 1235,
    "tempest_fastapi_sdk/modelops/quantize.py": 1143,
    "tempest_fastapi_sdk/openapi/parse.py": 2082,
    "tempest_fastapi_sdk/queue/broker.py": 1854,
    "tempest_fastapi_sdk/rooms/registry.py": 1019,
    "tempest_fastapi_sdk/settings/mixins.py": 6256,
    "tempest_fastapi_sdk/spreadsheet/reader.py": 1052,
    "tempest_fastapi_sdk/storage/local_client.py": 1849,
    "tempest_fastapi_sdk/storage/minio_client.py": 1621,
    "tempest_fastapi_sdk/tasks/jobs.py": 1308,
    "tempest_fastapi_sdk/tasks/queue.py": 1872,
    "tempest_fastapi_sdk/testing/fakes/mercado_pago/orders_api.py": 1039,
    "tempest_fastapi_sdk/utils/__init__.py": 1005,
    "tempest_fastapi_sdk/utils/email.py": 1030,
    "tests/auth/test_mfa.py": 1364,
    "tests/auth/test_oauth_login.py": 1122,
    "tests/auth/test_service.py": 1750,
    "tests/chat/test_messenger.py": 1621,
    "tests/cli/test_layer_lint.py": 1017,
    "tests/cli/test_user.py": 1843,
    "tests/integrations/payment/adapters/test_mercado_pago_adapter.py": 1120,
    "tests/integrations/payment/adapters/test_openpix_adapter_wire.py": 1145,
    "tests/openapi/test_generate.py": 1101,
    "tests/openapi/test_parse.py": 1344,
    "tests/storage/test_minio_client.py": 1071,
}
"""Files above :data:`MAX_LINES`, keyed by path from the repository root.

Value: the exact line count the file may have. Splitting a file removes its
entry; shrinking one lowers its number; growing one is not an option.
"""


def is_generated(source: str) -> bool:
    """Whether a module is generated code.

    Args:
        source (str): The module's source text.

    Returns:
        bool: ``True`` when its docstring carries :data:`GENERATED_MARKER`.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    return GENERATED_MARKER in (ast.get_docstring(tree) or "")


def file_lines(root: Path, dirs: tuple[str, ...]) -> dict[str, int]:
    """Count the lines of every hand-written ``.py`` file under ``dirs``.

    Args:
        root (Path): The repository root.
        dirs (tuple[str, ...]): Directories under ``root`` to scan.

    Returns:
        dict[str, int]: POSIX path relative to ``root`` to its line count;
        generated modules are left out.
    """
    counts: dict[str, int] = {}
    for directory in dirs:
        for path in (root / directory).rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            if is_generated(source):
                continue
            counts[path.relative_to(root).as_posix()] = len(source.splitlines())
    return counts


def size_violations(
    root: Path, dirs: tuple[str, ...], limit: int, registered: dict[str, int]
) -> list[str]:
    """List every way the tree breaks the ratchet.

    Args:
        root (Path): The repository root.
        dirs (tuple[str, ...]): Directories under ``root`` to scan.
        limit (int): The ceiling for a file not in ``registered``.
        registered (dict[str, int]): Pinned line count per oversized file.

    Returns:
        list[str]: One message per violation, sorted; empty when the tree
        matches the registry.
    """
    counts = file_lines(root, dirs)
    problems: list[str] = []
    for path, lines in counts.items():
        pinned = registered.get(path)
        if pinned is None:
            if lines > limit:
                problems.append(
                    f"{path}: {lines} lines, above the {limit}-line ceiling; "
                    "split it by responsibility"
                )
        elif lines > pinned:
            problems.append(
                f"{path}: grew from {pinned} to {lines} lines; split it instead"
            )
        elif lines < pinned and lines > limit:
            problems.append(
                f"{path}: shrank from {pinned} to {lines} lines; "
                f"lower its entry in OVERSIZED_FILES to {lines}"
            )
    for path, pinned in registered.items():
        lines_now = counts.get(path)
        if lines_now is None:
            problems.append(f"{path}: stale entry ({pinned}), file no longer exists")
        elif lines_now <= limit:
            problems.append(
                f"{path}: stale entry ({pinned}), now {lines_now} lines, "
                f"at or under the {limit}-line ceiling; remove it"
            )
    return sorted(problems)


def test_the_tree_matches_the_ratchet() -> None:
    """Every file fits the ceiling or exactly matches its pinned count."""
    problems = size_violations(ROOT, SCANNED_DIRS, MAX_LINES, OVERSIZED_FILES)
    assert problems == [], "\n".join(problems)


def test_admin_router_is_off_the_list() -> None:
    """``admin/router.py`` (8491 lines before #1064) stays under the ceiling."""
    assert "tempest_fastapi_sdk/admin/router.py" not in OVERSIZED_FILES


def _write(root: Path, relative: str, lines: int, docstring: str = "Module.") -> None:
    """Write a Python file of exactly ``lines`` lines.

    Args:
        root (Path): The synthetic repository root.
        relative (str): The file path under ``root``.
        lines (int): How many lines the file has, docstring included.
        docstring (str): The module docstring (one line).
    """
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    body = [f'"""{docstring}"""'] + [f"X_{i} = {i}" for i in range(lines - 1)]
    path.write_text("\n".join(body) + "\n", encoding="utf-8")


class TestGuardFires:
    """The check reports each shape on a synthetic tree, with a ceiling of 10."""

    def test_new_file_over_the_ceiling(self, tmp_path: Path) -> None:
        """An unlisted file one line over the ceiling fails.

        Args:
            tmp_path (Path): The synthetic repository root.
        """
        _write(tmp_path, "pkg/big.py", 11)
        _write(tmp_path, "pkg/small.py", 10)
        problems = size_violations(tmp_path, ("pkg",), 10, {})
        assert problems == [
            "pkg/big.py: 11 lines, above the 10-line ceiling; "
            "split it by responsibility"
        ]

    def test_registered_file_that_grows(self, tmp_path: Path) -> None:
        """A listed file one line over its pinned count fails.

        Args:
            tmp_path (Path): The synthetic repository root.
        """
        _write(tmp_path, "pkg/big.py", 21)
        problems = size_violations(tmp_path, ("pkg",), 10, {"pkg/big.py": 20})
        assert problems == ["pkg/big.py: grew from 20 to 21 lines; split it instead"]

    def test_registered_file_that_shrinks(self, tmp_path: Path) -> None:
        """A listed file under its pinned count asks for a lower number.

        Args:
            tmp_path (Path): The synthetic repository root.
        """
        _write(tmp_path, "pkg/big.py", 19)
        problems = size_violations(tmp_path, ("pkg",), 10, {"pkg/big.py": 20})
        assert problems == [
            "pkg/big.py: shrank from 20 to 19 lines; "
            "lower its entry in OVERSIZED_FILES to 19"
        ]

    def test_entry_for_a_missing_file(self, tmp_path: Path) -> None:
        """An entry whose file is gone is stale.

        Args:
            tmp_path (Path): The synthetic repository root.
        """
        (tmp_path / "pkg").mkdir()
        problems = size_violations(tmp_path, ("pkg",), 10, {"pkg/gone.py": 20})
        assert problems == ["pkg/gone.py: stale entry (20), file no longer exists"]

    def test_entry_for_a_file_back_under_the_ceiling(self, tmp_path: Path) -> None:
        """An entry whose file now fits the ceiling is stale.

        Args:
            tmp_path (Path): The synthetic repository root.
        """
        _write(tmp_path, "pkg/split.py", 10)
        problems = size_violations(tmp_path, ("pkg",), 10, {"pkg/split.py": 20})
        assert problems == [
            "pkg/split.py: stale entry (20), now 10 lines, "
            "at or under the 10-line ceiling; remove it"
        ]

    def test_generated_module_is_exempt(self, tmp_path: Path) -> None:
        """A generated module over the ceiling passes; the same file by hand fails.

        Args:
            tmp_path (Path): The synthetic repository root.
        """
        _write(tmp_path, "pkg/gen.py", 50, docstring=f"Spec. {GENERATED_MARKER}.")
        assert size_violations(tmp_path, ("pkg",), 10, {}) == []
        _write(tmp_path, "pkg/gen.py", 50)
        assert len(size_violations(tmp_path, ("pkg",), 10, {})) == 1

    def test_matching_tree_passes(self, tmp_path: Path) -> None:
        """A listed file at its exact count and small files pass.

        Args:
            tmp_path (Path): The synthetic repository root.
        """
        _write(tmp_path, "pkg/big.py", 20)
        _write(tmp_path, "tests/test_x.py", 5)
        registered = {"pkg/big.py": 20}
        assert size_violations(tmp_path, ("pkg", "tests"), 10, registered) == []

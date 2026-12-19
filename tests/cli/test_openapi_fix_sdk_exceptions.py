"""``openapi-errors --fix`` imports SDK exceptions and never writes a bare name.

#1094: a route raising ``ConflictException`` (or the upload exceptions) from
the SDK was reported as ``undocumented``, and ``--fix`` wrote the name into
``error_responses(...)`` without an import. The router then failed with
``NameError`` on import, the run exited ``0`` and the summary read as
success. Two defects stacked: the import lookup only knew project classes,
and the decorator insertion happened before the lookup could fail.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from tempest_fastapi_sdk.cli.main import app
from tempest_fastapi_sdk.cli.openapi_fix import (
    SDK_EXCEPTIONS_MODULE,
    sdk_exception_names,
)

SDK_SERVICE = '''"""Legal service."""

from tempest_fastapi_sdk.exceptions import ConflictException, FileTooLargeException


class LegalService:
    """Business logic for legal documents."""

    async def accept(self, document_type: str) -> None:
        """Accept a document.

        Raises:
            ConflictException: If it was already accepted.
            FileTooLargeException: If the signed copy is too big.
        """
        raise ConflictException()
'''

ROUTER = '''"""Legal routes."""

from fastapi import APIRouter

from src.services.legal import LegalService

router = APIRouter(prefix="/api/legal")


@router.post("/{document_type}/accept")
async def accept(document_type: str) -> dict[str, str]:
    """Accept a document."""
    await LegalService().accept(document_type)
    return {}
'''

ROUTER_WITH_SDK_IMPORT = '''"""Legal routes."""

from fastapi import APIRouter
from tempest_fastapi_sdk.exceptions import NotFoundException

from src.services.legal import LegalService

router = APIRouter(prefix="/api/legal")


@router.post("/{document_type}/accept")
async def accept(document_type: str) -> dict[str, str]:
    """Accept a document."""
    if not document_type:
        raise NotFoundException()
    await LegalService().accept(document_type)
    return {}
'''

PROJECT_CONFLICT = '''"""Project exceptions."""

from tempest_fastapi_sdk.exceptions import AppException


class ConflictException(AppException):
    """The project's own conflict, shadowing the SDK's."""

    code: str = "PROJECT_CONFLICT"
    status_code: int = 409
'''

PROJECT_SERVICE = '''"""Legal service."""

from src.core.exceptions import ConflictException


class LegalService:
    """Business logic for legal documents."""

    async def accept(self, document_type: str) -> None:
        """Accept a document.

        Raises:
            ConflictException: If it was already accepted.
        """
        raise ConflictException()
'''


def _git(root: Path, *args: str) -> None:
    """Run a git command inside ``root``.

    Args:
        root (Path): Repository directory.
        *args (str): Command arguments after ``git``.
    """
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


def _project(root: Path, files: dict[str, str]) -> Path:
    """Write a committed miniature service.

    Args:
        root (Path): Where to build it.
        files (dict[str, str]): Relative path to contents. Every directory
            on the way gets an empty ``__init__.py`` so the router imports.

    Returns:
        Path: The project root, a clean git repository.
    """
    for relative, contents in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(contents, encoding="utf-8")
    for directory in [p for p in (root / "src").rglob("*") if p.is_dir()] + [
        root / "src"
    ]:
        init = directory / "__init__.py"
        if not init.exists():
            init.write_text("", encoding="utf-8")
    (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    _git(root, "init", "-q", ".")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    return root


def _fix(root: Path, monkeypatch: pytest.MonkeyPatch, *args: str) -> Result:
    """Run ``tempest openapi-errors --fix`` with ``root`` as the cwd.

    Args:
        root (Path): Project root.
        monkeypatch (pytest.MonkeyPatch): Used to chdir.
        *args (str): Extra CLI arguments.

    Returns:
        Result: The CLI result, exit code and output.
    """
    monkeypatch.chdir(root)
    return CliRunner().invoke(app, ["openapi-errors", "--fix", *args])


def _import_in_subprocess(root: Path, module: str) -> subprocess.CompletedProcess[str]:
    """Import ``module`` in a fresh interpreter rooted at ``root``.

    Args:
        root (Path): Working directory, put first on ``sys.path``.
        module (str): Dotted module to import.

    Returns:
        subprocess.CompletedProcess[str]: The finished child.
    """
    return subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


ROUTER_PATH: str = "src/api/routers/legal.py"


class TestSdkExceptionNames:
    """The SDK names ``--fix`` may import come from the public package."""

    def test_holds_the_exceptions_of_the_issue(self) -> None:
        """The three exceptions #1094 reported are importable."""
        names = sdk_exception_names()
        assert {
            "ConflictException",
            "FileTooLargeException",
            "InvalidFileTypeException",
        } <= names

    def test_skips_what_is_not_an_exception(self) -> None:
        """Constants and factories the package exports are not offered."""
        names = sdk_exception_names()
        assert "conflict_exception" not in names
        assert "DEFAULT_LOCALE" not in names

    def test_every_name_imports_from_the_package(self) -> None:
        """Each name resolves on the package the import line points at."""
        package = importlib.import_module(SDK_EXCEPTIONS_MODULE)
        for name in sdk_exception_names():
            assert issubclass(getattr(package, name), BaseException), name


class TestSdkException:
    """A route raising an SDK exception gets a working import."""

    def test_imports_from_the_public_package(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The import names ``tempest_fastapi_sdk.exceptions``, not a submodule."""
        root = _project(
            tmp_path,
            {"src/services/legal.py": SDK_SERVICE, ROUTER_PATH: ROUTER},
        )
        result = _fix(root, monkeypatch)
        source = (root / ROUTER_PATH).read_text(encoding="utf-8")
        assert result.exit_code == 0, result.output
        assert (
            "from tempest_fastapi_sdk.exceptions import "
            "ConflictException, FileTooLargeException"
        ) in source
        assert "error_responses(ConflictException, FileTooLargeException)" in source

    def test_router_imports_after_the_fix(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Regression of #1094: the rewritten router imports in a new process.

        Before the fix the same scenario ended in ``NameError: name
        'ConflictException' is not defined`` on this import.
        """
        root = _project(
            tmp_path,
            {"src/services/legal.py": SDK_SERVICE, ROUTER_PATH: ROUTER},
        )
        _fix(root, monkeypatch)
        child = _import_in_subprocess(root, "src.api.routers.legal")
        assert child.returncode == 0, child.stderr

    def test_joins_an_existing_import_block(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A file already importing from the SDK package gains no second line."""
        root = _project(
            tmp_path,
            {
                "src/services/legal.py": SDK_SERVICE,
                ROUTER_PATH: ROUTER_WITH_SDK_IMPORT,
            },
        )
        _fix(root, monkeypatch)
        source = (root / ROUTER_PATH).read_text(encoding="utf-8")
        assert source.count("from tempest_fastapi_sdk.exceptions import") == 1
        assert _import_in_subprocess(root, "src.api.routers.legal").returncode == 0


class TestProjectWins:
    """A name defined in the project and in the SDK resolves to the project."""

    def test_imports_the_project_class(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``ConflictException`` comes from ``src.core.exceptions``."""
        root = _project(
            tmp_path,
            {
                "src/core/exceptions.py": PROJECT_CONFLICT,
                "src/services/legal.py": PROJECT_SERVICE,
                ROUTER_PATH: ROUTER,
            },
        )
        result = _fix(root, monkeypatch)
        source = (root / ROUTER_PATH).read_text(encoding="utf-8")
        assert result.exit_code == 0, result.output
        assert "from src.core.exceptions import ConflictException" in source
        assert "from tempest_fastapi_sdk.exceptions import" not in source

    def test_ambiguous_project_name_does_not_fall_back_to_the_sdk(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Defined twice in the project, the name stays unresolved.

        The scan cannot say which project file to import from, and picking
        the SDK class of the same name would be a guess that type-checks and
        raises the wrong error at runtime.
        """
        root = _project(
            tmp_path,
            {
                "src/core/exceptions.py": PROJECT_CONFLICT,
                "src/core/other.py": PROJECT_CONFLICT,
                "src/services/legal.py": PROJECT_SERVICE,
                ROUTER_PATH: ROUTER,
            },
        )
        before = (root / ROUTER_PATH).read_text(encoding="utf-8")
        result = _fix(root, monkeypatch)
        assert (root / ROUTER_PATH).read_text(encoding="utf-8") == before
        assert result.exit_code == 1


class TestUnresolved:
    """A name nothing resolves is reported and never written."""

    @pytest.fixture
    def root(self, tmp_path: Path) -> Path:
        """Build a project whose only undocumented name cannot be imported.

        Args:
            tmp_path (Path): pytest's per-test temporary directory.

        Returns:
            Path: The project root.
        """
        return _project(
            tmp_path,
            {
                "src/core/exceptions.py": PROJECT_CONFLICT,
                "src/core/other.py": PROJECT_CONFLICT,
                "src/services/legal.py": PROJECT_SERVICE,
                ROUTER_PATH: ROUTER,
            },
        )

    def test_file_stays_identical(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Not even the ``error_responses`` import is added."""
        before = (root / ROUTER_PATH).read_bytes()
        _fix(root, monkeypatch)
        assert (root / ROUTER_PATH).read_bytes() == before

    def test_exit_code_is_non_zero(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A partial fix does not pass for success in CI."""
        assert _fix(root, monkeypatch).exit_code == 1

    def test_dry_run_answers_the_same(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The preview exits like the write it previews."""
        assert _fix(root, monkeypatch, "--dry-run").exit_code == 1

    def test_report_names_it(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """The name is listed, and the summary says the run is incomplete."""
        output = _fix(root, monkeypatch).output
        assert "could not import ConflictException" in output
        assert "Remaining: 0 unreachable kept (incomplete analysis), 1 unresolved" in (
            output
        )
        assert "Result:    1 problem(s) left" in output
        assert "Wrote" not in output


class TestMixed:
    """Resolvable and unresolvable names on the same route."""

    def test_writes_only_the_resolvable_one(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The SDK name is declared, the ambiguous one is left out, exit is 1."""
        service = SDK_SERVICE.replace(
            "from tempest_fastapi_sdk.exceptions import "
            "ConflictException, FileTooLargeException",
            "from src.core.exceptions import ConflictException\n"
            "from tempest_fastapi_sdk.exceptions import FileTooLargeException",
        )
        root = _project(
            tmp_path,
            {
                "src/core/exceptions.py": PROJECT_CONFLICT,
                "src/core/other.py": PROJECT_CONFLICT,
                "src/services/legal.py": service,
                ROUTER_PATH: ROUTER,
            },
        )
        result = _fix(root, monkeypatch)
        source = (root / ROUTER_PATH).read_text(encoding="utf-8")
        assert result.exit_code == 1
        assert "error_responses(FileTooLargeException)" in source
        assert "ConflictException" not in source
        assert _import_in_subprocess(root, "src.api.routers.legal").returncode == 0


class TestProjectCommandFailure:
    """``tempest`` names the file and line a project command module broke on."""

    def test_name_error_points_at_the_line(self, tmp_path: Path) -> None:
        """The undefined-name message carries ``commands.py:2``."""
        (tmp_path / "commands.py").write_text(
            '"""Broken commands."""\nX = ConflictException\n', encoding="utf-8"
        )
        child = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; sys.argv = ['tempest', 'version']; "
                "from tempest_fastapi_sdk.cli.main import main; main()",
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert "name 'ConflictException' is not defined" in child.stderr
        assert f"{tmp_path / 'commands.py'}:2" in child.stderr

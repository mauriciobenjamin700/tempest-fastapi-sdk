"""``openapi-errors --fix`` fixes every category and reports without ambiguity.

#1097: on 1.1.1 the fixer only added. An ``unreachable`` name stayed until the
user edited the decorator **and** the import by hand — forgetting one of the
two left ``error_responses(DriverNotFoundException, ...)`` with the import
gone, a module failing with ``NameError``, which the analyzer did not report.
The run then ended on ``21 route(s) with drift`` followed by a green
``Nothing to fix`` and exit ``0``.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from tempest_fastapi_sdk.cli.main import app, project_import_error
from tempest_fastapi_sdk.cli.openapi_errors import analyze_paths

EXCEPTIONS = '''"""Project exceptions."""

from tempest_fastapi_sdk.exceptions import NotFoundException


class TicketNotFoundException(NotFoundException):
    """The ticket does not exist."""

    code: str = "TICKET_NOT_FOUND"


class DriverNotFoundException(NotFoundException):
    """The driver does not exist."""

    code: str = "DRIVER_NOT_FOUND"


class RouteNotFoundException(NotFoundException):
    """The route does not exist."""

    code: str = "ROUTE_NOT_FOUND"
'''

SERVICE = '''"""Chat service."""

from src.core.exceptions import TicketNotFoundException


class ChatService:
    """Business logic for the chat."""

    async def send(self, ticket_id: str) -> None:
        """Send a message.

        Raises:
            TicketNotFoundException: When the ticket does not exist.
        """
        if not ticket_id:
            raise TicketNotFoundException()
'''

DYNAMIC_SERVICE = '''"""Chat service."""

from collections.abc import Callable

from src.core.exceptions import TicketNotFoundException

HANDLERS: dict[str, Callable[[], None]] = {}


class ChatService:
    """Business logic for the chat."""

    async def send(self, ticket_id: str) -> None:
        """Send a message.

        Raises:
            TicketNotFoundException: When the ticket does not exist.
        """
        if not ticket_id:
            raise TicketNotFoundException()
        HANDLERS[ticket_id]()
'''

DOCUMENTED_SERVICE = '''"""Chat service."""

from src.core.exceptions import TicketNotFoundException


class ChatService:
    """Business logic for the chat."""

    async def send(self, ticket_id: str) -> None:
        """Send a message.

        Raises:
            TicketNotFoundException: When the ticket does not exist.
            RouteNotFoundException: Raised by a plugin this code cannot see.
        """
        if not ticket_id:
            raise TicketNotFoundException()
'''

ROUTER = '''"""Chat routes."""

from fastapi import APIRouter
from tempest_fastapi_sdk.api import error_responses

from src.core.exceptions import RouteNotFoundException, TicketNotFoundException
from src.services.chat import ChatService

router = APIRouter(prefix="/chat")


@router.post(
    "/{ticket_id}",
    responses=error_responses(
        RouteNotFoundException,
        TicketNotFoundException,
    ),
)
async def send(ticket_id: str) -> dict[str, str]:
    """Send a message."""
    await ChatService().send(ticket_id)
    return {}
'''
"""``RouteNotFoundException`` is declared, imported and never raised."""

ISSUE_ROUTER = '''"""Chat routes."""

from fastapi import APIRouter
from tempest_fastapi_sdk.api import error_responses

from src.core.exceptions import RouteNotFoundException, TicketNotFoundException
from src.services.chat import ChatService

router = APIRouter(prefix="/chat")


@router.post(
    "/{ticket_id}",
    responses=error_responses(
        DriverNotFoundException,
        RouteNotFoundException,
        TicketNotFoundException,
    ),
)
async def send(ticket_id: str) -> dict[str, str]:
    """Send a message."""
    await ChatService().send(ticket_id)
    return {}
'''
"""The state #1097 reported: ``DriverNotFoundException``'s import was removed
by hand and the name stayed in the decorator."""

ROUTER_PATH: str = "src/api/routers/chat.py"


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


def _project(
    root: Path, *, router: str = ROUTER, service: str = SERVICE, commands: bool = False
) -> Path:
    """Write a committed miniature service.

    Args:
        root (Path): Where to build it.
        router (str): Contents of the chat router.
        service (str): Contents of the chat service.
        commands (bool): Also write ``src/commands.py`` importing the router,
            so the CLI's project-command discovery imports it as the
            consumer of #1097 did.

    Returns:
        Path: The project root, a clean git repository.
    """
    files = {
        "src/core/exceptions.py": EXCEPTIONS,
        "src/services/chat.py": service,
        ROUTER_PATH: router,
    }
    if commands:
        files["src/commands.py"] = (
            '"""Commands."""\n\nimport src.api.routers.chat  # noqa: F401\n'
        )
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


def _run(root: Path, monkeypatch: pytest.MonkeyPatch, *args: str) -> Result:
    """Run ``tempest openapi-errors`` with ``root`` as the cwd.

    Args:
        root (Path): Project root.
        monkeypatch (pytest.MonkeyPatch): Used to chdir.
        *args (str): CLI arguments after ``openapi-errors``.

    Returns:
        Result: The CLI result.
    """
    monkeypatch.chdir(root)
    return CliRunner().invoke(app, ["openapi-errors", *args])


def _imports(root: Path) -> subprocess.CompletedProcess[str]:
    """Import the chat router in a fresh interpreter rooted at ``root``.

    Args:
        root (Path): Working directory, first on ``sys.path``.

    Returns:
        subprocess.CompletedProcess[str]: The finished child.
    """
    return subprocess.run(
        [sys.executable, "-c", "import src.api.routers.chat"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


class TestRemovesUnreachable:
    """A complete analysis lets ``--fix`` take the unreachable name out."""

    def test_name_and_unused_import_go(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The decorator and the import lose the name; the module imports."""
        root = _project(tmp_path)
        result = _run(root, monkeypatch, "--fix")
        source = (root / ROUTER_PATH).read_text()
        assert result.exit_code == 0, result.output
        assert "RouteNotFoundException" not in source
        assert "error_responses(TicketNotFoundException)" in source
        assert "from src.core.exceptions import TicketNotFoundException" in source
        child = _imports(root)
        assert child.returncode == 0, child.stderr

    def test_summary_counts_the_removal(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The summary says what was removed and that nothing is left."""
        output = _run(_project(tmp_path), monkeypatch, "--fix").output
        assert (
            "Fixed:     0 undocumented added, 1 unreachable removed, "
            "0 undefined imported"
        ) in output
        assert "Remaining: 0 unreachable kept (incomplete analysis), 0 unresolved" in (
            output
        )
        assert (
            "Result:    No drift — every route documents exactly what it raises."
            in (output)
        )
        assert "Nothing to fix" not in output

    def test_import_used_elsewhere_stays(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A name the file still uses keeps its import."""
        router = ROUTER + "\n\nKNOWN: tuple[type, ...] = (RouteNotFoundException,)\n"
        root = _project(tmp_path, router=router)
        result = _run(root, monkeypatch, "--fix")
        source = (root / ROUTER_PATH).read_text()
        assert result.exit_code == 0, result.output
        assert "error_responses(TicketNotFoundException)" in source
        assert (
            "from src.core.exceptions import RouteNotFoundException, "
            "TicketNotFoundException"
        ) in source
        assert _imports(root).returncode == 0

    def test_a_declaration_left_empty_stays_valid(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Removing the only name leaves ``error_responses()``, which imports.

        The ``responses=`` keyword and the helper import are kept: the smallest
        edit that leaves a valid module.
        """
        service = SERVICE.replace(
            "        if not ticket_id:\n            raise TicketNotFoundException()\n",
            "        return None\n",
        ).replace(
            "            TicketNotFoundException: When the ticket does not exist.\n", ""
        )
        router = ROUTER.replace(
            "    responses=error_responses(\n"
            "        RouteNotFoundException,\n"
            "        TicketNotFoundException,\n"
            "    ),\n",
            "    responses=error_responses(RouteNotFoundException),\n",
        )
        root = _project(tmp_path, router=router, service=service)
        result = _run(root, monkeypatch, "--fix")
        source = (root / ROUTER_PATH).read_text()
        assert result.exit_code == 0, result.output
        assert "responses=error_responses()" in source
        assert "from tempest_fastapi_sdk.api import error_responses" in source
        assert "RouteNotFoundException" not in source
        assert _imports(root).returncode == 0

    def test_raises_decorator_is_trimmed_too(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The same removal applies to ``@raises(...)``."""
        router = ROUTER.replace(
            "from tempest_fastapi_sdk.api import error_responses",
            "from tempest_fastapi_sdk.api import raises",
        ).replace(
            "@router.post(\n"
            '    "/{ticket_id}",\n'
            "    responses=error_responses(\n"
            "        RouteNotFoundException,\n"
            "        TicketNotFoundException,\n"
            "    ),\n"
            ")\n",
            '@router.post("/{ticket_id}")\n'
            "@raises(RouteNotFoundException, TicketNotFoundException)\n",
        )
        root = _project(tmp_path, router=router)
        result = _run(root, monkeypatch, "--fix")
        source = (root / ROUTER_PATH).read_text()
        assert result.exit_code == 0, result.output
        assert "@raises(TicketNotFoundException)" in source
        assert "RouteNotFoundException" not in source
        assert _imports(root).returncode == 0


class TestKeepsWhenUnsure:
    """An incomplete analysis or a ``Raises:`` entry keeps the name."""

    def test_unresolved_call_keeps_the_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A dynamic call on the flow keeps it, and the report says why."""
        root = _project(tmp_path, service=DYNAMIC_SERVICE)
        before = (root / ROUTER_PATH).read_text()
        result = _run(root, monkeypatch, "--fix")
        assert (root / ROUTER_PATH).read_text() == before
        assert "analysis:     incomplete (HANDLERS[ticket_id]())" in result.output
        assert (
            "kept (incomplete analysis: HANDLERS[ticket_id]()): RouteNotFoundException"
        ) in result.output
        assert "Remaining: 1 unreachable kept (incomplete analysis)" in result.output
        assert "Result:    1 problem(s) left — see above." in result.output
        assert result.exit_code == 1

    def test_allow_unreachable_makes_it_a_warning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``--allow-unreachable`` keeps the name and exits ``0``."""
        root = _project(tmp_path, service=DYNAMIC_SERVICE)
        result = _run(root, monkeypatch, "--fix", "--allow-unreachable")
        assert "allowed by --allow-unreachable" in result.output
        assert result.exit_code == 0

    def test_raises_docstring_counts_as_reachable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A name in the flow's ``Raises:`` section is never removed."""
        root = _project(tmp_path, service=DOCUMENTED_SERVICE)
        before = (root / ROUTER_PATH).read_text()
        result = _run(root, monkeypatch, "--fix")
        assert "No drift" in result.output
        assert result.exit_code == 0
        assert (root / ROUTER_PATH).read_text() == before

    def test_keep_unreachable_only_adds(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``--keep-unreachable`` is the add-only behaviour of 1.1."""
        root = _project(tmp_path)
        before = (root / ROUTER_PATH).read_text()
        result = _run(root, monkeypatch, "--fix", "--keep-unreachable")
        assert (root / ROUTER_PATH).read_text() == before
        assert "kept (--keep-unreachable): RouteNotFoundException" in result.output
        assert "1 unreachable kept (--keep-unreachable)" in result.output
        assert result.exit_code == 1


class TestIncompleteAnalysis:
    """What marks a route's analysis incomplete, and what does not."""

    @pytest.mark.parametrize(
        ("body", "site"),
        [
            ("        HANDLERS[ticket_id]()\n", "HANDLERS[ticket_id]()"),
            ("        self.hook()\n", "ChatService.hook()"),
            ("        error = KeyError()\n        raise error\n", "raise error"),
        ],
        ids=["subscript-call", "callable-attribute", "raise-local"],
    )
    def test_dynamic_sites_are_reported(
        self, tmp_path: Path, body: str, site: str
    ) -> None:
        """Each dynamic shape is named in :attr:`RouteFinding.incomplete`."""
        service = DYNAMIC_SERVICE.replace("        HANDLERS[ticket_id]()\n", body)
        root = _project(tmp_path, service=service)
        (finding,) = analyze_paths([root / "src"])
        assert site in finding.incomplete

    def test_callable_parameter_is_reported(self, tmp_path: Path) -> None:
        """A callable received by parameter is a dynamic site."""
        service = DYNAMIC_SERVICE.replace(
            "    async def send(self, ticket_id: str) -> None:",
            "    async def send(\n"
            "        self, ticket_id: str, on_send: Callable[[], None] = print\n"
            "    ) -> None:",
        ).replace("        HANDLERS[ticket_id]()\n", "        on_send()\n")
        root = _project(tmp_path, service=service)
        (finding,) = analyze_paths([root / "src"])
        assert "on_send()" in finding.incomplete

    def test_library_calls_keep_it_complete(self, tmp_path: Path) -> None:
        """Library calls, builtins and ``Generic[T]()`` are not dynamic sites.

        ``SyncPaginationSchema[ItemSchema](...)`` marked every paginated route
        of a real consumer incomplete before ``_generic_class`` existed.
        """
        service = DYNAMIC_SERVICE.replace(
            "        HANDLERS[ticket_id]()\n",
            "        stamp = datetime.now()\n        print(len(str(stamp)))\n"
            "        print(list[str](), Page[str]())\n",
        ).replace(
            "from collections.abc import Callable\n",
            "from collections.abc import Callable\nfrom datetime import datetime\n",
        )
        service = service.replace(
            "HANDLERS: dict", "class Page(list[str]):\n    pass\n\n\nHANDLERS: dict"
        )
        root = _project(tmp_path, service=service)
        (finding,) = analyze_paths([root / "src"])
        assert finding.unreachable == ["RouteNotFoundException"]
        assert finding.incomplete == []


class TestUndefined:
    """A declared name the file cannot resolve is a finding of its own."""

    def test_reported_with_file_and_line(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without ``--fix`` it is listed with ``file:line``; ``--check`` fails."""
        root = _project(tmp_path, router=ISSUE_ROUTER)
        result = _run(root, monkeypatch, "--check")
        path = root / "src" / "api" / "routers" / "chat.py"
        assert f"undefined:    DriverNotFoundException ({path}:15)" in result.output
        assert "1 undefined" in result.output
        assert result.exit_code == 1

    def test_reachable_name_is_imported(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A name the route raises gets its import back."""
        router = ROUTER.replace(
            "from src.core.exceptions import RouteNotFoundException, "
            "TicketNotFoundException\n",
            "from src.core.exceptions import RouteNotFoundException\n",
        )
        root = _project(tmp_path, router=router)
        result = _run(root, monkeypatch, "--fix")
        source = (root / ROUTER_PATH).read_text()
        assert "1 undefined imported" in result.output
        assert "TicketNotFoundException" in source.split("error_responses(")[0]
        assert result.exit_code == 0, result.output
        assert _imports(root).returncode == 0

    def test_sdk_name_is_imported_from_the_sdk(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An SDK exception is imported from ``tempest_fastapi_sdk.exceptions``."""
        service = SERVICE.replace(
            "from src.core.exceptions import TicketNotFoundException\n",
            "from tempest_fastapi_sdk.exceptions import ConflictException\n\n"
            "from src.core.exceptions import TicketNotFoundException\n",
        ).replace(
            "            raise TicketNotFoundException()\n",
            "            raise TicketNotFoundException()\n"
            "        raise ConflictException()\n",
        )
        router = ROUTER.replace(
            "        RouteNotFoundException,\n", "        ConflictException,\n"
        ).replace(
            "from src.core.exceptions import RouteNotFoundException, "
            "TicketNotFoundException\n",
            "from src.core.exceptions import TicketNotFoundException\n",
        )
        root = _project(tmp_path, router=router, service=service)
        result = _run(root, monkeypatch, "--fix")
        source = (root / ROUTER_PATH).read_text()
        assert "from tempest_fastapi_sdk.exceptions import ConflictException" in source
        assert result.exit_code == 0, result.output
        assert _imports(root).returncode == 0

    def test_unresolvable_name_is_removed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A name that resolves nowhere leaves the decorator and the report says so."""
        router = ROUTER.replace(
            "        RouteNotFoundException,\n", "        TicketNotFoundExcepton,\n"
        ).replace(
            "from src.core.exceptions import RouteNotFoundException, "
            "TicketNotFoundException\n",
            "from src.core.exceptions import TicketNotFoundException\n",
        )
        root = _project(tmp_path, router=router)
        result = _run(root, monkeypatch, "--fix")
        source = (root / ROUTER_PATH).read_text()
        assert "TicketNotFoundExcepton" not in source
        assert "TicketNotFoundExcepton resolve(s) nowhere" in result.output
        assert "1 undefined removed" in result.output
        assert result.exit_code == 0, result.output
        assert _imports(root).returncode == 0


class TestSummaryAndExitCode:
    """The summary and the exit code are computed from the same numbers."""

    def test_no_drift(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """A clean project prints the green line and exits ``0``."""
        root = _project(tmp_path)
        _run(root, monkeypatch, "--fix")
        _git(root, "commit", "-qam", "fixed")
        result = _run(root, monkeypatch, "--fix")
        assert result.output.startswith("No drift")
        assert result.exit_code == 0

    def test_report_without_fix_never_says_nothing_to_fix(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Drift is summarised as problems left, never as success."""
        result = _run(_project(tmp_path), monkeypatch)
        assert "Found:     1 route(s) with drift — 0 undocumented, 1 unreachable" in (
            result.output
        )
        assert "Result:    1 problem(s) left" in result.output
        assert "Nothing to fix" not in result.output

    def test_dry_run_exits_like_the_write(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``--dry-run`` exits ``1`` when the write would leave something."""
        root = _project(tmp_path, service=DYNAMIC_SERVICE)
        result = _run(root, monkeypatch, "--fix", "--dry-run")
        assert "Would fix:" in result.output
        assert result.exit_code == 1


class TestIssueScenario:
    """The consumer state of #1097, end to end."""

    def test_fix_leaves_an_importable_module_and_exit_zero(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Import removed, name in the decorator: one ``--fix`` repairs it."""
        root = _project(tmp_path, router=ISSUE_ROUTER, commands=True)
        assert "DriverNotFoundException" in _imports(root).stderr
        result = _run(root, monkeypatch, "--fix")
        assert result.exit_code == 0, result.output
        assert "2 unreachable removed" in result.output
        child = _imports(root)
        assert child.returncode == 0, child.stderr
        _git(root, "commit", "-qam", "fixed")
        again = subprocess.run(
            [sys.executable, "-m", "tempest_fastapi_sdk.cli.main", "openapi-errors"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert again.returncode == 0, again.stdout + again.stderr
        assert "project failed to import" not in again.stderr
        assert again.stdout.startswith("No drift")

    def test_import_failure_names_the_project_and_the_category(
        self, tmp_path: Path
    ) -> None:
        """The discovery failure is the project's, and points at ``undefined``."""
        path = tmp_path / "chat.py"
        path.write_text(
            "from tempest_fastapi_sdk.api import error_responses\n\n"
            "RESPONSES = error_responses(\n"
            "    DriverNotFoundException,\n"
            ")\n",
            encoding="utf-8",
        )
        namespace: dict[str, object] = {}
        with pytest.raises(NameError) as caught:
            exec(compile(path.read_text(), str(path), "exec"), namespace)
        message = project_import_error(caught.value)
        assert message.startswith(
            f"tempest: project failed to import: NameError at {path}:4"
        )
        assert 'see "undefined" in `tempest openapi-errors`' in message

    def test_another_name_on_the_declaration_line_does_not_point_at_undefined(
        self, tmp_path: Path
    ) -> None:
        """Only a name the declaration passes is one ``--fix`` repairs.

        The router object of ``@x.get(..., responses=error_responses(E))`` is
        on the declaration's line too; pointing at ``undefined`` for it sent
        the reader to a ``--fix`` that cannot help (prose audit of 1.2.0).
        """
        path = tmp_path / "r.py"
        path.write_text(
            "from tempest_fastapi_sdk.api import error_responses\n\n"
            "class GhostException(Exception):\n"
            "    pass\n\n"
            "VALUE = x.get('/c', responses=error_responses(GhostException))\n",
            encoding="utf-8",
        )
        with pytest.raises(NameError) as caught:
            exec(compile(path.read_text(), str(path), "exec"), {})
        message = project_import_error(caught.value)
        assert message.startswith(
            f"tempest: project failed to import: NameError at {path}:6"
        )
        assert "undefined" not in message

    def test_other_failures_do_not_point_at_undefined(self, tmp_path: Path) -> None:
        """A ``NameError`` outside a declaration names only the project."""
        path = tmp_path / "boot.py"
        path.write_text("VALUE = missing_name\n", encoding="utf-8")
        with pytest.raises(NameError) as caught:
            exec(compile(path.read_text(), str(path), "exec"), {})
        message = project_import_error(caught.value)
        assert message.startswith("tempest: project failed to import: NameError")
        assert "undefined" not in message

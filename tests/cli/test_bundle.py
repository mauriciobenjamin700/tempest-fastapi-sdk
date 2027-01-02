"""``tempest bundle``, ``--copy`` and the files for AI agents (#1344, #1347)."""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tempest_fastapi_sdk.cli.main import app as cli

runner = CliRunner()

FILES: dict[str, str] = {
    "src/__init__.py": "raise RuntimeError('imported')\n",
    "src/services/__init__.py": "from .order import OrderService as OrderService\n",
    "src/services/order.py": (
        "from src.utils.money import cents\n\n\n"
        "class OrderService:\n"
        "    def total(self) -> int:\n"
        "        return cents(1)  # preço\n"
    ),
    "src/utils/__init__.py": "",
    "src/utils/money.py": "def cents(value: int) -> int:\n    return value * 100\n",
    "src/utils/other.py": "def unused() -> None: ...\n",
    "src/tasks/orders.py": (
        "from src.services import OrderService\n\n\n"
        "async def close_orders() -> None:\n"
        "    OrderService().total()\n"
    ),
}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Write a service that cannot be imported, and stand in it.

    Yields:
        Path: Its root.
    """
    for name, source in FILES.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    before = list(sys.path)
    yield tmp_path
    sys.path[:] = before


def _program(folder: Path, name: str, code: int = 0) -> None:
    """Write a clipboard program that stores what it gets.

    Args:
        folder (Path): Where; becomes the whole ``PATH``.
        name (str): The program.
        code (int): What it exits with.
    """
    path = folder / name
    path.write_text(
        f"#!{sys.executable}\nimport sys\n"
        f"open({str(folder / 'got')!r}, 'wb').write(sys.stdin.buffer.read())\n"
        f"sys.exit({code})\n"
    )
    path.chmod(0o755)


class TestBundle:
    @pytest.mark.parametrize(
        "symbol",
        ["src.services.order:OrderService", "src.services:OrderService"],
    )
    def test_follows_the_symbol_without_importing_it(
        self, project: Path, symbol: str
    ) -> None:
        result = runner.invoke(cli, ["bundle", symbol])
        assert result.exit_code == 0, result.stderr
        assert "## `src/services/order.py`" in result.stdout
        assert "def cents" in result.stdout
        assert "unused" not in result.stdout
        assert "estimate" in result.stderr and "review it" in result.stderr

    @pytest.mark.parametrize(
        "symbol", ["src.tasks.orders:close_orders", "src.tasks.orders"]
    )
    def test_a_task_brings_its_service(self, project: Path, symbol: str) -> None:
        result = runner.invoke(cli, ["bundle", symbol])
        assert result.exit_code == 0, result.stderr
        assert "(3 files," in result.stdout

    def test_the_script_does_not_import_the_project_either(self, project: Path) -> None:
        """``tempest`` looks for project commands first, which imports ``src``."""
        (project / "src/__init__.py").write_text("open('IMPORTED', 'w').close()\n")
        script = (
            "import sys; sys.argv = ['tempest', *sys.argv[1:]];"
            "from tempest_fastapi_sdk.cli.entrypoint import main; main()"
        )
        subprocess.run(
            [sys.executable, "-c", script, "bundle", "src.services:OrderService"],
            check=True,
            capture_output=True,
            timeout=60,
        )
        assert not Path("IMPORTED").exists()

    def test_max_depth(self, project: Path) -> None:
        result = runner.invoke(
            cli, ["bundle", "src.services.order:OrderService", "--max-depth", "0"]
        )
        assert "(1 files," in result.stdout

    @pytest.mark.parametrize(
        ("symbol", "said"),
        [
            ("src.nowhere:X", "no module src.nowhere"),
            (
                "src.services.order:OrderServce",
                "did you mean: src.services.order:",
            ),
            ("json:dumps", "no module json"),
        ],
    )
    def test_unknown(self, project: Path, symbol: str, said: str) -> None:
        result = runner.invoke(cli, ["bundle", symbol])
        assert (result.exit_code, said in result.stderr) == (1, True)


@pytest.mark.skipif(os.name == "nt", reason="the fakes are POSIX scripts")
class TestCopy:
    def _copy(self, *args: str) -> tuple[int, str, str]:
        """Run the bundle with ``--copy``.

        Args:
            *args (str): More arguments.

        Returns:
            tuple[int, str, str]: Exit code, stdout and stderr.
        """
        result = runner.invoke(
            cli, ["bundle", "src.services.order:OrderService", "--copy", *args]
        )
        return result.exit_code, result.stdout, result.stderr

    @pytest.mark.parametrize(
        ("program", "encoding"),
        [
            ("wl-copy", "utf-8"),
            ("xclip", "utf-8"),
            ("pbcopy", "utf-8"),
            ("clip.exe", "utf-16"),
        ],
    )
    def test_each_program(
        self,
        project: Path,
        tmp_path_factory: pytest.TempPathFactory,
        monkeypatch: pytest.MonkeyPatch,
        program: str,
        encoding: str,
    ) -> None:
        folder = tmp_path_factory.mktemp("bin")
        _program(folder, program)
        monkeypatch.setenv("PATH", str(folder))
        code, out, err = self._copy()
        assert (code, out) == (0, ""), err
        assert "# preço" in (folder / "got").read_bytes().decode(encoding)

    def test_a_failing_program_gives_way_to_the_next(
        self,
        project: Path,
        tmp_path_factory: pytest.TempPathFactory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        folder = tmp_path_factory.mktemp("bin")
        _program(folder, "wl-copy", code=1)
        monkeypatch.setenv("PATH", str(folder))
        code, _, err = self._copy("-o", "b.md")
        assert (code, "-o instead" in err) == (1, True)
        assert Path("b.md").exists()
        _program(folder, "xclip")
        assert self._copy()[0] == 0


class TestAgentFiles:
    def _new(self, root: Path, *args: str) -> Path:
        """Scaffold a project.

        Args:
            root (Path): Where.
            *args (str): More arguments.

        Returns:
            Path: The project.
        """
        result = runner.invoke(cli, ["new", "svc", "--path", str(root), *args])
        assert result.exit_code == 0, result.stdout + result.stderr
        return root / "svc"

    def test_opt_out_never_mentions_ai_memory(self, tmp_path: Path) -> None:
        project = self._new(tmp_path, "--no-agent-memory")
        for path in project.rglob("*"):
            assert "ai-memory" not in path.name
            if path.is_file():
                content = path.read_bytes()
                assert b"ai-memory" not in content, path
                assert b"playbook" not in content, path
        assert "CLAUDE.md" in (project / "AGENTS.md").read_text(encoding="utf-8")
        claude = (project / "CLAUDE.md").read_text(encoding="utf-8")
        assert "@@" not in claude
        for command in ("bundle ", "bundle-route", "bench", "pr-prompt"):
            assert f"tempest {command}" in claude
        assert "assert_no_repeated_queries" in claude

    @pytest.mark.parametrize("args", [(), ("--agent-memory",)])
    def test_scope_and_sections_come_by_default(
        self, tmp_path: Path, args: tuple[str, ...]
    ) -> None:
        project = self._new(tmp_path, *args)
        marker = (project / ".ai-memory.toml").read_text(encoding="utf-8")
        assert 'project = "svc"' in marker
        scope = tomllib.loads(marker)
        assert scope["briefing"] == {"inject_on_session_start": True}
        assert ".env" in scope["capture"]["ignore_paths"]
        claude = (project / "CLAUDE.md").read_text(encoding="utf-8")
        for section in ("Business rules", "Known pitfalls", "Project memory"):
            assert f"## {section}" in claude
        assert "https://github.com/Hermeson69/playbook" in claude

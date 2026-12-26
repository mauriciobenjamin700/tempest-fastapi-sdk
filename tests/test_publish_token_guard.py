"""Only ``uv publish`` can obtain the PyPI token during ``make publish``.

Before the upload, ``scripts/publish.py`` runs third-party code that
``uv.lock`` does not bind: ``uvx pip-audit``, the build-isolation backend,
``uvx twine`` and, in the smoke, whatever PyPI served for the base
dependencies. Until this guard, the token came in through the environment of
the whole process tree, so every one of those children could read it from
``os.environ`` -- and even with the child's environment scrubbed, from
``/proc/<ppid>/environ`` of the script, which started with it (security
audit run-2, ``publish-token-inherited-by-prepublish-subprocesses``).

The fix closes both doors: the script refuses to start with the token in
its environment, reads it from the terminal or from stdin before it spawns
anything, keeps it in memory, and hands it to the ``uv publish`` child
alone. The smoke installs the base dependencies from a hashed export of
``uv.lock`` and the wheel without dependencies.

Blind spot: the guard does not run ``uv publish`` itself, nor stop code with
the maintainer's uid that reads the parent's memory where
``kernel.yama.ptrace_scope`` is ``0``.
"""

from __future__ import annotations

import io
import os
import pathlib
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import ModuleType
from typing import Any

import pytest

from tests.test_publish_guard import load_publish

MARKER: str = "pypi-DUMMY-MARKER-NOT-A-TOKEN"
"""A value shaped like a token that is never a real credential."""


@dataclass
class Call:
    """One recorded subprocess invocation.

    Attributes:
        argv (list[str]): The command.
        env (dict[str, str]): The environment the child would receive.
        stdin (object): The ``stdin`` argument given to ``subprocess.run``.
    """

    argv: list[str]
    env: dict[str, str]
    stdin: object


class Recorder:
    """Stand-in for ``subprocess.run`` that records and succeeds."""

    def __init__(self) -> None:
        """Start with no calls."""
        self.calls: list[Call] = []

    def __call__(
        self, argv: Sequence[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        """Record one call and report success.

        Args:
            argv (Sequence[str]): The command.
            **kwargs (object): ``subprocess.run`` keyword arguments.

        Returns:
            subprocess.CompletedProcess[str]: A successful, empty result.
        """
        env: object = kwargs.get("env")
        recorded: dict[str, str] = (
            dict(env) if isinstance(env, Mapping) else dict(os.environ)
        )
        self.calls.append(Call(list(argv), recorded, kwargs.get("stdin")))
        return subprocess.CompletedProcess(list(argv), 0, stdout="", stderr="")


@pytest.fixture(scope="module")
def publish() -> ModuleType:
    """Return the loaded publish script.

    Returns:
        ModuleType: ``scripts/publish.py``.
    """
    return load_publish()


def make_release(
    publish: ModuleType,
    root: pathlib.Path,
    *,
    env: Mapping[str, str] | None = None,
    token: str = MARKER,
) -> Any:
    """Build a non-dry-run release whose token is the marker.

    Args:
        publish (ModuleType): The publish script.
        root (pathlib.Path): Fake checkout.
        env (Mapping[str, str] | None): Environment; a minimal one when None.
        token (str): The token the run holds in memory.

    Returns:
        Any: A ``Release`` (the script is loaded as a module, so untyped here).
    """
    base: dict[str, str] = {"PATH": os.environ.get("PATH", "")}
    release: Any = publish.Release(
        root=root,
        version="9.9.9",
        dry_run=False,
        env=dict(env) if env is not None else base,
    )
    release.token = token
    return release


def fake_dist(root: pathlib.Path) -> None:
    """Create an sdist and a wheel of version 9.9.9 under ``dist/``.

    Args:
        root (pathlib.Path): Fake checkout.
    """
    dist: pathlib.Path = root / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "tempest_fastapi_sdk-9.9.9-py3-none-any.whl").write_bytes(b"")
    (dist / "tempest_fastapi_sdk-9.9.9.tar.gz").write_bytes(b"")


class TestTheTokenStaysOutOfTheEnvironment:
    """No process the script starts inherits the token through the environment."""

    @pytest.mark.parametrize("dry_run", [False, True])
    def test_refuses_to_start_with_the_token_exported(
        self,
        publish: ModuleType,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        dry_run: bool,
    ) -> None:
        """``UV_PUBLISH_TOKEN=... make publish`` stops before any command runs.

        An exported token sits in ``/proc/<pid>/environ`` of the script for
        the whole run, where every child can read it.
        """
        monkeypatch.setenv(publish.TOKEN_ENV, MARKER)
        recorder: Recorder = Recorder()
        monkeypatch.setattr(subprocess, "run", recorder)
        argv: list[str] = ["--version", "9.9.9", "--root", str(tmp_path)]
        code: int = publish.main([*argv, "--dry-run"] if dry_run else argv)
        captured = capsys.readouterr()
        assert code == 1
        assert "REFUSED at preflight" in captured.err
        assert publish.TOKEN_ENV in captured.err
        assert MARKER not in captured.err + captured.out
        assert recorder.calls == []

    def test_run_strips_the_token_from_every_child(
        self,
        publish: ModuleType,
        tmp_path: pathlib.Path,
    ) -> None:
        """A real child of ``run`` sees neither the variable nor the value."""
        release: Any = make_release(
            publish, tmp_path, env={**os.environ, publish.TOKEN_ENV: MARKER}
        )
        completed: subprocess.CompletedProcess[str] = publish.run(
            release,
            [
                sys.executable,
                "-c",
                "import os, sys; "
                "print(repr(os.environ.get('UV_PUBLISH_TOKEN'))); "
                "print(repr(sys.stdin.read()))",
            ],
            capture=True,
        )
        assert completed.stdout.splitlines() == ["None", "''"]

    def test_only_uv_publish_receives_the_token(
        self,
        publish: ModuleType,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Audit, build, twine, smoke: no token. ``uv publish``: the token."""
        fake_dist(tmp_path)
        release: Any = make_release(publish, tmp_path)
        recorder: Recorder = Recorder()
        monkeypatch.setattr(subprocess, "run", recorder)
        monkeypatch.setattr(publish.shutil, "rmtree", lambda *a, **k: None)
        for step in (
            publish.step_audit,
            publish.step_build,
            publish.step_twine_check,
            publish.step_smoke,
            publish.step_upload,
        ):
            step(release)
        uploads: list[Call] = [
            call for call in recorder.calls if call.argv[:2] == ["uv", "publish"]
        ]
        others: list[Call] = [call for call in recorder.calls if call not in uploads]
        assert len(uploads) == 1
        assert uploads[0].env[publish.TOKEN_ENV] == MARKER
        assert MARKER not in uploads[0].argv
        assert others
        for call in others:
            assert publish.TOKEN_ENV not in call.env, call.argv
            assert MARKER not in call.env.values(), call.argv
        for call in recorder.calls:
            assert call.stdin is subprocess.DEVNULL, call.argv


class TestReadingTheToken:
    """The token comes from the terminal or stdin, before any child starts."""

    def test_reads_one_line_from_a_pipe(self, publish: ModuleType) -> None:
        """``pass show pypi | make publish ...`` works without a terminal."""
        assert publish.read_token(io.StringIO(f"  {MARKER}  \nrest\n")) == MARKER

    def test_blank_input_is_refused(self, publish: ModuleType) -> None:
        """No token means no publish, with a message that names the ways in."""
        with pytest.raises(publish.PublishError) as error:
            publish.read_token(io.StringIO("\n"))
        assert "stdin" in str(error.value)

    def test_preflight_reads_it_before_any_command(
        self,
        publish: ModuleType,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Stdin is drained into memory before ``gh auth status`` runs."""
        monkeypatch.delenv(publish.TOKEN_ENV, raising=False)
        monkeypatch.setattr(sys, "stdin", io.StringIO(MARKER + "\n"))
        monkeypatch.setattr(publish.shutil, "which", lambda name: "/usr/bin/gh")
        recorder: Recorder = Recorder()
        monkeypatch.setattr(subprocess, "run", recorder)
        release: Any = publish.Release(root=tmp_path, version="9.9.9", dry_run=False)
        publish.step_preflight(release)
        assert release.token == MARKER
        assert MARKER not in repr(release)
        assert [call.argv for call in recorder.calls] == [["gh", "auth", "status"]]
        assert publish.TOKEN_ENV not in recorder.calls[0].env

    def test_dry_run_reads_no_token(
        self,
        publish: ModuleType,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``DRY_RUN=1`` uploads nothing, so it asks for nothing."""
        monkeypatch.delenv(publish.TOKEN_ENV, raising=False)
        monkeypatch.setattr(sys, "stdin", io.StringIO(""))
        release: Any = publish.Release(root=tmp_path, version="9.9.9", dry_run=True)
        publish.step_preflight(release)
        assert release.token == ""


class TestTheSmokeIsBoundToTheLock:
    """The smoke install runs only code whose hashes ``uv.lock`` records."""

    def test_dependencies_come_from_the_hashed_lock(
        self,
        publish: ModuleType,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Locked export with hashes, ``--require-hashes``, then the wheel alone."""
        fake_dist(tmp_path)
        release: Any = make_release(publish, tmp_path)
        recorder: Recorder = Recorder()
        monkeypatch.setattr(subprocess, "run", recorder)
        publish.step_smoke(release)
        argvs: list[list[str]] = [call.argv for call in recorder.calls]
        export: list[str] = next(argv for argv in argvs if argv[:2] == ["uv", "export"])
        assert "--locked" in export
        assert "--no-dev" in export
        assert "--no-emit-project" in export
        assert "--no-hashes" not in export
        installs: list[list[str]] = [
            argv for argv in argvs if argv[:3] == ["uv", "pip", "install"]
        ]
        assert len(installs) == 2
        assert "--require-hashes" in installs[0]
        assert "-r" in installs[0]
        wheel: str = str(next((tmp_path / "dist").glob("*.whl")))
        assert installs[1][-1] == wheel
        assert "--no-deps" in installs[1]
        assert all(wheel not in argv for argv in installs[:1])
        assert argvs.index(export) < argvs.index(installs[0])
        assert argvs.index(installs[0]) < argvs.index(installs[1])


class TestTheSmokeImportsTheWheel:
    """The smoke runs in the checkout, whose package directory must not win."""

    def test_the_smoke_cannot_import_the_checkout(
        self,
        publish: ModuleType,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``-I`` drops the working directory, which holds the package source.

        Every release up to 2026-12-26 ran ``python -c`` there and imported
        the checkout, so a wheel missing files passed its own smoke.
        """
        fake_dist(tmp_path)
        release: Any = make_release(publish, tmp_path)
        recorder: Recorder = Recorder()
        monkeypatch.setattr(subprocess, "run", recorder)
        publish.step_smoke(release)
        assert recorder.calls[-1].argv[1:] == ["-I", "-c", publish.SMOKE_CHECK]
        assert "site-packages" in publish.SMOKE_CHECK

    def test_make_smoke_is_isolated_too(self) -> None:
        """No ``make smoke`` line runs the venv's Python without ``-I``."""
        makefile: str = (
            pathlib.Path(__file__).resolve().parent.parent / "Makefile"
        ).read_text(encoding="utf-8")
        calls: list[str] = [
            line for line in makefile.splitlines() if "-smoke/bin/python " in line
        ]
        runs: list[str] = [line for line in calls if "--python" not in line]
        assert runs
        assert [line for line in runs if "-smoke/bin/python -I " not in line] == []

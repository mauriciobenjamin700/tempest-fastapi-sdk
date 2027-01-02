"""Guard: ``make ship`` runs every step, in order, and stops at a failure.

It runs the real ``scripts/ship.py`` with the commands replaced, so it proves
the order, the refusal to go on after a failure, and that the token only
reaches the standard input of ``make publish``.

Blind spot: the commands themselves. ``make release`` and ``make publish`` have
their own guards (``test_release_flow_guard``, ``test_publish_guard``).
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

ROOT: Path = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import ship  # noqa: E402

TOKEN: str = "pypi-not-a-real-token"
RELEASE: str = "make release VERSION=9.9.9 SUBJECT=x"


class Commands:
    """Stand in for the commands, remembering what was asked."""

    def __init__(self, failing: str | None = None) -> None:
        """Choose what fails.

        Args:
            failing (str | None): Start of the command that must fail.
        """
        self.failing: str | None = failing
        self.asked: list[str] = []
        self.inputs: dict[str, str] = {}

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> None:
        """Record one command.

        Args:
            argv (Sequence[str]): The command.
            stdin (str | None): Its standard input.
        """
        command = " ".join(argv)
        self.asked.append(command)
        if stdin is not None:
            self.inputs[command] = stdin
        if self.failing is not None and command.startswith(self.failing):
            raise ship.ShipError(command)


class Docs:
    """Stand in for the ``make docs-deploy`` process."""

    code: int = 0

    def __init__(self, argv: Sequence[str], **options: object) -> None:
        """Accept what :class:`subprocess.Popen` is given.

        Args:
            argv (Sequence[str]): The command.
            **options (object): Ignored.
        """
        assert list(argv) == ["make", "docs-deploy"]

    def wait(self) -> int:
        """Return the exit code."""
        return self.code


def install(
    monkeypatch: pytest.MonkeyPatch, commands: Commands, tags: list[str]
) -> None:
    """Replace the commands of ``scripts/ship.py``.

    Args:
        monkeypatch (pytest.MonkeyPatch): Pytest's patcher.
        commands (Commands): The stand-in.
        tags (list[str]): Tags on ``HEAD``.
    """
    monkeypatch.setattr(ship, "run", commands.run)
    monkeypatch.setattr(ship, "tags_at_head", lambda: tags)
    monkeypatch.setattr(ship.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(subprocess, "Popen", Docs)


def test_every_step_runs_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    commands = Commands()
    install(monkeypatch, commands, [])

    ship.ship("9.9.9", "x", TOKEN)

    assert commands.asked[:4] == [
        RELEASE,
        "git push origin HEAD:main",
        "git push origin v9.9.9",
        "make publish VERSION=9.9.9",
    ]
    assert "tempest-fastapi-sdk==9.9.9" in commands.asked[5]


def test_the_token_only_reaches_publish(monkeypatch: pytest.MonkeyPatch) -> None:
    commands = Commands()
    install(monkeypatch, commands, [])

    ship.ship("9.9.9", "x", TOKEN)

    assert commands.inputs == {"make publish VERSION=9.9.9": f"{TOKEN}\n"}
    assert not any(TOKEN in command for command in commands.asked)


@pytest.mark.parametrize("failing", [RELEASE, "git push origin HEAD:main"])
def test_nothing_is_published_after_a_failure(
    monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    commands = Commands(failing)
    install(monkeypatch, commands, [])

    with pytest.raises(ship.ShipError):
        ship.ship("9.9.9", "x", TOKEN)

    assert commands.asked[-1] == failing


def test_a_second_run_does_not_release_again(monkeypatch: pytest.MonkeyPatch) -> None:
    commands = Commands()
    install(monkeypatch, commands, ["v9.9.9"])

    ship.ship("9.9.9", "x", TOKEN)

    assert RELEASE not in commands.asked
    assert "make publish VERSION=9.9.9" in commands.asked


def test_a_failed_site_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, Commands(), [])
    monkeypatch.setattr(Docs, "code", 1)

    with pytest.raises(ship.ShipError, match="docs-deploy"):
        ship.ship("9.9.9", "x", TOKEN)


@pytest.mark.parametrize("refusals", [0, 3])
def test_the_install_is_retried_until_the_index_catches_up(
    monkeypatch: pytest.MonkeyPatch, refusals: int
) -> None:
    """Cenário: o índice ainda não serve a versão recém-publicada ao ``uv``.

    Esperado: a instalação se repete até passar, e o ``ship`` termina bem.
    """
    commands = Commands()
    install(monkeypatch, commands, [])
    tries: list[str] = []

    def run(argv: Sequence[str], *, stdin: str | None = None) -> None:
        """Refuse the first installs, and record everything else."""
        if list(argv[:3]) == ["uv", "pip", "install"]:
            tries.append(argv[-1])
            if len(tries) <= refusals:
                raise ship.ShipError("no version of tempest-fastapi-sdk==9.9.9")
        commands.run(argv, stdin=stdin)

    monkeypatch.setattr(ship, "run", run)

    ship.ship("9.9.9", "x", TOKEN)

    assert tries == ["tempest-fastapi-sdk==9.9.9"] * (refusals + 1)
    assert "-I -c" in commands.asked[-1]


def test_an_install_that_never_works_stops_the_ship(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cenário: a versão publicada não instala de jeito nenhum.

    Esperado: o ``ship`` desiste depois de ``INDEX_ATTEMPTS`` e falha.
    """
    commands = Commands("uv pip install")
    install(monkeypatch, commands, [])

    with pytest.raises(ship.ShipError, match="uv pip install"):
        ship.ship("9.9.9", "x", TOKEN)

    installs = [c for c in commands.asked if c.startswith("uv pip install")]
    assert len(installs) == ship.INDEX_ATTEMPTS

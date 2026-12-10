"""Single-quoted ``.env`` values are not interpolated (#966).

python-dotenv expands ``${NAME}`` in every value, single-quoted ones
included, so ``DB_PASSWORD='pa${ss}word'`` loaded as ``paword`` and a
secret containing ``${`` was corrupted without a warning. The
``BaseAppSettings`` loader now follows the shell: single quotes keep the
value literal, double quotes and unquoted values keep interpolating.
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import pytest
from pydantic_settings import SettingsConfigDict

from tempest_fastapi_sdk.settings import BaseAppSettings, EnvironmentSettings

FIELDS: tuple[str, ...] = (
    "DB_PASSWORD",
    "API_KEY",
    "PLAIN",
    "REF",
    "TFS_DOTENV_VAR",
)


class Probe(BaseAppSettings):
    """Settings whose fields the ``.env`` sets.

    Attributes:
        DB_PASSWORD (str): Written single-quoted.
        API_KEY (str): Written double-quoted.
        PLAIN (str): Written unquoted.
        REF (str): Double-quoted reference to another key.
    """

    DB_PASSWORD: str = ""
    API_KEY: str = ""
    PLAIN: str = ""
    REF: str = ""


class CaseInsensitiveProbe(BaseAppSettings):
    """``Probe`` with ``case_sensitive=False``.

    Attributes:
        db_password (str): Read from ``DB_PASSWORD`` in any case.
    """

    model_config = SettingsConfigDict(case_sensitive=False)

    db_password: str = ""


class EnvProbe(EnvironmentSettings, BaseAppSettings):
    """``EnvironmentSettings`` overrides the sources hook and calls ``super()``.

    Attributes:
        DB_PASSWORD (str): Written single-quoted.
    """

    DB_PASSWORD: str = ""


@pytest.fixture(autouse=True)
def project_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run each test in a fresh directory with none of the fields exported.

    Args:
        tmp_path (Path): Per-test directory.
        monkeypatch (pytest.MonkeyPatch): Environment patcher.

    Returns:
        Path: The working directory the ``.env`` is written to.
    """
    monkeypatch.chdir(tmp_path)
    for name in (*FIELDS, "ENV"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def test_single_quoted_value_stays_literal(project_dir: Path) -> None:
    """The two values of the issue: single quotes literal, double quotes expand."""
    (project_dir / ".env").write_text("DB_PASSWORD='pa${ss}word'\nAPI_KEY=\"k${1}x\"\n")
    settings: Probe = Probe()
    assert settings.DB_PASSWORD == "pa${ss}word"
    assert settings.API_KEY == "kx"


def test_double_quoted_and_unquoted_still_interpolate(
    project_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expansion keeps working outside single quotes, from env and from the file."""
    monkeypatch.setenv("TFS_DOTENV_VAR", "1")
    (project_dir / ".env").write_text(
        "DB_PASSWORD='pa${ss}word'\n"
        'API_KEY="k${TFS_DOTENV_VAR}x"\n'
        "PLAIN=a${TFS_DOTENV_VAR}b\n"
        'REF="${DB_PASSWORD}"\n'
    )
    settings: Probe = Probe()
    assert settings.API_KEY == "k1x"
    assert settings.PLAIN == "a1b"
    assert settings.REF == "pa${ss}word"


def test_export_comment_and_escaped_quote(project_dir: Path) -> None:
    """``export``, spaces around ``=``, a comment and ``\\'`` keep the rule."""
    (project_dir / ".env").write_text("export DB_PASSWORD = 'it\\'s ${z}' # note\n")
    assert Probe().DB_PASSWORD == "it's ${z}"


def test_process_environment_is_not_interpolated(
    project_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real environment variable is never expanded and still beats the file."""
    monkeypatch.setenv("DB_PASSWORD", "env${HOME}")
    monkeypatch.setenv("API_KEY", "k${1}x")
    (project_dir / ".env").write_text("DB_PASSWORD='file${x}'\n")
    settings: Probe = Probe()
    assert settings.DB_PASSWORD == "env${HOME}"
    assert settings.API_KEY == "k${1}x"


def test_several_env_files_later_wins(project_dir: Path) -> None:
    """A file without single-quoted ``${`` still loads; the later file wins."""
    (project_dir / "a.env").write_text("DB_PASSWORD='a${x}'\nPLAIN=from-a\n")
    (project_dir / "b.env").write_text("PLAIN=from-b\nAPI_KEY=b\n")
    settings: Probe = Probe(_env_file=("a.env", "b.env"))
    assert settings.DB_PASSWORD == "a${x}"
    assert settings.PLAIN == "from-b"
    assert settings.API_KEY == "b"


def test_case_insensitive_settings(project_dir: Path) -> None:
    """Keys are normalised the way pydantic-settings does."""
    (project_dir / ".env").write_text("DB_PASSWORD='pa${ss}word'\n")
    assert CaseInsensitiveProbe().db_password == "pa${ss}word"


def test_environment_settings_keeps_the_rule(project_dir: Path) -> None:
    """The ``EnvironmentSettings`` hook goes through ``BaseAppSettings``."""
    (project_dir / ".env").write_text("ENV=development\nDB_PASSWORD='pa${ss}word'\n")
    assert EnvProbe().DB_PASSWORD == "pa${ss}word"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs os.mkfifo")
def test_fifo_env_file_is_read_once(project_dir: Path) -> None:
    """A FIFO cannot be re-read, so it keeps python-dotenv's own result.

    The writer thread writes once; a second read would block until the
    test times out. python-dotenv 1.2.3 reads the FIFO (and expands the
    single-quoted value); 0.21.0, the floor pydantic-settings admits,
    skips it because ``os.path.isfile`` is false for a FIFO.
    """
    fifo: Path = project_dir / "fifo.env"
    os.mkfifo(fifo)

    def write() -> None:
        """Feed the FIFO once."""
        with fifo.open("w") as handle:
            handle.write("PLAIN=from-fifo\nDB_PASSWORD='pa${ss}word'\n")

    writer: threading.Thread = threading.Thread(target=write, daemon=True)
    writer.start()
    settings: Probe = Probe(_env_file=fifo)
    writer.join(timeout=1)
    assert (settings.PLAIN, settings.DB_PASSWORD) in {
        ("from-fifo", "paword"),
        ("", ""),
    }


@pytest.mark.parametrize("module", ["dotenv.parser", "pydantic_settings.sources.utils"])
def test_missing_private_helper_warns_and_keeps_dotenv_result(
    project_dir: Path, monkeypatch: pytest.MonkeyPatch, module: str
) -> None:
    """A library release that moves a private helper degrades, not crashes.

    The re-read imports ``dotenv.parser.parse_stream`` and
    ``pydantic_settings.sources.utils.parse_env_vars`` lazily, so a missing
    one leaves python-dotenv's expansion in place with a ``RuntimeWarning``
    instead of breaking settings construction.
    """
    (project_dir / ".env").write_text("DB_PASSWORD='pa${ss}word'\n")
    monkeypatch.setitem(sys.modules, module, None)
    with pytest.warns(RuntimeWarning, match="single-quoted"):
        settings: Probe = Probe()
    assert settings.DB_PASSWORD == "paword"

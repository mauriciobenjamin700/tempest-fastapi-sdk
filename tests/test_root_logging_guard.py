"""The root-logging guard of ``tests/conftest.py`` undoes the shipped shape (#1020).

``test_the_scaffold_passes`` imported a scaffolded project inside
``CliRunner.invoke``; the project called ``configure_logging`` on root, which
left root at ``INFO`` with a handler on the runner's closed stream. The next
``INFO`` record in the worker printed ``--- Logging error ---`` into another
test's command output. These cases rebuild that shape and assert
:func:`tests._logging_guard.restored_root_logging` undoes it.
"""

from __future__ import annotations

import io
import logging
import sys

import pytest

from tempest_fastapi_sdk.core import configure_logging
from tests._logging_guard import restored_root_logging


def test_root_configured_on_a_closed_stream_is_undone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = logging.getLogger()
    level = root.level
    handlers = list(root.handlers)
    runner_stdout = io.StringIO()

    with restored_root_logging():
        with monkeypatch.context() as patch:
            patch.setattr(sys, "stdout", runner_stdout)
            configure_logging(level="INFO", file_output=False)
        runner_stdout.close()
        leaked = [h for h in root.handlers if h not in handlers]
        assert root.level == logging.INFO
        assert [type(h) for h in leaked] == [logging.StreamHandler]

    assert root.level == level
    assert all(
        h in handlers or type(h).__module__ == "_pytest.logging" for h in root.handlers
    )
    assert leaked[0] not in root.handlers


def test_a_logging_error_no_longer_reaches_the_next_stderr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner_stdout = io.StringIO()
    with restored_root_logging():
        with monkeypatch.context() as patch:
            patch.setattr(sys, "stdout", runner_stdout)
            configure_logging(level="INFO", file_output=False)
        runner_stdout.close()

    next_stderr = io.StringIO()
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stderr", next_stderr)
        logging.getLogger("alembic.runtime.migration").info("Context impl SQLiteImpl.")
    assert "Logging error" not in next_stderr.getvalue()


def test_handlers_present_before_the_block_are_kept() -> None:
    root = logging.getLogger()
    keep = logging.NullHandler()
    root.addHandler(keep)
    try:
        with restored_root_logging():
            pass
        assert keep in root.handlers
    finally:
        root.removeHandler(keep)


def test_the_configure_once_latch_is_put_back() -> None:
    """The latch restored is the one ``configure_root_once`` reads (#1104).

    Since 1.3.2 the global lives in ``tempest_common.logging.config``; the SDK
    module only re-exports the function. A guard that saved and wrote
    ``tempest_fastapi_sdk.core.logging._root_configured`` would leave the real
    latch ``True`` here and this assertion would fail.
    """
    from tempest_common.logging import config as common_logging_config

    from tempest_fastapi_sdk.core import configure_root_once

    before = common_logging_config._root_configured
    common_logging_config._root_configured = False
    try:
        with restored_root_logging():
            configure_root_once(level="INFO", file_output=False)
            assert common_logging_config._root_configured is True
        assert common_logging_config._root_configured is False
    finally:
        common_logging_config._root_configured = before

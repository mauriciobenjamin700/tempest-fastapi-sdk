"""Undo the root-logger changes a test leaves behind (#1020).

Several tests import a scaffolded project in-process, and the generated
``src/__init__.py`` imports ``src.api.app``, which calls
``configure_logging`` at import: the **root** logger goes to ``INFO`` with a
``StreamHandler`` on whatever ``sys.stdout`` is at that moment, plus
rotating file handlers under the project's ``logs/``. Inside
``CliRunner.invoke`` that ``sys.stdout`` is the runner's capture stream,
closed when ``invoke`` returns. Every later ``INFO`` record that reaches
root in the same worker then fails in ``StreamHandler.emit``, and
``Handler.handleError`` prints ``--- Logging error ---`` plus a traceback to
the *current* ``sys.stderr`` — the output of whichever command runs next.

Measured with ``-p no:randomly -n0``:
``tests/testing/test_schema_metadata.py::TestCommand::test_the_scaffold_passes``
followed by
``tests/cli/test_db_alembic_errors.py::TestAgainstRealAlembic::test_the_reported_repro_prints_one_line``
failed 3 runs out of 3, because Alembic logs ``Context impl SQLiteImpl.`` at
``INFO``. Under xdist it only failed when the scheduler happened to put both
on the same worker in that order.

pytest adds and removes its own capture handlers on root around every
phase, so this does not put the handler list back as it was — that would
resurrect the setup phase's capture handler. It restores the level, the
``disabled`` flag and ``propagate``, removes and closes every non-pytest
handler the test added, and puts back the configure-once latch of
:func:`tempest_fastapi_sdk.core.logging.configure_root_once`, which lives in
:mod:`tempest_common.logging.config` since 1.3.2 (#1104). Without the
latch, a test that relied on ``LogUtils`` configuring root found it already
``True`` from an earlier test whose handlers this had just removed, and
logged into a root at ``WARNING`` with nothing attached.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Iterator

from tempest_common.logging import config as common_logging_config

PYTEST_LOGGING_MODULE: str = "_pytest.logging"
"""Where the handlers pytest installs on root around each phase live."""


def _is_pytest_handler(handler: logging.Handler) -> bool:
    """Tell whether ``handler`` is one pytest manages itself.

    Args:
        handler (logging.Handler): A handler attached to the root logger.

    Returns:
        bool: ``True`` for pytest's capture and live-logging handlers.
    """
    return type(handler).__module__ == PYTEST_LOGGING_MODULE


@contextlib.contextmanager
def restored_root_logging() -> Iterator[None]:
    """Put the root logger back the way the block found it.

    Yields:
        None: Control to the block.
    """
    root = logging.getLogger()
    level = root.level
    disabled = root.disabled
    propagate = root.propagate
    before = set(root.handlers)
    latch = common_logging_config._root_configured
    try:
        yield
    finally:
        for handler in list(root.handlers):
            if handler in before or _is_pytest_handler(handler):
                continue
            root.removeHandler(handler)
            with contextlib.suppress(Exception):
                handler.close()
        root.setLevel(level)
        root.disabled = disabled
        root.propagate = propagate
        common_logging_config._root_configured = latch

"""Guard: code that reads the converted exceptions type-checks under ``--strict``.

Companion of ``tests/test_common_error_registry_guard.py``, which checks the same
classes at runtime. Here ``mypy --strict`` reads a consumer that uses their
attributes, their constructors and the ``make_error`` form.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT: Path = Path(__file__).resolve().parent.parent

CONSUMER: str = """
from typing import Any

from tempest_common.errors import InvalidInputError, TempestError, make_error

from tempest_fastapi_sdk.exceptions import (
    TooManyRequestsException,
    ValidationException,
)


def as_common(error: ValidationException) -> InvalidInputError:
    return error


def read(error: ValidationException) -> tuple[str, str, int, dict[str, Any]]:
    return error.message, error.code, error.status_code, error.details


def built() -> InvalidInputError:
    return make_error(InvalidInputError, "x", code="X", details={"a": 1})


def throttle() -> TempestError:
    return TooManyRequestsException("x", retry_after_seconds=1, code="Y")
"""
"""A consumer reading the attributes with their 1.3.2 types."""

OLD_FORM_CONSUMER: str = """
from tempest_common.eventsourcing import WrongExpectedVersionError
from tempest_common.schemas import OrderByNotAllowedError
from tempest_common.security import PasswordTooLongError

from tempest_fastapi_sdk.exceptions import (
    OrderByNotAllowedException,
    PasswordTooLongException,
    WrongExpectedVersionException,
)


def too_long() -> PasswordTooLongError:
    error = PasswordTooLongException(80, max_bytes=72)
    total: int = error.max_bytes + error.length_bytes
    return PasswordTooLongException(total)


def order_by() -> OrderByNotAllowedError:
    error = OrderByNotAllowedException("x", allowed=["a"], reason="nullable")
    value: str = error.order_by
    return OrderByNotAllowedException(order_by=value)


def conflict() -> WrongExpectedVersionError:
    error = WrongExpectedVersionException(
        "order-42", expected_version=3, actual_version=None
    )
    expected: int | str = error.expected_version
    actual: int | None = error.actual_version
    return WrongExpectedVersionException(
        stream_id=error.stream_id, expected_version=expected, actual_version=actual
    )


def make_error_form() -> list[Exception]:
    return [
        PasswordTooLongException("m", code="C", details={"length_bytes": 80}),
        OrderByNotAllowedException(details={"order_by": "x"}),
        WrongExpectedVersionException("m", details={"stream_id": "s"}),
    ]
"""
"""A consumer of the 1.3.3 constructors, plus the ``make_error`` form."""


def _mypy_errors(source: str, tmp_path: Path) -> list[str]:
    """Run ``mypy --strict`` on ``source`` in a clean subprocess.

    Args:
        source (str): The module to check.
        tmp_path (Path): Where to write it.

    Returns:
        list[str]: The ``error:`` lines mypy printed.
    """
    pytest.importorskip("mypy", reason="mypy is a dev-group dependency")
    module = tmp_path / "common_error_consumer.py"
    module.write_text(source, encoding="utf-8")
    digest: str = hashlib.sha256(str(ROOT).encode("utf-8")).hexdigest()[:12]
    cache: Path = Path(tempfile.gettempdir()) / f"tempest-mypy-{digest}-errors"
    completed: subprocess.CompletedProcess[str] = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            str(module),
            "--strict",
            "--follow-imports=silent",
            "--no-error-summary",
            "--hide-error-context",
            "--no-color-output",
            "--cache-dir",
            str(cache),
            "--python-executable",
            sys.executable,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return [line for line in completed.stdout.splitlines() if ": error:" in line]


def test_a_consumer_type_checks_under_strict(tmp_path: Path) -> None:
    assert _mypy_errors(CONSUMER, tmp_path) == []


def test_the_old_constructors_type_check_under_strict(tmp_path: Path) -> None:
    assert _mypy_errors(OLD_FORM_CONSUMER, tmp_path) == []


def test_a_consumer_with_a_wrong_type_fails_mypy(tmp_path: Path) -> None:
    source = CONSUMER + (
        "\n\ndef wrong(error: ValidationException) -> int:\n    return error.code\n"
    )

    errors = _mypy_errors(source, tmp_path)

    assert len(errors) == 1
    assert "Incompatible return value type" in errors[0]

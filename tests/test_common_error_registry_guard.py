"""Guard: every ``tempest_common.errors`` category builds the SDK's exception.

Since ``tempest-common`` 0.3.0 (#1104) framework-free code raises through
``tempest_common.errors.make_error``. With nothing registered that is a
plain ``TempestError`` category, which FastAPI does not know: a service
without ``register_exception_handlers`` would answer ``500`` where the SDK
exception answered ``422``/``404``/``429``. The SDK registers one class per
category (``tempest_fastapi_sdk/exceptions/_common_errors.py``), each a
subclass of both ``AppException`` and the common category.

What this guard holds:

* for every category the common declares — the values of
  ``DEFAULT_ERRORS`` **and** every direct ``TempestError`` subclass defined
  in ``tempest_common`` — ``make_error(category)`` and ``make_error(kind)``
  return the registered SDK class, which is a ``fastapi.HTTPException``
  and answers the category's status in an app with no handlers. A category
  the common adds without an SDK registration fails here;
* the status, default ``code`` and default ``message`` of each SDK class are
  the ones it had before the double inheritance (pinned below);
* ``mypy --strict`` accepts a consumer that reads ``message``/``code``/
  ``status_code``/``details`` with their old types and passes an SDK
  exception where the common category is expected.

Blind spot: a specific SDK exception (``OrderByNotAllowedException``) is not
registered for a specific common class — the common has none today, and
``make_error`` deliberately does not fall back from a specific class to its
category's registration.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from tempest_common.errors import (
    DEFAULT_ERRORS,
    ErrorKindEnum,
    TempestError,
    make_error,
    register_error_class,
)

from tempest_fastapi_sdk.exceptions import (
    ConflictException,
    FileTooLargeException,
    ForbiddenException,
    NotFoundException,
    TooManyRequestsException,
    UnauthorizedException,
    ValidationException,
)
from tempest_fastapi_sdk.exceptions._common_errors import (
    COMMON_ERROR_CLASSES,
    register_common_error_classes,
)

ROOT: Path = Path(__file__).resolve().parent.parent

PINNED: dict[type[HTTPException], tuple[int, str, str]] = {
    ValidationException: (422, "VALIDATION_ERROR", "Validation error"),
    NotFoundException: (404, "NOT_FOUND", "Resource not found"),
    ForbiddenException: (403, "FORBIDDEN", "Forbidden"),
    UnauthorizedException: (401, "UNAUTHORIZED", "Unauthorized"),
    ConflictException: (409, "CONFLICT", "Resource conflict"),
    FileTooLargeException: (413, "FILE_TOO_LARGE", "File too large"),
    TooManyRequestsException: (429, "TOO_MANY_REQUESTS", "Too many requests"),
}
"""Status, ``code`` and ``message`` of each SDK category, as of 1.3.2."""


def common_categories() -> set[type[TempestError]]:
    """Return every category class ``tempest_common.errors`` declares.

    Returns:
        set[type[TempestError]]: The values of ``DEFAULT_ERRORS`` plus the
        direct ``TempestError`` subclasses defined inside ``tempest_common``.
    """
    direct: set[type[TempestError]] = {
        cls
        for cls in TempestError.__subclasses__()
        if cls.__module__.startswith("tempest_common.")
    }
    return set(DEFAULT_ERRORS.values()) | direct


def unregistered(
    categories: set[type[TempestError]],
    registered: dict[type[TempestError], type[TempestError]],
) -> list[str]:
    """Return the categories without an SDK class.

    Args:
        categories (set[type[TempestError]]): The common's categories.
        registered (dict[type[TempestError], type[TempestError]]): Category
            to SDK class, as the SDK registers them.

    Returns:
        list[str]: The qualified names of the categories missing from
        ``registered``, sorted; empty when every one is covered.
    """
    return sorted(cls.__qualname__ for cls in categories - set(registered))


def test_every_common_category_has_an_sdk_class() -> None:
    assert unregistered(common_categories(), COMMON_ERROR_CLASSES) == []


@pytest.mark.parametrize("category", sorted(DEFAULT_ERRORS.values(), key=repr))
def test_make_error_by_class_builds_the_sdk_exception(
    category: type[TempestError],
) -> None:
    sdk_class = COMMON_ERROR_CLASSES[category]
    error = make_error(category, "boom", details={"k": 1})

    assert type(error) is sdk_class
    assert isinstance(error, HTTPException)
    assert isinstance(error, category)
    assert error.status_code == category.status_code
    assert error.code == category.code
    assert error.message == "boom"
    assert error.details == {"k": 1}


@pytest.mark.parametrize("kind", sorted(ErrorKindEnum, key=str))
def test_make_error_by_kind_builds_the_sdk_exception(kind: ErrorKindEnum) -> None:
    category = DEFAULT_ERRORS[kind]
    error = make_error(kind)

    assert type(error) is COMMON_ERROR_CLASSES[category]
    assert isinstance(error, HTTPException)


@pytest.mark.parametrize("category", sorted(DEFAULT_ERRORS.values(), key=repr))
def test_the_status_reaches_the_client_without_handlers(
    category: type[TempestError],
) -> None:
    app = FastAPI()

    @app.get("/boom")
    async def boom() -> None:
        raise make_error(category, "boom")

    response = TestClient(app).get("/boom")

    assert response.status_code == category.status_code
    assert response.json() == {"detail": "boom"}


@pytest.mark.parametrize(("sdk_class", "pinned"), PINNED.items(), ids=repr)
def test_status_code_and_message_did_not_change(
    sdk_class: type[HTTPException], pinned: tuple[int, str, str]
) -> None:
    status, _code, message = pinned
    error: Any = sdk_class()

    assert (error.status_code, error.code, error.message) == pinned
    assert (sdk_class.status_code, sdk_class.code, message) == pinned
    assert sdk_class.__mro__[1].__name__ == "AppException"
    assert error.detail == message
    assert str(error) == f"{status}: {message}"


def test_too_many_requests_accepts_code_without_breaking_retry_after() -> None:
    error = TooManyRequestsException(
        "slow down", retry_after_seconds=5, code="OTP_THROTTLED"
    )

    assert error.code == "OTP_THROTTLED"
    assert error.details == {"retry_after_seconds": 5}
    assert error.headers == {"Retry-After": "5"}


def test_registering_again_is_idempotent() -> None:
    register_common_error_classes()
    register_common_error_classes()

    for category, sdk_class in COMMON_ERROR_CLASSES.items():
        assert type(make_error(category)) is sdk_class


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


class TestTheGuardFires:
    def test_a_new_category_without_registration_is_reported(self) -> None:
        class RateLimitedError(TempestError):
            """A category the common could add."""

        categories = common_categories() | {RateLimitedError}

        assert unregistered(categories, COMMON_ERROR_CLASSES) == [
            "TestTheGuardFires.test_a_new_category_without_registration_is_reported"
            ".<locals>.RateLimitedError"
        ]

    def test_a_dropped_registration_returns_the_plain_category(self) -> None:
        from tempest_common.errors import NotFoundError

        previous = register_error_class(NotFoundError, None)
        try:
            error = make_error(NotFoundError, "gone")
            assert type(error) is NotFoundError
            assert not isinstance(error, HTTPException)
        finally:
            register_error_class(NotFoundError, previous)

    def test_a_consumer_with_a_wrong_type_fails_mypy(self, tmp_path: Path) -> None:
        source = CONSUMER + (
            "\n\ndef wrong(error: ValidationException) -> int:\n    return error.code\n"
        )

        errors = _mypy_errors(source, tmp_path)

        assert len(errors) == 1
        assert "Incompatible return value type" in errors[0]

"""Log a failure from your own ``except`` without the value that caused it (#1207).

What the 5xx handlers do on their own is in ``test_validation_redaction.py``.
Here the application catches the exception and writes the line itself, with the
names the SDK exports and :class:`~tempest_fastapi_sdk.utils.LogUtils`, and the
test reads the file the line went to.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy.exc import IntegrityError

from tempest_fastapi_sdk.api import (
    describe_exception,
    describe_validation_error,
    describe_validation_errors,
    register_exception_describer,
    safe_exc_info,
)
from tempest_fastapi_sdk.utils import LogUtils

SECRET: str = "hunter2-horse"
"""The password every case refuses."""


class SignupSchema(BaseModel):
    """Refuses the password twice over: by a limit and by its own message."""

    password: str = Field(min_length=20)


class EchoingSchema(BaseModel):
    """A validator that quotes the value, which pydantic also keeps in ``ctx``."""

    password: str

    @field_validator("password")
    @classmethod
    def _refuse(cls, value: str) -> str:
        """Refuse every password, quoting it."""
        raise ValueError(f"{value} is too common")


def _refuse(schema: type[BaseModel] = SignupSchema) -> None:
    """Fail the validation of the password."""
    schema(password=SECRET)


def _as_cause() -> None:
    """Wrap the refusal in an exception that copies its text."""
    try:
        _refuse()
    except ValidationError as error:
        raise RuntimeError(f"could not create the charge: {error}") from error


def _as_context() -> None:
    """Fail while handling the refusal."""
    try:
        _refuse()
    except ValidationError:
        raise RuntimeError("could not create the charge")  # noqa: B904


def _in_a_group() -> None:
    """Refuse inside an exception group."""
    try:
        _refuse()
    except ValidationError as error:
        raise ExceptionGroup("two charges failed", [error, OSError("down")]) from None


def _request() -> None:
    """Refuse a request body, the value in ``input`` and in ``ctx``."""
    raise RequestValidationError(
        [
            {
                "type": "string_too_short",
                "loc": ("body", "password"),
                "msg": "String should have at least 20 characters",
                "input": SECRET,
                "ctx": {"min_length": 20, "received": SECRET},
            }
        ]
    )


@pytest.fixture
def log(tmp_path: Path) -> Iterator[LogUtils]:
    """A logger that writes its own JSON files, closed at the end."""
    logger = LogUtils(
        "tempest.tests.describe_exception",
        log_dir=tmp_path,
        stdout=False,
        scope="logger",
    )
    yield logger
    for handler in list(logger.logger.handlers):
        logger.logger.removeHandler(handler)
        handler.close()
    logger.logger.propagate = True


def _written(
    log: LogUtils, tmp_path: Path, raiser: Callable[[], None]
) -> dict[str, str]:
    """Log what ``raiser`` raises, as the recipe does, and read the line back."""
    try:
        raiser()
    except Exception as error:
        log.error(
            "charge failed: %s",
            describe_exception(error),
            exc_info=safe_exc_info(error),
        )
    [line] = (tmp_path / "error.log").read_text(encoding="utf-8").splitlines()
    payload: dict[str, str] = json.loads(line)
    return payload


@pytest.mark.parametrize(
    "raiser",
    [
        _refuse,
        lambda: _refuse(EchoingSchema),
        _as_cause,
        _as_context,
        _in_a_group,
        _request,
    ],
    ids=["top", "ctx", "cause", "context", "group", "request"],
)
def test_the_refused_password_is_in_neither_the_message_nor_the_traceback(
    log: LogUtils, tmp_path: Path, raiser: Callable[[], None]
) -> None:
    line = _written(log, tmp_path, raiser)

    assert SECRET not in json.dumps(line)
    assert "Traceback (most recent call last)" in line["exception"]
    assert "password" in line["message"] + line["exception"]


@pytest.mark.parametrize("method", ["exception", "error_500"])
def test_the_methods_that_attach_the_traceback_take_the_safe_one(
    log: LogUtils, tmp_path: Path, method: str
) -> None:
    """Without ``exc_info=`` these two write the raw traceback by themselves."""
    write = getattr(log, method)
    try:
        _refuse()
    except ValidationError as error:
        write("charge failed")
        write("charge failed", exc_info=safe_exc_info(error))

    lines = (tmp_path / "error.log").read_text(encoding="utf-8").splitlines()
    raw, safe = (json.loads(line)["exception"] for line in lines)
    assert SECRET in raw
    assert SECRET not in safe
    assert "SignupSchema: 1 validation error" in safe


def test_an_ordinary_exception_keeps_its_message_and_traceback(
    log: LogUtils, tmp_path: Path
) -> None:
    def fail() -> None:
        raise ConnectionError("gateway refused the connection")

    line = _written(log, tmp_path, fail)

    assert line["message"] == (
        "charge failed: ConnectionError: gateway refused the connection"
    )
    assert line["exception"].endswith("ConnectionError: gateway refused the connection")
    assert "in fail" in line["exception"]
    untouched = ConnectionError("gateway refused the connection")
    assert safe_exc_info(untouched) is untouched


def test_the_summary_has_only_type_location_and_message() -> None:
    with pytest.raises(ValidationError) as excinfo:
        _refuse()

    assert describe_validation_error(excinfo.value) == (
        "SignupSchema: 1 validation error; password: String should have at least "
        "20 characters [string_too_short]"
    )
    assert describe_validation_errors(
        excinfo.value.errors(), title="signup"
    ) == describe_validation_error(excinfo.value).replace("SignupSchema", "signup")


def test_a_type_of_yours_joins_the_registry() -> None:
    class GatewayError(Exception):
        """Quotes the card in its text."""

    error = GatewayError("card 4111111111111111 refused")
    assert "4111" in describe_exception(error)

    register_exception_describer(GatewayError, lambda _: "charge refused")
    try:
        assert describe_exception(error).endswith("GatewayError: charge refused")
        assert "4111" not in str(safe_exc_info(error))
    finally:
        register_exception_describer(GatewayError, None)


def test_importing_the_name_is_enough_to_cover_fastapi_and_the_database() -> None:
    """In a process that did nothing else, such as a queue consumer."""
    code = (
        "from tempest_fastapi_sdk.api import describe_exception\n"
        "from fastapi.exceptions import RequestValidationError\n"
        "from sqlalchemy.exc import IntegrityError\n"
        "item = {'type': 'x', 'loc': ('body', 'password'), 'msg': 'too short',\n"
        f"        'input': '{SECRET}'}}\n"
        "print(describe_exception(RequestValidationError([item])))\n"
        f"print(describe_exception(IntegrityError('', None, Exception('{SECRET}'))))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )

    assert SECRET not in completed.stdout
    assert "body.password: too short [x]" in completed.stdout
    assert "database message withheld from the log" in completed.stdout


def test_the_database_error_is_covered_too(log: LogUtils, tmp_path: Path) -> None:
    def duplicate() -> None:
        raise IntegrityError(
            "INSERT INTO users", None, Exception(f"Key (cpf)=({SECRET}) already exists")
        )

    line = _written(log, tmp_path, duplicate)

    assert SECRET not in json.dumps(line)
    assert logging.getLevelName(logging.ERROR) == line["level"]

"""The 5xx handlers keep the value a validation refused out of the log.

``str(pydantic.ValidationError)`` prints ``input_value='...'`` and FastAPI's
``ResponseValidationError`` prints ``input`` and ``ctx`` (#1207, #1222).
"""

from __future__ import annotations

import logging
import traceback
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.exceptions import (
    RequestValidationError,
    ResponseValidationError,
    ValidationException,
    WebSocketRequestValidationError,
)
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy.exc import IntegrityError
from starlette.requests import Request

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.alerts import dead_letter_alert, server_error_alert
from tempest_fastapi_sdk.api import (
    RedactedError,
    redact_database_errors,
    redact_rejected_values,
)
from tempest_fastapi_sdk.tasks import (
    DbDeadLetterSink,
    DeadLetter,
    make_dead_letter_model,
)

SECRET: str = "hunter2-" + "horse"

SUMMARY: str = (
    "pydantic_core._pydantic_core.ValidationError: 2 validation errors for "
    "SignupSchema: email (value_error), password (string_too_long); "
    "input withheld from the log"
)


class SignupSchema(BaseModel):
    """Refuses both fields, one with a message that quotes the value."""

    email: str
    password: str = Field(max_length=5)

    @field_validator("email")
    @classmethod
    def _refuse(cls, value: str) -> str:
        """Refuse every e-mail, quoting it.

        Args:
            value (str): What was sent.

        Returns:
            str: Never.

        Raises:
            ValueError: Always.
        """
        raise ValueError(f"bad e-mail {value}")


class CausedSchema(SignupSchema):
    """Chains the validators' own exceptions as the cause."""

    model_config = ConfigDict(validation_error_cause=True)


def _build(schema: type[SignupSchema] = SignupSchema) -> None:
    """Build ``schema`` from the secret, which always fails.

    Args:
        schema (type[SignupSchema]): What to build.
    """
    schema(email=SECRET, password=SECRET)


def _caught(raiser: Callable[[], None]) -> BaseException:
    """Return the exception ``raiser`` raises.

    Args:
        raiser (Callable[[], None]): What to run.

    Returns:
        BaseException: The exception, with its traceback.
    """
    try:
        raiser()
    except BaseException as error:
        return error
    raise AssertionError("unreachable")


def _formatted(error: BaseException) -> str:
    """Format ``error`` the way ``logging`` does.

    Args:
        error (BaseException): The exception.

    Returns:
        str: The whole traceback, chain included.
    """
    return "".join(traceback.format_exception(error))


def _as_cause() -> None:
    """Raise with the validation error in ``__cause__``.

    Raises:
        RuntimeError: Always.
    """
    try:
        _build()
    except ValidationError as error:
        raise RuntimeError("signup failed") from error


def _as_context() -> None:
    """Raise with the validation error in ``__context__``.

    Raises:
        RuntimeError: Always.
    """
    try:
        _build()
    except ValidationError:
        raise RuntimeError("signup failed")  # noqa: B904


def _in_a_group() -> None:
    """Raise a group holding a validation error and an ordinary one.

    Raises:
        ExceptionGroup: Always.
    """
    ordinary = KeyError("tenant")
    raise ExceptionGroup("batch", [_as_exception(_caught(_build)), ordinary])


def _as_exception(error: BaseException) -> Exception:
    """Narrow ``error`` to ``Exception``.

    Args:
        error (BaseException): A caught exception.

    Returns:
        Exception: The same object.
    """
    assert isinstance(error, Exception)
    return error


class TestRedactRejectedValues:
    def test_the_raw_text_leaks(self) -> None:
        text = str(_caught(_build))
        assert f"input_value='{SECRET}'" in text
        assert f"bad e-mail {SECRET}" in text

    def test_message_and_traceback_lose_the_value_and_keep_the_frames(self) -> None:
        error = _caught(_build)
        redacted = redact_rejected_values(error)
        assert isinstance(redacted, RedactedError)
        assert str(redacted) == SUMMARY
        text = _formatted(redacted)
        assert SECRET not in text
        assert "in _build" in text
        assert SECRET in str(error)

    @pytest.mark.parametrize("raiser", [_as_cause, _as_context, _in_a_group])
    def test_it_is_found_anywhere_in_the_chain(
        self, raiser: Callable[[], None]
    ) -> None:
        error = _caught(raiser)
        assert SECRET in _formatted(error)
        text = _formatted(redact_rejected_values(error))
        assert SECRET not in text
        assert SUMMARY in text
        assert "signup failed" in text or "KeyError: 'tenant'" in text

    def test_the_validators_own_exceptions_are_dropped(self) -> None:
        error = _caught(lambda: _build(CausedSchema))
        assert isinstance(error.__cause__, ExceptionGroup)
        redacted = redact_rejected_values(error)
        assert redacted.__cause__ is None
        assert SECRET not in _formatted(redacted)

    def test_what_was_being_handled_is_kept(self) -> None:
        def nested() -> None:
            try:
                raise KeyError("tenant")
            except KeyError:
                raise ResponseValidationError([{"input": SECRET}])  # noqa: B904

        text = _formatted(redact_rejected_values(_caught(nested)))
        assert "KeyError: 'tenant'" in text
        assert SECRET not in text

    def test_the_link_above_keeps_its_notes(self) -> None:
        error = _caught(_as_cause)
        error.add_note("while importing row 7")
        assert "while importing row 7" in _formatted(redact_rejected_values(error))

    @pytest.mark.parametrize(
        "kind",
        [
            RequestValidationError,
            ResponseValidationError,
            WebSocketRequestValidationError,
        ],
    )
    def test_fastapi_errors_lose_input_ctx_and_msg(
        self, kind: type[ValidationException]
    ) -> None:
        item = {
            "type": "value_error",
            "loc": ("body", "items", 0, "email"),
            "msg": f"bad {SECRET}",
            "input": SECRET,
            "ctx": {"error": SECRET},
        }
        error = kind([item], endpoint_ctx={"path": "POST /signup"})
        assert SECRET in str(error)
        assert str(redact_rejected_values(error)) == (
            f"fastapi.exceptions.{kind.__name__}: 1 validation error in "
            "POST /signup: body.items.0.email (value_error); "
            "input withheld from the log"
        )

    def test_an_item_that_is_not_a_mapping_is_not_printed(self) -> None:
        text = str(redact_rejected_values(RequestValidationError([SECRET])))
        assert text.endswith("1 validation error: unknown; input withheld from the log")

    def test_an_error_of_the_whole_model_has_a_location(self) -> None:
        error = _caught(lambda: _validate(SECRET))
        assert "SignupSchema: __root__ (model_type)" in str(
            redact_rejected_values(error)
        )

    def test_the_database_half_is_still_there(self) -> None:
        driver = ValueError(f"DETAIL: Key (cpf)=({SECRET}) already exists.")
        error = IntegrityError("INSERT", {}, driver)
        assert SECRET not in str(redact_rejected_values(error))
        assert str(redact_rejected_values(error)) == str(redact_database_errors(error))

    def test_an_ordinary_exception_is_returned_as_is(self) -> None:
        error = RuntimeError(SECRET)
        assert redact_rejected_values(error) is error

    def test_the_database_redactor_leaves_validation_alone(self) -> None:
        error = _caught(_build)
        assert redact_database_errors(error) is error


def _validate(value: object) -> None:
    """Validate ``value`` as a whole ``SignupSchema``.

    Args:
        value (object): What to validate.
    """
    SignupSchema.model_validate(value)


class OutSchema(BaseModel):
    """A response the route builds wrong."""

    password: str = Field(max_length=5)


@pytest.fixture
def client() -> TestClient:
    """Build an app whose routes fail while building a schema.

    Returns:
        TestClient: Its client, answering a ``500`` instead of raising.
    """
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/schema")
    async def schema() -> None:
        _build()

    @app.get("/cause")
    async def cause() -> None:
        _as_cause()

    @app.get("/response", response_model=OutSchema)
    async def response() -> dict[str, str]:
        return {"password": SECRET}

    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize(
    ("path", "summary"),
    [
        ("/schema", SUMMARY),
        ("/cause", SUMMARY),
        ("/response", "in GET /response: response.password (string_too_long)"),
    ],
)
def test_a_server_side_validation_error_is_a_redacted_500(
    client: TestClient, caplog: pytest.LogCaptureFixture, path: str, summary: str
) -> None:
    with caplog.at_level(logging.INFO):
        response = client.get(path)
    assert response.status_code == 500
    assert response.json() == {
        "detail": "Internal server error",
        "code": "INTERNAL_SERVER_ERROR",
        "details": {},
    }
    failures = [record for record in caplog.records if record.exc_info]
    assert [record.levelno for record in failures] == [logging.ERROR]
    assert summary in caplog.text
    assert SECRET not in caplog.text


class TestOtherReaders:
    """Everything else whose ``redact_exception`` defaults to the redactor."""

    def test_alerts(self) -> None:
        scope = {"type": "http", "method": "GET", "path": "/x", "headers": []}
        error = _as_exception(_caught(_build))
        alert = server_error_alert(Request(scope), error)
        text = alert.model_dump_json()
        assert "password (string_too_long)" in text
        assert SECRET not in text

    def test_dead_letter_alert(self) -> None:
        error = _caught(_build)
        letter = DeadLetter("import_users", "1", error, retries=0)
        text = dead_letter_alert(letter).model_dump_json()
        assert "password (string_too_long)" in text
        assert SECRET not in text

    def test_dead_letter_row(self) -> None:
        sink = DbDeadLetterSink(None, make_dead_letter_model())  # type: ignore[arg-type]
        text = sink._error_of(_caught(_build))
        assert "password (string_too_long)" in text
        assert SECRET not in text

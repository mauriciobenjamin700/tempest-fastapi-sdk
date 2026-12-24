"""The 5xx handlers keep the value a validation refused out of the log.

``str(pydantic.ValidationError)`` prints ``input_value='...'`` and FastAPI's
``ResponseValidationError`` prints ``input`` and ``ctx`` (#1207, #1222).
"""

from __future__ import annotations

import logging
import traceback
from collections.abc import Callable
from types import SimpleNamespace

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
from tempest_fastapi_sdk.api._validation_text import (
    MAX_DESCRIBED_ERRORS,
    WITHHELD_VALIDATION_MESSAGE,
    describe_validation_errors,
)
from tempest_fastapi_sdk.tasks import (
    DbDeadLetterSink,
    DeadLetter,
    make_dead_letter_model,
)

SECRET: str = "hunter2-" + "horse"

SUMMARY: str = (
    "pydantic_core._pydantic_core.ValidationError: SignupSchema: 2 validation "
    "errors; email: message withheld: it repeats the input [value_error]; "
    "password: String should have at most 5 characters [string_too_long]"
)

TEMPLATE: str = "string_too_short"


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

    @pytest.mark.parametrize("redact", [redact_rejected_values, redact_database_errors])
    def test_a_wrapper_that_quotes_the_text_is_cleaned(
        self, redact: Callable[[BaseException], BaseException]
    ) -> None:
        driver = ValueError(f"DETAIL: Key (cpf)=({SECRET}) already exists.")
        refused = (
            _caught(_build)
            if redact is redact_rejected_values
            else IntegrityError("INSERT", {}, driver)
        )

        def wrap() -> None:
            outer = RuntimeError(f"signup failed: {refused}")
            outer.add_note(f"detail: {refused}")
            raise outer from refused

        error = _caught(wrap)
        assert SECRET in str(error)
        text = _formatted(redact(error))
        assert SECRET not in text
        assert "RuntimeError: signup failed: " in text
        assert "detail: " in text

    def test_a_summary_that_fails_does_not_bring_the_text_back(self) -> None:
        class BrokenError(RequestValidationError):
            """Its ``errors()`` raises."""

            def errors(self) -> list[object]:
                raise LookupError(SECRET)

        text = str(redact_rejected_values(BrokenError([{"input": SECRET}])))
        assert text.endswith("text withheld: its summary raised LookupError")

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
    def test_fastapi_errors_lose_input_and_ctx(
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
            f"fastapi.exceptions.{kind.__name__}: POST /signup: 1 validation "
            "error; body.items.0.email: message withheld: it repeats the input "
            "[value_error]"
        )

    def test_an_item_that_is_not_a_mapping_is_not_printed(self) -> None:
        text = str(redact_rejected_values(RequestValidationError([SECRET])))
        assert SECRET not in text
        assert text.endswith("entry withheld: it is not a mapping [unknown]")

    def test_an_error_of_the_whole_model_has_no_location(self) -> None:
        text = str(redact_rejected_values(_caught(lambda: _validate(SECRET))))
        assert "1 validation error; Input should be a valid dictionary" in text
        assert text.endswith("[model_type]")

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


class TestTheMessageRule:
    """``msg`` stays unless it quotes a value of the input."""

    @staticmethod
    def _text(message: str, value: object, kind: str = "value_error") -> str:
        """Summarize one entry whose message is ``message``.

        Args:
            message (str): The entry's ``msg``.
            value (object): The entry's ``input``.
            kind (str): The entry's ``type``.

        Returns:
            str: The summary.
        """
        return describe_validation_errors(
            [{"type": kind, "loc": ("cpf",), "msg": message, "input": value}]
        )

    def test_a_message_that_does_not_quote_is_kept(self) -> None:
        assert self._text("Value error, pick another", SECRET) == (
            "1 validation error; cpf: Value error, pick another [value_error]"
        )

    @pytest.mark.parametrize(
        ("message", "value"),
        [
            (f"{SECRET} is weak", SECRET),
            (f"{SECRET.upper()} is weak", SECRET),
            ("invalid CPF 12345678900", "123.456.789-00"),
            ("invalid CPF 123.456.789-00", b"12345678900"),
            (f"wrong pair a/{SECRET}", {"login": {"password": [SECRET]}}),
            ("odd amount 4217", 4217),
            ("no @@@ allowed", "@@@"),
            (f"wrong {SECRET}", SimpleNamespace(password=SECRET)),
            (f"bad token x{SECRET}y", {"token": SECRET}),
            ("wrong cvv123", {"cvv": "123"}),
            ("CVV 1-2-3 refused", {"cvv": "123"}),
            ("unknown contact ana@example.com", {"by": {"ana@example.com": 1}}),
            ("unknown document 12345678900", {"by": {"12345678900": None}}),
        ],
    )
    def test_a_message_that_quotes_a_value_is_withheld(
        self, message: str, value: object
    ) -> None:
        assert self._text(message, value) == (
            f"1 validation error; cpf: {WITHHELD_VALIDATION_MESSAGE} [value_error]"
        )

    @pytest.mark.parametrize(
        ("message", "value"),
        [
            ("invalid period", {"id": 77, "name": "Zuleide"}),
            ("start must come before end", {"start": "2026-02", "end": "2026-01"}),
            ("quantity must be at most 10", {"quantity": 1}),
            ("resposta fora do prazo", {"uf": "SP"}),
        ],
    )
    def test_a_field_name_or_a_short_value_inside_a_word_is_not_a_quote(
        self, message: str, value: object
    ) -> None:
        assert self._text(message, value) == (
            f"1 validation error; cpf: {message} [value_error]"
        )

    def test_a_custom_type_is_checked_and_a_template_is_not(self) -> None:
        assert WITHHELD_VALIDATION_MESSAGE in self._text("8 is weak", "8", "weak")
        text = self._text("String should have at least 8 characters", "8", TEMPLATE)
        assert "at least 8 characters" in text

    def test_a_piece_of_the_value_is_not_recognized(self) -> None:
        """The documented limit: only a whole value counts as a quote."""
        assert "ends in 8900" in self._text("ends in 8900", "12345678900")

    def test_the_list_is_capped_and_stays_on_one_line(self) -> None:
        total = MAX_DESCRIBED_ERRORS + 5
        text = describe_validation_errors(
            {"type": "missing", "loc": (n, "a\nERROR forged"), "msg": "Field required"}
            for n in range(total)
        )
        assert text.startswith(f"{total} validation errors; 0.a ERROR forged: Field")
        assert text.endswith("; and 5 more")
        assert "\n" not in text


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
        (
            "/response",
            "GET /response: 1 validation error; response.password: String "
            "should have at most 5 characters [string_too_long]",
        ),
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
        assert "[string_too_long]" in text
        assert SECRET not in text

    def test_dead_letter_alert(self) -> None:
        error = _caught(_build)
        letter = DeadLetter("import_users", "1", error, retries=0)
        text = dead_letter_alert(letter).model_dump_json()
        assert "[string_too_long]" in text
        assert SECRET not in text

    def test_dead_letter_row(self) -> None:
        sink = DbDeadLetterSink(None, make_dead_letter_model())  # type: ignore[arg-type]
        text = sink._error_of(_caught(_build))
        assert "[string_too_long]" in text
        assert SECRET not in text

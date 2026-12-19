"""The ``tempest-agents`` core raises the SDK's exceptions through the SDK path.

Since 1.3.1 (#1099) the AI core lives in ``tempest-agents``, whose raise
sites build their exception with ``make_error``. Unregistered, that is a
``TempestError`` category (``TempestAgentsError`` is the same class since
``tempest-agents`` 0.1.1), which FastAPI turns into a ``500``. The SDK
registers its own classes (``tempest_fastapi_sdk/_agents_errors.py``), so a
service on 1.3.0 behaviour keeps the same status **without**
``register_exception_handlers``, because ``ValidationException`` and
``FileTooLargeException`` inherit from ``HTTPException``.

The expected bodies were measured against 1.3.0, with the same app and the
same calls, in a clean environment (``uv run --isolated --no-project
--with "tempest-fastapi-sdk==1.3.0" --with numpy --with av --with httpx
--with httpx2 python probe.py``).
"""

from __future__ import annotations

import io
import wave
from collections.abc import Iterator

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tempest_agents.errors import (
    ErrorKindEnum,
    InvalidInputError,
    make_error,
)

from tempest_fastapi_sdk import AppException, register_exception_handlers
from tempest_fastapi_sdk.exceptions import (
    ConflictException,
    FileTooLargeException,
    ForbiddenException,
    NotFoundException,
    TooManyRequestsException,
    UnauthorizedException,
    ValidationException,
)
from tempest_fastapi_sdk.genai import OpenAICompatSpeech
from tempest_fastapi_sdk.genai.audio.decoding import load_audio

pytest.importorskip("numpy")
pytest.importorskip("av")


def _wav(seconds: float, *, rate: int = 16000, channels: int = 1) -> bytes:
    """Build a silent 16-bit PCM WAV.

    Args:
        seconds (float): Duration.
        rate (int): Sample rate in Hz.
        channels (int): Channel count.

    Returns:
        bytes: The WAV file.
    """
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(channels)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(b"\x00\x00" * channels * int(rate * seconds))
    return buffer.getvalue()


def _app() -> FastAPI:
    """Build an app whose routes call a real core raise site.

    Returns:
        FastAPI: The app, with no exception handler registered.
    """
    app = FastAPI()

    @app.get("/long")
    def long() -> dict[str, str]:
        load_audio(_wav(1.0), max_seconds=0.1, target_rate=16000)
        return {}

    @app.get("/channels")
    def channels() -> dict[str, str]:
        load_audio(_wav(0.1, channels=9), target_rate=16000)
        return {}

    @app.get("/rate")
    def rate() -> dict[str, str]:
        load_audio(_wav(0.1, rate=1000), target_rate=16000)
        return {}

    @app.get("/too-large")
    async def too_large() -> dict[str, str]:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(413, json={"error": {"message": "too big"}})

        speech = OpenAICompatSpeech(
            "base",
            api_key="tk-test",
            base_url="https://speech.test/v1",
            transport=httpx.MockTransport(handler),
        )
        await speech.transcribe(b"1234")
        return {}

    return app


class TestWithoutHandlers:
    """Same status as 1.3.0, through ``HTTPException`` inheritance alone."""

    @pytest.mark.parametrize(
        ("path", "detail"),
        [
            ("/long", "audio is longer than 0.1 s"),
            ("/channels", "audio has 9 channels; at most 8"),
            (
                "/rate",
                "audio sample rate 1000 Hz is outside the accepted range "
                "8000-192000 Hz",
            ),
        ],
    )
    def test_input_errors_answer_422(self, path: str, detail: str) -> None:
        client = TestClient(_app(), raise_server_exceptions=False)

        response = client.get(path)

        assert response.status_code == 422
        assert response.json() == {"detail": detail}

    def test_a_payload_too_large_answers_413(self) -> None:
        client = TestClient(_app(), raise_server_exceptions=False)

        response = client.get("/too-large")

        assert response.status_code == 413
        assert response.json() == {"detail": "too big"}


class TestWithHandlers:
    def test_code_and_details_are_the_1_3_0_ones(self) -> None:
        app = _app()
        register_exception_handlers(app)
        client = TestClient(app, raise_server_exceptions=False)

        response = client.get("/channels")

        assert response.status_code == 422
        assert response.json() == {
            "detail": "audio has 9 channels; at most 8",
            "code": "VALIDATION_ERROR",
            "details": {"max_channels": 8},
        }


class TestRegistry:
    def test_the_raised_exception_is_the_sdk_class(self) -> None:
        with pytest.raises(ValidationException) as caught:
            load_audio(_wav(1.0), max_seconds=0.1, target_rate=16000)

        assert caught.value.details == {"max_seconds": 0.1}

    @pytest.mark.parametrize(
        ("kind", "expected"),
        [
            (ErrorKindEnum.INVALID_INPUT, ValidationException),
            (ErrorKindEnum.NOT_FOUND, NotFoundException),
            (ErrorKindEnum.FORBIDDEN, ForbiddenException),
            (ErrorKindEnum.PAYLOAD_TOO_LARGE, FileTooLargeException),
            (ErrorKindEnum.UNAUTHORIZED, UnauthorizedException),
            (ErrorKindEnum.CONFLICT, ConflictException),
            (ErrorKindEnum.TOO_MANY_REQUESTS, TooManyRequestsException),
        ],
    )
    def test_every_kind_builds_its_sdk_exception(
        self, kind: ErrorKindEnum, expected: type[Exception]
    ) -> None:
        error = make_error(kind, "boom", code="X_CODE", details={"a": 1})

        assert type(error) is expected
        assert isinstance(error, AppException)
        assert (error.message, error.code, error.details) == (
            "boom",
            "X_CODE",
            {"a": 1},
        )

    def test_a_missing_code_keeps_the_class_default(self) -> None:
        error = make_error(ErrorKindEnum.NOT_FOUND, "gone")

        assert isinstance(error, NotFoundException)
        assert error.code == NotFoundException.code


@pytest.fixture
def unregistered() -> Iterator[None]:
    """Remove every SDK registration for one test, then put it back.

    Since ``tempest-agents`` 0.1.1 the registry is ``tempest_common.errors``'s,
    and the SDK registers there twice: the lazy factories by kind and the
    classes by category (``register_error_class``). Both are emptied, so
    the core falls back to the framework-free category.

    Yields:
        None: Control to the test, with nothing registered.
    """
    from tempest_common.errors import factories

    saved_factories = dict(factories._FACTORIES)
    saved_classes = dict(factories._CLASS_FACTORIES)
    factories._FACTORIES.clear()
    factories._CLASS_FACTORIES.clear()
    try:
        yield
    finally:
        factories._FACTORIES.clear()
        factories._FACTORIES.update(saved_factories)
        factories._CLASS_FACTORIES.clear()
        factories._CLASS_FACTORIES.update(saved_classes)


@pytest.mark.usefixtures("unregistered")
def test_without_the_registration_the_route_answers_500() -> None:
    """The proof the registration is what keeps the ``422``.

    With the factories removed, the core raises its own
    ``InvalidInputError``, which is no ``HTTPException``: the same route
    answers ``500``.
    """
    with pytest.raises(InvalidInputError):
        load_audio(_wav(1.0), max_seconds=0.1, target_rate=16000)
    client = TestClient(_app(), raise_server_exceptions=False)

    assert client.get("/long").status_code == 500


def test_the_lazy_factory_alone_keeps_the_422() -> None:
    """The factories are enough when the class registry is empty.

    ``import tempest_fastapi_sdk.genai`` cannot import the exceptions (it is
    framework-free), so before anything imports them only the lazy
    factories stand between the core and a ``500``.
    """
    from tempest_common.errors import factories

    saved_classes = dict(factories._CLASS_FACTORIES)
    factories._CLASS_FACTORIES.clear()
    try:
        error = make_error(ErrorKindEnum.INVALID_INPUT, "boom")
    finally:
        factories._CLASS_FACTORIES.update(saved_classes)

    assert type(error) is ValidationException

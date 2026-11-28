"""Tests for ``OpenAICompatSpeech.synthesize`` (remote TTS, OpenAI wire).

The server is an ``httpx.MockTransport``. The request body is the
``CreateSpeechRequest`` schema of the OpenAI spec plus the ``language`` and
``reference_audio`` extension fields ``tempest-ai`` reads; the error bodies
are the shapes ``tempest-ai`` documents (``{"error": {"message", "code"}}``).
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.exceptions import FileTooLargeException, ValidationException
from tempest_fastapi_sdk.genai import (
    DEFAULT_SPEECH_MODEL,
    SPEECH_RESPONSE_FORMAT,
    HostedAPIError,
    HostedAuthenticationError,
    OpenAICompatSpeech,
    make_genai_router,
)
from tempest_fastapi_sdk.genai.audio import LanguageEnum, SpeechSynthesizer

BASE_URL: str = "https://ai.buscar.app.br/api/openai/v1"
"""The ``tempest-ai`` OpenAI-compatible root the docs use."""

WAV: bytes = b"RIFF" + b"\x01" * 64
"""Opaque audio bytes the mock server answers with."""

CLIP: bytes = b"RIFF" + b"\x02" * 32
"""Opaque reference-clip bytes; the mock server never decodes them."""


def _speech(handler: Any, **kwargs: Any) -> OpenAICompatSpeech:
    """Build an ``OpenAICompatSpeech`` whose server is ``handler``.

    Args:
        handler (Any): The ``httpx.MockTransport`` handler.
        **kwargs (Any): Extra constructor arguments.

    Returns:
        OpenAICompatSpeech: The client under test.
    """
    return OpenAICompatSpeech(
        "base",
        api_key="tk-test",
        base_url=BASE_URL,
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def _error(status: int, message: str, code: str) -> httpx.Response:
    """Build an OpenAI-shaped error response.

    Args:
        status (int): The HTTP status.
        message (str): ``error.message``.
        code (str): ``error.code``.

    Returns:
        httpx.Response: The response.
    """
    return httpx.Response(
        status,
        json={
            "error": {"message": message, "type": "invalid_request_error", "code": code}
        },
    )


class Recorder:
    """A mock server that answers WAV and keeps every request."""

    def __init__(self) -> None:
        """Start with no requests seen."""
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Record the request and answer with ``WAV``.

        Args:
            request (httpx.Request): The incoming request.

        Returns:
            httpx.Response: A ``200`` with ``audio/wav`` bytes.
        """
        self.requests.append(request)
        return httpx.Response(200, content=WAV, headers={"content-type": "audio/wav"})

    def body(self, index: int = 0) -> dict[str, Any]:
        """Decode the JSON body of one recorded request.

        Args:
            index (int): Which request.

        Returns:
            dict[str, Any]: The parsed body.
        """
        decoded: dict[str, Any] = json.loads(self.requests[index].content)
        return decoded


class TestRequestShape:
    async def test_url_header_and_minimal_body(self) -> None:
        server = Recorder()
        audio = await _speech(server).synthesize("Olá, tudo bem?")
        request = server.requests[0]
        assert audio == WAV
        assert request.method == "POST"
        assert str(request.url) == f"{BASE_URL}/audio/speech"
        assert request.headers["Authorization"] == "Bearer tk-test"
        assert request.headers["Content-Type"] == "application/json"
        assert server.body() == {
            "model": DEFAULT_SPEECH_MODEL,
            "input": "Olá, tudo bem?",
            "response_format": SPEECH_RESPONSE_FORMAT,
        }

    async def test_speech_model_is_the_model_sent(self) -> None:
        server = Recorder()
        await _speech(server, speech_model="tts-1").synthesize("oi")
        assert server.body()["model"] == "tts-1"

    async def test_voice_and_language_are_sent(self) -> None:
        server = Recorder()
        await _speech(server).synthesize("oi", voice="Ana Florence", language="pt")
        body = server.body()
        assert body["voice"] == "Ana Florence"
        assert body["language"] == "pt"

    async def test_speaker_is_an_alias_of_voice(self) -> None:
        server = Recorder()
        await _speech(server).synthesize("oi", speaker="Ana Florence")
        assert server.body()["voice"] == "Ana Florence"

    async def test_same_voice_and_speaker_are_accepted(self) -> None:
        server = Recorder()
        await _speech(server).synthesize("oi", voice="Ana", speaker="Ana")
        assert server.body()["voice"] == "Ana"

    async def test_different_voice_and_speaker_are_refused(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("no request expected")

        with pytest.raises(ValueError, match="voice and speaker"):
            await _speech(handler).synthesize("oi", voice="Ana", speaker="Bia")

    async def test_language_enum_resolves_to_the_iso_code(self) -> None:
        server = Recorder()
        await _speech(server).synthesize("oi", language=LanguageEnum.PT_BR)
        assert server.body()["language"] == "pt"

    async def test_raw_language_is_sent_as_given(self) -> None:
        server = Recorder()
        await _speech(server).synthesize("你好", language="zh-cn")
        assert server.body()["language"] == "zh-cn"

    async def test_clip_bytes_go_out_base64(self) -> None:
        server = Recorder()
        await _speech(server).synthesize("oi", speaker_wav=CLIP)
        encoded = server.body()["reference_audio"]
        assert base64.b64decode(encoded) == CLIP
        assert not encoded.startswith("data:")

    async def test_clip_path_is_read(self, tmp_path: Path) -> None:
        clip = tmp_path / "voz.webm"
        clip.write_bytes(CLIP)
        server = Recorder()
        await _speech(server).synthesize("oi", speaker_wav=str(clip))
        assert base64.b64decode(server.body()["reference_audio"]) == CLIP

    async def test_missing_clip_names_the_file_only(self, tmp_path: Path) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("no request expected")

        with pytest.raises(FileNotFoundError) as caught:
            await _speech(handler).synthesize(
                "oi", speaker_wav=tmp_path / "secret" / "voz.wav"
            )
        assert str(tmp_path) not in str(caught.value)
        assert "voz.wav" in str(caught.value)

    async def test_out_path_gets_the_same_bytes(self, tmp_path: Path) -> None:
        target = tmp_path / "out.wav"
        audio = await _speech(Recorder()).synthesize("oi", out_path=target)
        assert target.read_bytes() == audio == WAV


class TestErrors:
    async def test_401_is_an_authentication_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _error(401, "Chave de API ausente", "INVALID_API_KEY")

        with pytest.raises(HostedAuthenticationError):
            await _speech(handler).synthesize("oi")

    @pytest.mark.parametrize("status", [400, 422])
    async def test_input_refusal_is_a_validation_exception(self, status: int) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _error(status, "voz desconhecida", "UNKNOWN_VOICE")

        with pytest.raises(ValidationException) as caught:
            await _speech(handler).synthesize("oi", voice="x")
        assert caught.value.message == "voz desconhecida"
        assert caught.value.details["server_code"] == "UNKNOWN_VOICE"

    async def test_413_is_file_too_large(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _error(413, "amostra grande demais", "REFERENCE_AUDIO_TOO_LARGE")

        with pytest.raises(FileTooLargeException) as caught:
            await _speech(handler).synthesize("oi", speaker_wav=CLIP)
        assert caught.value.details["server_code"] == "REFERENCE_AUDIO_TOO_LARGE"

    async def test_404_is_a_hosted_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _error(404, "TTS desligado", "CAPABILITY_DISABLED")

        with pytest.raises(HostedAPIError) as caught:
            await _speech(handler).synthesize("oi")
        assert caught.value.status_code == 404

    async def test_empty_success_body_is_refused(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"")

        with pytest.raises(ValueError, match="empty body"):
            await _speech(handler).synthesize("oi")


class TestRouterAndProtocol:
    def test_satisfies_speech_synthesizer(self) -> None:
        speech = OpenAICompatSpeech("base", api_key="tk")
        assert isinstance(speech, SpeechSynthesizer)

    def test_tts_route_forwards_speaker_and_language(self) -> None:
        server = Recorder()
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(make_genai_router(text_to_speech=_speech(server)))
        resp = TestClient(app).post(
            "/api/genai/tts",
            json={"text": "Olá", "language": "pt", "speaker": "Ana Florence"},
        )
        assert resp.status_code == 200
        assert resp.content == WAV
        assert server.body()["voice"] == "Ana Florence"
        assert server.body()["language"] == "pt"

"""Tests for the Ollama speech backend (TTS, STT and voices).

The daemon is replaced by ``httpx.MockTransport``. Every response body below
is a shape captured from Ollama 0.40.13 on 2026-10-31, including the streamed
WAV header whose RIFF and ``data`` sizes are ``0xFFFFFFFF``.
"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.genai import OllamaSpeech
from tempest_fastapi_sdk.genai.ollama_speech import (
    PCM_MEDIA_TYPE,
)

CAPTURED_HEADER: bytes = bytes.fromhex(
    "52494646ffffffff57415645666d74201000000001000100"
    "c05d000080bb00000200100064617461ffffffff",
)
"""The first 44 bytes of a ``/v1/audio/speech`` WAV from Ollama 0.40.13."""

SAMPLES: bytes = b"\x01\x00" * 2400
"""0.1 s of 16-bit mono 24 kHz audio."""

STREAMED_WAV: bytes = CAPTURED_HEADER + SAMPLES


def _speech(handler: Any) -> OllamaSpeech:
    """Build an ``OllamaSpeech`` whose daemon is ``handler``.

    Args:
        handler (Any): The ``httpx.MockTransport`` handler.

    Returns:
        OllamaSpeech: An instance bound to the mock transport.
    """
    return OllamaSpeech("lfm3-audio", transport=httpx.MockTransport(handler))


class TestSpeechResponse:
    """``speech_response`` primes the first chunk so a refusal is a 422."""

    def _app(self, handler: Any, **kwargs: Any) -> TestClient:
        speech = _speech(handler)
        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/speak")
        async def speak(text: str) -> Response:
            """Stream the speech.

            Args:
                text (str): The text.

            Returns:
                Response: The streamed audio.
            """
            return await speech.speech_response(text, **kwargs)

        return TestClient(app, raise_server_exceptions=False)

    def test_unknown_voice_is_a_422_not_an_empty_200(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"error": {"message": "voice not found"}})

        response = self._app(handler, voice="nope").get("/speak", params={"text": "oi"})
        assert response.status_code == 422
        assert response.json()["detail"] == "voice not found"

    def test_audio_streams_whole_with_the_pcm_media_type(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=SAMPLES)

        response = self._app(handler).get("/speak", params={"text": "oi"})
        assert response.status_code == 200
        assert response.content == SAMPLES
        assert response.headers["content-type"] == PCM_MEDIA_TYPE

    def test_wav_gets_the_wav_media_type(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=STREAMED_WAV)

        response = self._app(handler, response_format="wav").get(
            "/speak", params={"text": "oi"}
        )
        assert response.headers["content-type"] == "audio/wav"
        assert response.content == STREAMED_WAV

    def test_empty_body_is_an_empty_200(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"")

        response = self._app(handler).get("/speak", params={"text": "oi"})
        assert response.status_code == 200
        assert response.content == b""

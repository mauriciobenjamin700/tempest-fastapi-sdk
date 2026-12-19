"""Tests for ``OpenAICompatSpeech`` (remote transcription, OpenAI wire).

The server is an ``httpx.MockTransport``. The ``verbose_json`` body follows
the ``CreateTranscriptionResponseVerboseJson`` schema of the OpenAI spec; the
error bodies are the shapes ``tempest-ai`` documents in its OpenAPI
(``{"error": {"message", "type", "param", "code"}}``).
"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.genai import (
    OpenAICompatSpeech,
    make_genai_router,
)

BASE_URL: str = "https://ai.buscar.app.br/api/openai/v1"
"""The ``tempest-ai`` OpenAI-compatible root the docs use."""

VERBOSE: dict[str, Any] = {
    "task": "transcribe",
    "language": "pt",
    "duration": 3.5,
    "text": " Olá, tudo bem? ",
    "segments": [
        {"id": 0, "start": 0.0, "end": 1.5, "text": " Olá, "},
        {"id": 1, "start": 1.5, "end": 3.5, "text": " tudo bem? "},
    ],
}
"""A ``verbose_json`` transcription body."""

AUDIO: bytes = b"RIFF" + b"\x00" * 64
"""Opaque audio bytes; the mock server never decodes them."""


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


def _field(body: bytes, name: str) -> str | None:
    """Read one plain form field out of a multipart body.

    Args:
        body (bytes): The raw multipart request body.
        name (str): The field name.

    Returns:
        str | None: The field value, or ``None`` when the field is absent.
    """
    marker = f'name="{name}"\r\n\r\n'.encode()
    start = body.find(marker)
    if start < 0:
        return None
    start += len(marker)
    end = body.find(b"\r\n", start)
    return body[start:end].decode()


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
            "error": {
                "message": message,
                "type": "invalid_request_error",
                "param": None,
                "code": code,
            },
        },
    )


class TestErrors:
    def test_errors_reach_the_router_as_their_status(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if b"big" in request.content:
                return _error(413, "grande demais", "AUDIO_TOO_LARGE")
            return _error(400, "áudio inválido", "INVALID_AUDIO")

        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(make_genai_router(speech_to_text=_speech(handler)))
        client = TestClient(app)
        bad = client.post(
            "/api/genai/transcribe",
            files={"file": ("clip.wav", b"1234", "audio/wav")},
        )
        big = client.post(
            "/api/genai/transcribe",
            files={"file": ("clip.wav", b"big", "audio/wav")},
        )
        assert bad.status_code == 422
        assert big.status_code == 413


class TestRouter:
    def test_transcribe_route(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=VERBOSE)

        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(make_genai_router(speech_to_text=_speech(handler)))
        resp = TestClient(app).post(
            "/api/genai/transcribe?language=pt",
            files={"file": ("clip.wav", AUDIO, "audio/wav")},
        )
        assert resp.status_code == 200
        assert resp.json()["text"] == "Olá, tudo bem?"


class TestRouterPrompt:
    def _client(self, handler: Any) -> TestClient:
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(make_genai_router(speech_to_text=_speech(handler)))
        return TestClient(app)

    def test_prompt_form_field_reaches_the_server(self) -> None:
        seen: list[bytes] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.content)
            return httpx.Response(200, json=VERBOSE)

        resp = self._client(handler).post(
            "/api/genai/transcribe",
            files={"file": ("clip.wav", AUDIO, "audio/wav")},
            data={"prompt": "Picos, Teresina"},
        )
        assert resp.status_code == 200
        assert _field(seen[0], "prompt") == "Picos, Teresina"

    def test_prompt_over_the_limit_is_a_422_without_a_request(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("no request expected")

        resp = self._client(handler).post(
            "/api/genai/transcribe",
            files={"file": ("clip.wav", AUDIO, "audio/wav")},
            data={"prompt": "x" * 100_001},
        )
        assert resp.status_code == 422
        assert resp.json()["details"]["field"] == "prompt"

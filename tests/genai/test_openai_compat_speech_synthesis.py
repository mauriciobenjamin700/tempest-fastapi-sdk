"""Tests for ``OpenAICompatSpeech.synthesize`` (remote TTS, OpenAI wire).

The server is an ``httpx.MockTransport``. The request body is the
``CreateSpeechRequest`` schema of the OpenAI spec plus the ``language`` and
``reference_audio`` extension fields ``tempest-ai`` reads; the error bodies
are the shapes ``tempest-ai`` documents (``{"error": {"message", "code"}}``).
"""

from __future__ import annotations

import json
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

WAV: bytes = b"RIFF" + b"\x01" * 64
"""Opaque audio bytes the mock server answers with."""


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


class TestRouterAndProtocol:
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

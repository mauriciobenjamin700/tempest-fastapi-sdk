"""Tests for ``OpenAICompatSpeech.synthesize_stream`` (remote streamed TTS).

The server is an ``httpx.MockTransport`` answering raw PCM in pieces cut
anywhere, including through a sample. The client asks for
``response_format: "pcm"`` and ``stream_format: "audio"``, re-aligns the
pieces to whole 16-bit samples and raises the typed errors before the
first piece.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from tempest_fastapi_sdk.exceptions import ValidationException
from tempest_fastapi_sdk.genai import (
    STREAM_FORMAT,
    STREAM_RESPONSE_FORMAT,
    OpenAICompatSpeech,
)
from tempest_fastapi_sdk.genai.audio import StreamingSpeechSynthesizer

BASE_URL: str = "https://ai.example.dev/api/openai/v1"


async def _pieces(chunks: list[bytes]) -> AsyncIterator[bytes]:
    """Serve ``chunks`` one by one, as a server flushing audio.

    Args:
        chunks (list[bytes]): The body pieces.

    Yields:
        bytes: Each piece.
    """
    for chunk in chunks:
        yield chunk


def _speech(handler: Any) -> OpenAICompatSpeech:
    """Build a client whose server is ``handler``.

    Args:
        handler (Any): The ``httpx.MockTransport`` handler.

    Returns:
        OpenAICompatSpeech: The client under test.
    """
    return OpenAICompatSpeech(
        "base",
        api_key="tk-test",
        base_url=BASE_URL,
        transport=httpx.MockTransport(handler),
    )


async def test_streams_pcm_realigned_to_whole_samples() -> None:
    """Odd-sized reads come out as even pieces, nothing lost or reordered."""
    seen: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            content=_pieces([b"\x01\x02\x03", b"\x04", b"\x05\x06\x07\x08"]),
            headers={"content-type": "audio/pcm"},
        )

    speech = _speech(handler)
    pieces = [
        piece
        async for piece in speech.synthesize_stream(
            "olá", voice="Ana Florence", language="pt"
        )
    ]

    assert all(len(piece) % 2 == 0 for piece in pieces)
    assert b"".join(pieces) == bytes(range(1, 9))
    assert seen["url"] == f"{BASE_URL}/audio/speech"
    body = seen["body"]
    assert body["response_format"] == STREAM_RESPONSE_FORMAT == "pcm"
    assert body["stream_format"] == STREAM_FORMAT == "audio"
    assert (body["input"], body["voice"], body["language"]) == (
        "olá",
        "Ana Florence",
        "pt",
    )


async def test_input_error_is_raised_before_any_piece() -> None:
    """A ``400`` becomes ``ValidationException`` with the server's message."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"error": {"message": "voz desconhecida", "code": "BAD_VOICE"}},
        )

    with pytest.raises(ValidationException, match="voz desconhecida"):
        async for _ in _speech(handler).synthesize_stream("olá", voice="x"):
            pass


def test_client_satisfies_the_streaming_protocol() -> None:
    """``OpenAICompatSpeech`` is a ``StreamingSpeechSynthesizer``."""
    assert isinstance(OpenAICompatSpeech("m", api_key="k"), StreamingSpeechSynthesizer)

"""Tests for the bounded audio decoder every audio engine shares.

The upload routes cap the bytes a client sends, and that cap was the only
bound: a WAV header declares its own sample rate and a codec packs a long
stretch of audio into few bytes, so a few kilobytes could ask for hours of
decoded samples. These tests pin the two checks that keep decoded work
proportional to the upload, through the decoder itself, through each
engine, and through both routers that accept audio. No model is loaded:
the engines carry fakes that record what reached them.
"""

from __future__ import annotations

import io
import struct
import wave
from collections.abc import AsyncIterator
from typing import Any

import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.genai import make_genai_router
from tempest_fastapi_sdk.genai.audio import (
    MIN_SOURCE_RATE,
    ConversationTranscriber,
    SpeakerDiarizer,
    SpeechToText,
    make_voice_router,
)

RATE: int = 16_000


def _pcm_wav(
    rate: int,
    frames: int,
    *,
    width: int = 2,
    channels: int = 1,
) -> bytes:
    """Build a PCM WAV byte for byte, so the header can declare any rate.

    The standard library's writer refuses a zero rate, and the forged
    header is the thing under test.

    Args:
        rate (int): The declared sample rate, written as-is.
        frames (int): How many frames of silence follow.
        width (int): Bytes per sample.
        channels (int): Channel count.

    Returns:
        bytes: The RIFF/WAVE file.
    """
    silence = b"\x80" if width == 1 else b"\x00" * width
    data = silence * frames * channels
    fmt = struct.pack(
        "<HHIIHH",
        1,
        channels,
        rate,
        rate * width * channels,
        width * channels,
        width * 8,
    )
    body = (
        b"WAVE"
        + b"fmt "
        + struct.pack("<I", len(fmt))
        + fmt
        + b"data"
        + struct.pack("<I", len(data))
        + data
    )
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _tone_wav(rate: int, seconds: float, *, channels: int = 1) -> bytes:
    """Build a real 16-bit WAV holding a tone.

    Args:
        rate (int): Sample rate.
        seconds (float): Duration.
        channels (int): Channel count.

    Returns:
        bytes: The WAV file.
    """
    count = int(rate * seconds) * channels
    samples = (np.sin(np.arange(count) / 10.0) * 8_000).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(samples.tobytes())
    return buffer.getvalue()


ONE_HZ_WAV: bytes = _pcm_wav(1, 2_000)
"""4044 bytes declaring 1 Hz: 2000 frames that resample to 2000 seconds."""


class _RecordingWhisper:
    """Stands in for a loaded Whisper model and records its input."""

    def __init__(self) -> None:
        """Start with no calls."""
        self.inputs: list[Any] = []

    def transcribe(self, source: Any, **kwargs: Any) -> tuple[Any, Any]:
        """Record the input and return no segments.

        Args:
            source (Any): What the engine was handed.
            **kwargs (Any): Ignored.

        Returns:
            tuple[Any, Any]: An empty segment iterator and an info object.
        """
        self.inputs.append(source)

        class _Info:
            language = "pt"
            language_probability = 1.0
            duration = 0.0

        return iter([]), _Info()


class _RecordingEngine:
    """Stands in for the sherpa diarization engine."""

    def __init__(self) -> None:
        """Start with no calls."""
        self.sizes: list[int] = []

    def set_config(self, config: Any) -> None:
        """Accept a config.

        Args:
            config (Any): Ignored.
        """

    def process(self, samples: Any) -> Any:
        """Record how many samples arrived.

        Args:
            samples (Any): The decoded audio.

        Returns:
            Any: An empty, sortable result.
        """
        self.sizes.append(len(samples))

        class _Result(list[Any]):
            def sort_by_start_time(self) -> list[Any]:
                return []

        return _Result()


def _stt() -> tuple[SpeechToText, _RecordingWhisper]:
    """Build a ``SpeechToText`` whose model is already a recorder.

    Returns:
        tuple[SpeechToText, _RecordingWhisper]: The engine and its model.
    """
    stt = SpeechToText(device="cpu")
    model = _RecordingWhisper()
    stt._model = model
    return stt, model


class TestRouters:
    def test_genai_transcribe_refuses_forged_rate_with_422(self) -> None:
        stt, model = _stt()
        app = FastAPI()
        app.include_router(make_genai_router(speech_to_text=stt))
        register_exception_handlers(app)
        client = TestClient(app)

        refused = client.post(
            "/api/genai/transcribe",
            files={"file": ("a.wav", ONE_HZ_WAV, "audio/wav")},
        )
        accepted = client.post(
            "/api/genai/transcribe",
            files={"file": ("a.wav", _tone_wav(RATE, 0.25), "audio/wav")},
        )

        assert refused.status_code == 422
        assert refused.json()["details"]["min_rate"] == MIN_SOURCE_RATE
        assert accepted.status_code == 200
        assert len(model.inputs) == 1

    async def test_voice_transcribe_refuses_forged_rate_with_422(self) -> None:
        stt, model = _stt()
        diarizer = SpeakerDiarizer(num_speakers=2)
        engine = _RecordingEngine()
        diarizer._engine = engine
        transcriber = ConversationTranscriber(stt=stt, diarizer=diarizer)

        async def _session() -> AsyncIterator[Any]:
            yield None

        app = FastAPI()
        app.include_router(
            make_voice_router(session_factory=_session, transcriber=transcriber),
        )
        register_exception_handlers(app)
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                "/voice/transcribe",
                files={"audio": ("a.wav", ONE_HZ_WAV, "audio/wav")},
            )

        assert response.status_code == 422
        assert engine.sizes == []
        assert model.inputs == []

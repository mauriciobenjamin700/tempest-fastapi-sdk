"""Tests for local sound-effect and music generation.

``diffusers`` is never loaded: a fake pipeline is injected over
:func:`tempest_fastapi_sdk.genai.audio_generation._require_diffusers`. The
three refusals are reproduced in the shape measured on 2026-10-31: the
``StableAudioPipeline`` keyword, the AudioLDM2 ``GPT2Model`` without
``_update_model_kwargs_for_generation``, and MusicLDM's
``get_text_features`` returning an output object under transformers 5.22.1.
"""

from __future__ import annotations

import contextlib
import io
import wave
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tempest_agents.genai import audio_generation as audio_module

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.genai import (
    AudioGenerator,
    GenAIRequestLimits,
    make_genai_router,
)


class FakeTensor:
    """Stands in for ``torch.Tensor`` in the text-feature probe."""


class FakeGenerator:
    def __init__(self, device: str) -> None:
        self.device = device
        self.seed: int | None = None

    def manual_seed(self, seed: int) -> FakeGenerator:
        self.seed = seed
        return self


class FakeTorch:
    float32 = "float32"
    float16 = "float16"
    bfloat16 = "bfloat16"
    Tensor = FakeTensor

    @staticmethod
    def Generator(device: str) -> FakeGenerator:  # noqa: N802
        return FakeGenerator(device)

    @staticmethod
    @contextlib.contextmanager
    def no_grad() -> Iterator[None]:
        yield


class FakePipeline:
    """An AudioLDM-shaped pipeline: its call takes ``audio_length_in_s``."""

    def __init__(self, sample_rate: int = 16000) -> None:
        self.vocoder = SimpleNamespace(
            config=SimpleNamespace(sampling_rate=sample_rate)
        )
        self.calls: list[dict[str, Any]] = []
        self.moved_to: str | None = None

    def to(self, device: str) -> FakePipeline:
        self.moved_to = device
        return self

    def __call__(
        self,
        prompt: str,
        audio_length_in_s: float | None = None,
        num_inference_steps: int = 10,
        num_waveforms_per_prompt: int = 1,
        **kwargs: Any,
    ) -> Any:
        self.calls.append(
            {
                "prompt": prompt,
                "audio_length_in_s": audio_length_in_s,
                "num_inference_steps": num_inference_steps,
                "num_waveforms_per_prompt": num_waveforms_per_prompt,
                **kwargs,
            },
        )
        frames = int((audio_length_in_s or 1.0) * 16000)
        audios = [
            np.full(frames, 0.25 * (index + 1), dtype=np.float32)
            for index in range(num_waveforms_per_prompt)
        ]
        return SimpleNamespace(audios=audios)


class FakeDiffusionPipeline:
    def __init__(self, pipeline: Any) -> None:
        self._pipeline = pipeline
        self.load_kwargs: dict[str, Any] = {}

    def from_pretrained(self, model_id: str, **kwargs: Any) -> Any:
        self.load_kwargs = {"model_id": model_id, **kwargs}
        return self._pipeline


def _install(monkeypatch: pytest.MonkeyPatch, pipeline: Any = None) -> Any:
    """Inject a fake torch + diffusers pair into the module."""
    pipeline = pipeline if pipeline is not None else FakePipeline()
    diffusers = SimpleNamespace(DiffusionPipeline=FakeDiffusionPipeline(pipeline))
    monkeypatch.setattr(
        audio_module, "_require_diffusers", lambda: (FakeTorch(), diffusers)
    )
    return diffusers


def _read(data: bytes) -> tuple[int, int, int, int]:
    """Read a WAV the way a consumer would.

    Args:
        data (bytes): The WAV bytes.

    Returns:
        tuple[int, int, int, int]: Frames, rate, channels and sample width.
    """
    with wave.open(io.BytesIO(data)) as reader:
        return (
            reader.getnframes(),
            reader.getframerate(),
            reader.getnchannels(),
            reader.getsampwidth(),
        )


class TestRouter:
    def _client(self, monkeypatch: pytest.MonkeyPatch) -> TestClient:
        _install(monkeypatch)
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(
            make_genai_router(audio_generator=AudioGenerator("m", device="cpu")),
        )
        return TestClient(app)

    def test_returns_one_wav_with_the_seed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        response = self._client(monkeypatch).post(
            "/api/genai/audio",
            json={"prompt": "rain", "config": {"seconds": 1.0, "seed": 42}},
        )
        assert response.status_code == 200
        assert response.headers["content-type"] == "audio/wav"
        assert response.headers["x-audio-seed"] == "42"
        assert _read(response.content)[0] == 16000

    @pytest.mark.parametrize(
        ("config", "field"),
        [
            ({"seconds": 30.5}, "seconds"),
            ({"steps": 201}, "steps"),
            ({"num_waveforms": 2}, "num_waveforms"),
        ],
    )
    def test_limits_answer_422(
        self,
        monkeypatch: pytest.MonkeyPatch,
        config: dict[str, Any],
        field: str,
    ) -> None:
        response = self._client(monkeypatch).post(
            "/api/genai/audio",
            json={"prompt": "rain", "config": config},
        )
        assert response.status_code == 422
        assert response.json()["details"]["field"] == field

    def test_seconds_at_the_limit_pass(self, monkeypatch: pytest.MonkeyPatch) -> None:
        response = self._client(monkeypatch).post(
            "/api/genai/audio",
            json={"prompt": "rain", "config": {"seconds": 30.0}},
        )
        assert response.status_code == 200

    @pytest.mark.parametrize(
        ("body", "field"),
        [
            ({"prompt": "x" * 4001}, "prompt"),
            (
                {"prompt": "rain", "config": {"negative_prompt": "x" * 4001}},
                "negative_prompt",
            ),
        ],
    )
    def test_prompt_limits_answer_422(
        self,
        monkeypatch: pytest.MonkeyPatch,
        body: dict[str, Any],
        field: str,
    ) -> None:
        _install(monkeypatch)
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(
            make_genai_router(
                audio_generator=AudioGenerator("m", device="cpu"),
                limits=GenAIRequestLimits(max_prompt_chars=4000),
            ),
        )
        response = TestClient(app).post("/api/genai/audio", json=body)
        assert response.status_code == 422
        assert response.json()["details"]["field"] == field

    def test_raised_limits_reach_the_route(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install(monkeypatch)
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(
            make_genai_router(
                audio_generator=AudioGenerator("m", device="cpu"),
                limits=GenAIRequestLimits(max_audio_seconds=60.0, max_audio_steps=500),
            ),
        )
        response = TestClient(app).post(
            "/api/genai/audio",
            json={"prompt": "rain", "config": {"seconds": 45.0, "steps": 400}},
        )
        assert response.status_code == 200

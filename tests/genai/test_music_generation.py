"""Tests for local MusicGen generation.

``transformers`` is never loaded: a fake processor and model are injected
over :func:`tempest_fastapi_sdk.genai.music_generation._require_transformers`.
The decoder window (2048 positions, 50 frames per second) and the
``(n - 3) * 640`` samples per ``n`` tokens are the values measured on
``facebook/musicgen-small`` on 2026-10-31.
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
from tempest_agents.genai import music_generation as music_module

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.genai import (
    MusicGenerator,
    make_genai_router,
)

FRAME_RATE: int = 50
MAX_POSITIONS: int = 2048


class FakeArray:
    """Stands in for the tensor ``generate`` returns."""

    def __init__(self, array: np.ndarray) -> None:
        self.array = array

    def float(self) -> FakeArray:
        return self

    def cpu(self) -> FakeArray:
        return self

    def numpy(self) -> np.ndarray:
        return self.array


class FakeFeatures:
    """Records the dtype the features were cast to."""

    def __init__(self) -> None:
        self.dtype: str = "float32"

    def to(self, dtype: str) -> FakeFeatures:
        self.dtype = dtype
        return self


class FakeInputs(dict[str, Any]):
    def to(self, device: str) -> FakeInputs:
        return self


class FakeProcessor:
    def __init__(self) -> None:
        self.texts: list[str] = []

    def __call__(
        self,
        text: list[str],
        padding: bool,
        return_tensors: str,
        audio: list[Any] | None = None,
        sampling_rate: int | None = None,
    ) -> FakeInputs:
        self.texts = text
        self.audio = audio
        self.sampling_rate = sampling_rate
        inputs = FakeInputs(input_ids=len(text))
        if audio is not None:
            inputs["input_features"] = FakeFeatures()
        return inputs


class FakeModel:
    def __init__(self, channels: int = 1) -> None:
        self.channels = channels
        self.calls: list[dict[str, Any]] = []
        self.config = SimpleNamespace(
            audio_encoder=SimpleNamespace(sampling_rate=32000, frame_rate=FRAME_RATE),
            decoder=SimpleNamespace(max_position_embeddings=MAX_POSITIONS),
        )

    dtype: str = "bfloat16"

    def to(self, device: str) -> FakeModel:
        return self

    def generate(self, **kwargs: Any) -> FakeArray:
        self.calls.append(kwargs)
        tokens = kwargs.get("max_new_tokens", 1500)
        samples = (tokens - 3) * 640
        batch = kwargs["input_ids"]
        array = np.stack(
            [
                np.full((self.channels, samples), 0.1 * (i + 1), dtype=np.float32)
                for i in range(batch)
            ],
        )
        return FakeArray(array)


class FakeTorch:
    float32 = "float32"
    float16 = "float16"
    bfloat16 = "bfloat16"

    def __init__(self) -> None:
        self.seeds: list[int] = []

    def manual_seed(self, seed: int) -> None:
        self.seeds.append(seed)

    @staticmethod
    @contextlib.contextmanager
    def no_grad() -> Iterator[None]:
        yield


def _install(
    monkeypatch: pytest.MonkeyPatch,
    channels: int = 1,
    model_type: str = "musicgen",
) -> SimpleNamespace:
    """Inject fake torch + transformers into the module."""
    model = FakeModel(channels)
    processor = FakeProcessor()
    torch = FakeTorch()
    loaded: list[str] = []

    def _load(kind: str) -> Any:
        def _from_pretrained(*args: Any, **kwargs: Any) -> FakeModel:
            loaded.append(kind)
            return model

        return SimpleNamespace(from_pretrained=_from_pretrained)

    transformers = SimpleNamespace(
        AutoConfig=SimpleNamespace(
            from_pretrained=lambda *a, **k: SimpleNamespace(model_type=model_type)
        ),
        AutoProcessor=SimpleNamespace(from_pretrained=lambda *a, **k: processor),
        MusicgenForConditionalGeneration=_load("musicgen"),
        MusicgenMelodyForConditionalGeneration=_load("musicgen_melody"),
    )
    monkeypatch.setattr(
        music_module, "_require_transformers", lambda: (torch, transformers)
    )
    return SimpleNamespace(model=model, processor=processor, torch=torch, loaded=loaded)


def _channels_and_frames(data: bytes) -> tuple[int, int]:
    """Read a WAV's channel and frame count.

    Args:
        data (bytes): The WAV bytes.

    Returns:
        tuple[int, int]: Channels and frames.
    """
    with wave.open(io.BytesIO(data)) as reader:
        return reader.getnchannels(), reader.getnframes()


class TestRouter:
    def _client(self, monkeypatch: pytest.MonkeyPatch) -> TestClient:
        _install(monkeypatch)
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(
            make_genai_router(audio_generator=MusicGenerator("m", device="cpu"))
        )
        return TestClient(app)

    def test_returns_one_wav(self, monkeypatch: pytest.MonkeyPatch) -> None:
        response = self._client(monkeypatch).post(
            "/api/genai/audio",
            json={"prompt": "lofi", "config": {"seconds": 4.0, "seed": 7}},
        )
        assert response.status_code == 200
        assert response.headers["x-audio-seed"] == "7"
        assert _channels_and_frames(response.content) == (1, 126080)

    def test_steps_answer_422(self, monkeypatch: pytest.MonkeyPatch) -> None:
        response = self._client(monkeypatch).post(
            "/api/genai/audio",
            json={"prompt": "lofi", "config": {"steps": 5}},
        )
        assert response.status_code == 422
        assert response.json()["details"] == {"field": "steps"}

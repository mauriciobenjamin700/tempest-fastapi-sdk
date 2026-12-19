"""Tests for Bark text-to-speech.

``transformers`` is never loaded: a fake processor and model are injected
over :func:`tempest_fastapi_sdk.genai.audio.bark._require_transformers`. The
per-call ceiling the splitter works around (13.95 s; 180 Portuguese
characters fit, 240 were cut) was measured on ``suno/bark-small`` on
2026-10-31.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tempest_agents.genai.audio import bark as bark_module

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.genai import make_genai_router
from tempest_fastapi_sdk.genai.audio import (
    BarkSpeech,
)

SAMPLE_RATE: int = 24000
PRESETS: dict[str, Any] = {
    "repo_or_path": "suno/bark-small",
    "v2/pt_speaker_0": {},
    "v2/pt_speaker_1": {},
    "v2/en_speaker_6": {},
}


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


class FakeInputs(dict[str, Any]):
    def to(self, device: str) -> FakeInputs:
        return self


class FakeProcessor:
    """Records each piece and the preset it was spoken with."""

    def __init__(self) -> None:
        self.speaker_embeddings = PRESETS
        self.calls: list[tuple[str, str | None]] = []

    def __call__(self, text: str, voice_preset: str | None = None) -> FakeInputs:
        self.calls.append((text, voice_preset))
        return FakeInputs(text=text)


class FakeModel:
    """Speaks 0.1 s of audio per character, like a very fast reader."""

    def __init__(self) -> None:
        self.generation_config = SimpleNamespace(sample_rate=SAMPLE_RATE)

    def to(self, device: str) -> FakeModel:
        return self

    def generate(self, **kwargs: Any) -> FakeArray:
        samples = int(len(kwargs["text"]) * 0.1 * SAMPLE_RATE)
        return FakeArray(np.full((1, samples), 0.2, dtype=np.float32))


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


def _install(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Inject fake torch + transformers into the module."""
    model = FakeModel()
    processor = FakeProcessor()
    torch = FakeTorch()
    transformers = SimpleNamespace(
        AutoProcessor=SimpleNamespace(from_pretrained=lambda *a, **k: processor),
        BarkModel=SimpleNamespace(from_pretrained=lambda *a, **k: model),
    )
    monkeypatch.setattr(
        bark_module, "_require_transformers", lambda: (torch, transformers)
    )
    return SimpleNamespace(model=model, processor=processor, torch=torch)


class TestRouter:
    def _client(self, monkeypatch: pytest.MonkeyPatch) -> TestClient:
        _install(monkeypatch)
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(make_genai_router(text_to_speech=BarkSpeech(device="cpu")))
        return TestClient(app)

    def test_tts_with_language(self, monkeypatch: pytest.MonkeyPatch) -> None:
        response = self._client(monkeypatch).post(
            "/api/genai/tts",
            json={"text": "Bom dia.", "language": "pt-BR"},
        )
        assert response.status_code == 200
        assert response.headers["content-type"] == "audio/wav"

    def test_unknown_speaker_is_a_422(self, monkeypatch: pytest.MonkeyPatch) -> None:
        response = self._client(monkeypatch).post(
            "/api/genai/tts",
            json={"text": "oi", "speaker": "nope"},
        )
        assert response.status_code == 422
        assert response.json()["details"] == {"field": "speaker"}

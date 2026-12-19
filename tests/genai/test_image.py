"""Tests for local image generation.

``diffusers`` is never imported: a fake pipeline is injected over
:func:`tempest_fastapi_sdk.genai.image._require_diffusers`, so the suite
exercises the config mapping, the seed contract, the encoding and the
router without a GPU or a multi-gigabyte download.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from tempest_agents.genai import image as image_module

from tempest_fastapi_sdk.genai import (
    ImageGenerator,
    make_genai_router,
)


class FakePillowImage:
    def __init__(self, width: int = 64, height: int = 48) -> None:
        self.width = width
        self.height = height

    def save(self, buffer: Any, format: str) -> None:
        Image.new("RGB", (self.width, self.height), (10, 20, 30)).save(
            buffer,
            format=format,
        )


class FakeResult:
    def __init__(self, images: list[FakePillowImage]) -> None:
        self.images = images


class FakePipeline:
    def __init__(self, name: str = "text2img", n_images: int = 1) -> None:
        self.name = name
        self.n_images = n_images
        self.calls: list[dict[str, Any]] = []
        self.moved_to: str | None = None

    def to(self, device: str) -> FakePipeline:
        self.moved_to = device
        return self

    def __call__(self, **kwargs: Any) -> FakeResult:
        self.calls.append(kwargs)
        count = kwargs.get("num_images_per_prompt", self.n_images)
        return FakeResult([FakePillowImage() for _ in range(count)])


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

    @staticmethod
    def Generator(device: str) -> FakeGenerator:  # noqa: N802
        return FakeGenerator(device)


class FakeAutoText2Image:
    def __init__(self, pipeline: FakePipeline) -> None:
        self._pipeline = pipeline
        self.load_kwargs: dict[str, Any] = {}

    def from_pretrained(self, model_id: str, **kwargs: Any) -> FakePipeline:
        self.load_kwargs = {"model_id": model_id, **kwargs}
        return self._pipeline


class FakeAutoImage2Image:
    def __init__(self, pipeline: FakePipeline) -> None:
        self._pipeline = pipeline
        self.from_pipe_calls: list[Any] = []

    def from_pipe(self, source: Any) -> FakePipeline:
        self.from_pipe_calls.append(source)
        return self._pipeline


class FakeDiffusers:
    def __init__(self) -> None:
        self.text2img = FakePipeline("text2img")
        self.img2img = FakePipeline("img2img")
        self.AutoPipelineForText2Image = FakeAutoText2Image(self.text2img)
        self.AutoPipelineForImage2Image = FakeAutoImage2Image(self.img2img)


def _install(monkeypatch: pytest.MonkeyPatch) -> FakeDiffusers:
    """Inject the fake torch + diffusers pair into the image module."""
    fake = FakeDiffusers()
    monkeypatch.setattr(
        image_module,
        "_require_diffusers",
        lambda: (FakeTorch(), fake),
    )
    return fake


class TestRouter:
    def _client(self, monkeypatch: pytest.MonkeyPatch) -> TestClient:
        _install(monkeypatch)
        generator = ImageGenerator("org/diffusion", device="cpu")
        app = FastAPI()
        app.include_router(make_genai_router(image_generator=generator))
        return TestClient(app)

    def test_returns_the_image_bytes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = self._client(monkeypatch)
        response = client.post("/api/genai/image", json={"prompt": "a cat"})
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"
        assert response.content.startswith(b"\x89PNG")

    def test_reports_the_seed_in_a_header(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = self._client(monkeypatch)
        response = client.post(
            "/api/genai/image",
            json={"prompt": "a cat", "config": {"seed": 123}},
        )
        assert response.headers["x-image-seed"] == "123"

    def test_router_without_any_object_refuses(self) -> None:
        with pytest.raises(ValueError, match="at least one GenAI object"):
            make_genai_router()

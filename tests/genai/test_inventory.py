"""Tests for the runtime model inventory.

No model is ever loaded: the inventory reads attributes only, which is the
property that makes it safe to call on a live service.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.genai import (
    ModelRegistry,
    make_genai_router,
)


class FakeHandle:
    """A loader-shaped object with a configurable surface."""

    def __init__(
        self,
        model_id: str = "org/model",
        *,
        loaded: bool = True,
        device: str = "cuda",
        dtype: str | None = "bfloat16",
        seconds_idle: float | None = 10.0,
        idle_unload_seconds: float | None = 300.0,
    ) -> None:
        self.model_id = model_id
        self.device = device
        if dtype is not None:
            self.dtype = dtype
        self._loaded = loaded
        self._seconds_idle = seconds_idle
        if idle_unload_seconds is not None:
            self.idle_unload_seconds = idle_unload_seconds
        self.unload_calls = 0

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    @property
    def seconds_idle(self) -> float:
        if self._seconds_idle is None:
            raise RuntimeError("this handle has no idle clock")
        return self._seconds_idle

    def unload(self) -> None:
        self.unload_calls += 1
        self._loaded = False

    def unload_if_idle(self) -> bool:
        threshold = getattr(self, "idle_unload_seconds", None)
        if threshold is None or not self._loaded:
            return False
        if self._seconds_idle is None or self._seconds_idle < threshold:
            return False
        self.unload()
        return True


class TestModelsRoute:
    def _client(self, models: Any) -> TestClient:
        app = FastAPI()
        app.include_router(make_genai_router(models=models))
        return TestClient(app)

    def test_serves_a_registry(self) -> None:
        registry = ModelRegistry(max_models=2)
        registry.get("chat", lambda: FakeHandle("org/lm"))
        response = self._client(registry).get("/api/genai/models?probe=false")
        assert response.status_code == 200
        body = response.json()
        assert body["loaded_count"] == 1
        assert body["models"][0]["key"] == "chat"
        assert body["models"][0]["model_id"] == "org/lm"

    def test_serves_a_plain_dict(self) -> None:
        response = self._client({"chat": FakeHandle("org/lm")}).get(
            "/api/genai/models?probe=false",
        )
        assert response.json()["models"][0]["key"] == "chat"

    def test_probe_false_omits_the_hardware(self) -> None:
        response = self._client([FakeHandle()]).get("/api/genai/models?probe=false")
        assert response.json()["hardware"] is None

    def test_models_alone_is_enough_to_build_the_router(self) -> None:
        router = make_genai_router(models=ModelRegistry())
        paths = {route.path for route in router.routes}  # type: ignore[attr-defined]
        assert "/api/genai/models" in paths
        assert "/api/genai/generate" not in paths

    def test_an_empty_collection_still_mounts(self) -> None:
        response = self._client([]).get("/api/genai/models?probe=false")
        assert response.status_code == 200
        assert response.json()["total_count"] == 0

    def test_no_object_at_all_still_refuses(self) -> None:
        with pytest.raises(ValueError, match="at least one GenAI object"):
            make_genai_router()

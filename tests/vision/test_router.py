"""Tests for make_vision_router (fake task objects, no ort-vision-sdk)."""

from __future__ import annotations

import asyncio
import io
from typing import ClassVar

import httpx
import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from ort_vision_sdk.core.exceptions import ImageLoadError
from PIL import Image

from tempest_fastapi_sdk.vision import (
    DEFAULT_MAX_CONCURRENT_IMAGE_DECODES,
    make_vision_router,
)


class _Box:
    def as_xyxy(self) -> tuple[float, float, float, float]:
        return (1.0, 2.0, 3.0, 4.0)


class _Detection:
    class_id = 1
    class_name = "cat"
    confidence = 0.9
    bbox = _Box()


class _DetectionResults:
    detections: ClassVar = [_Detection()]


class _Prob:
    class_id = 1
    class_name = "cat"
    probability = 0.9


class _ClassificationResults:
    cls = 1
    name = "cat"
    conf = 0.9
    probabilities: ClassVar = [_Prob()]


class _FakeDetector:
    async def async_predict(self, data: bytes) -> list[_DetectionResults]:
        return [_DetectionResults()]


class _FakeClassifier:
    async def async_predict(self, data: bytes) -> list[_ClassificationResults]:
        return [_ClassificationResults()]


class _FakeSegmenter:
    async def async_predict(self, data: bytes) -> list[_DetectionResults]:
        return [_DetectionResults()]


def _png(width: int = 4, height: int = 4) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height)).save(buffer, format="PNG")
    return buffer.getvalue()


def _flat_png(width: int, height: int) -> bytes:
    """Encode a blank 1-bit PNG: tiny on disk, a full canvas once decoded."""
    buffer = io.BytesIO()
    Image.new("1", (width, height)).save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _upload(data: bytes | None = None) -> dict[str, tuple[str, bytes, str]]:
    return {"file": ("x.png", data if data is not None else _png(), "image/png")}


class _RecordingDetector:
    def __init__(self) -> None:
        self.calls: int = 0

    async def async_predict(self, data: bytes) -> list[_DetectionResults]:
        self.calls += 1
        return [_DetectionResults()]


class _BrokenDecoder:
    async def async_predict(self, data: bytes) -> list[_DetectionResults]:
        raise ImageLoadError("Failed to decode image bytes")


def _client(**options: object) -> TestClient:
    app = FastAPI()
    app.include_router(make_vision_router(**options))  # type: ignore[arg-type]
    return TestClient(app)


class TestVisionLimits:
    def test_oversized_upload_is_refused_before_inference(self) -> None:
        detector = _RecordingDetector()
        client = _client(detector=detector, max_upload_bytes=64)
        response = client.post("/api/vision/detect", files=_upload(b"x" * 65))
        assert response.status_code == 413
        assert "larger than" in response.json()["detail"]
        assert detector.calls == 0

    def test_decompression_bomb_is_refused_before_decode(self) -> None:
        bomb = _flat_png(9400, 9400)
        assert len(bomb) < 20_000
        detector = _RecordingDetector()
        client = _client(detector=detector)
        response = client.post("/api/vision/detect", files=_upload(bomb))
        assert response.status_code == 422
        assert "pixels" in response.json()["detail"]
        assert detector.calls == 0

    def test_pixel_cap_is_configurable(self) -> None:
        detector = _RecordingDetector()
        client = _client(detector=detector, max_image_pixels=100)
        response = client.post("/api/vision/detect", files=_upload(_png(20, 20)))
        assert response.status_code == 422
        assert detector.calls == 0

    def test_non_image_is_refused_with_422(self) -> None:
        detector = _RecordingDetector()
        client = _client(detector=detector)
        response = client.post("/api/vision/detect", files=_upload(b"fakebytes"))
        assert response.status_code == 422
        assert detector.calls == 0

    def test_image_load_error_maps_to_422_not_500(self) -> None:
        client = _client(detector=_BrokenDecoder(), max_image_pixels=None)
        response = client.post("/api/vision/detect", files=_upload(b"fakebytes"))
        assert response.status_code == 422

    def test_a_real_image_within_limits_passes(self) -> None:
        detector = _RecordingDetector()
        client = _client(detector=detector)
        response = client.post("/api/vision/detect", files=_upload())
        assert response.status_code == 200
        assert detector.calls == 1


class TestMakeVisionRouter:
    def test_requires_a_task(self) -> None:
        with pytest.raises(ValueError, match="at least one"):
            make_vision_router()

    def test_detect_endpoint(self) -> None:
        app = FastAPI()
        app.include_router(make_vision_router(detector=_FakeDetector()))
        client = TestClient(app)
        resp = client.post("/api/vision/detect", files=_upload())
        assert resp.status_code == 200
        body = resp.json()
        assert body[0]["class_name"] == "cat"
        assert body[0]["box"]["x2"] == 3.0

    def test_classify_endpoint(self) -> None:
        app = FastAPI()
        app.include_router(make_vision_router(classifier=_FakeClassifier()))
        client = TestClient(app)
        resp = client.post("/api/vision/classify", files=_upload())
        assert resp.status_code == 200
        assert resp.json()["class_name"] == "cat"

    def test_segment_endpoint(self) -> None:
        app = FastAPI()
        app.include_router(make_vision_router(segmenter=_FakeSegmenter()))
        client = TestClient(app)
        resp = client.post("/api/vision/segment", files=_upload())
        assert resp.status_code == 200
        assert resp.json()[0]["class_name"] == "cat"

    def test_only_injected_endpoints_mounted(self) -> None:
        app = FastAPI()
        app.include_router(make_vision_router(detector=_FakeDetector()))
        client = TestClient(app)
        assert client.post("/api/vision/classify", files=_upload()).status_code == 404
        assert client.post("/api/vision/segment", files=_upload()).status_code == 404


class _GatedDetector:
    """Counts how many predictions run at once."""

    def __init__(self) -> None:
        """Start with nothing in flight."""
        self.in_flight: int = 0
        self.peak: int = 0

    async def async_predict(self, data: bytes) -> list[_DetectionResults]:
        """Hold the slot long enough for the others to pile up.

        Args:
            data (bytes): Ignored.

        Returns:
            list[_DetectionResults]: One canned result.
        """
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        await asyncio.sleep(0.05)
        self.in_flight -= 1
        return [_DetectionResults()]


async def _burst(detector: _GatedDetector, **options: object) -> list[int]:
    """Send eight uploads at once through the router.

    Args:
        detector (_GatedDetector): The task behind ``/detect``.
        **options (object): Passthrough to :func:`make_vision_router`.

    Returns:
        list[int]: Status codes.
    """
    app = FastAPI()
    app.include_router(make_vision_router(detector=detector, **options))  # type: ignore[arg-type]
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        responses = await asyncio.gather(
            *(client.post("/api/vision/detect", files=_upload()) for _ in range(8))
        )
    return [response.status_code for response in responses]


class TestVisionConcurrency:
    async def test_default_bound_caps_decodes_in_flight(self) -> None:
        """Eight concurrent uploads never run more than the default at once."""
        detector = _GatedDetector()
        assert await _burst(detector) == [200] * 8
        assert detector.peak == DEFAULT_MAX_CONCURRENT_IMAGE_DECODES

    async def test_bound_is_configurable(self) -> None:
        """``max_concurrent=1`` serializes the predictions."""
        detector = _GatedDetector()
        assert await _burst(detector, max_concurrent=1) == [200] * 8
        assert detector.peak == 1

    async def test_none_removes_the_bound(self) -> None:
        """``None`` keeps the unbounded behavior reachable."""
        detector = _GatedDetector()
        assert await _burst(detector, max_concurrent=None) == [200] * 8
        assert detector.peak == 8

    def test_zero_is_refused(self) -> None:
        with pytest.raises(ValueError, match="max_concurrent"):
            make_vision_router(detector=_FakeDetector(), max_concurrent=0)  # type: ignore[arg-type]


class TestVisionDependencies:
    def test_router_dependencies_guard_every_route(self) -> None:
        """A dependency passed to the factory runs before the upload is read."""

        def deny() -> None:
            """Refuse every request.

            Raises:
                HTTPException: Always, with ``401``.
            """
            raise HTTPException(status_code=401)

        detector = _RecordingDetector()
        client = _client(detector=detector, dependencies=[Depends(deny)])
        assert client.post("/api/vision/detect", files=_upload()).status_code == 401
        assert detector.calls == 0

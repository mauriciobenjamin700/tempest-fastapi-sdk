"""Tests for :mod:`tempest_fastapi_sdk.api.middlewares.edge_queue` (#1156)."""

from __future__ import annotations

import logging
from collections.abc import Mapping

import httpx
import pytest
from fastapi import FastAPI
from pydantic import JsonValue

from tempest_fastapi_sdk.api import (
    DEFAULT_EDGE_QUEUE_KEY,
    EdgeQueueMiddleware,
    edge_queue_ms,
)
from tempest_fastapi_sdk.metrics import SINK_LOGGER_NAME, RecordingSink

NOW: float = 1_735_000_000.5


class TestParser:
    """``edge_queue_ms`` keeps only real measurements."""

    @pytest.mark.parametrize(
        ("header", "expected"),
        [
            ("t=1735000000.250", 250.0),
            ("1735000000.250", 250.0),
            ("  t=1735000000.5 ", 0.0),
        ],
    )
    def test_accepts_with_and_without_prefix(
        self, header: str, expected: float
    ) -> None:
        assert edge_queue_ms(header, NOW) == pytest.approx(expected, abs=0.01)

    @pytest.mark.parametrize(
        "header",
        [None, "", "t=", "soon", "t=abc", "nan", "inf", "t=1735000001.0"],
    )
    def test_rejects_what_is_not_a_measurement(self, header: str | None) -> None:
        assert edge_queue_ms(header, NOW) is None

    def test_rejects_above_the_ceiling(self) -> None:
        assert edge_queue_ms("t=1735000000.0", NOW, max_ms=499.0) is None
        assert edge_queue_ms("t=1735000000.0", NOW, max_ms=500.0) == 500.0


class _BrokenSink:
    """A sink whose ``record`` always raises."""

    def record(
        self,
        key: str,
        duration_ms: float,
        /,
        *,
        outcome: str = "ok",
        labels: Mapping[str, str] | None = None,
        exemplar: Mapping[str, JsonValue] | None = None,
    ) -> None:
        """Raise.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("sink down")

    def set_gauge(
        self, key: str, value: float, /, *, labels: Mapping[str, str] | None = None
    ) -> None:
        """Do nothing."""


def _app(sink: object, **options: object) -> FastAPI:
    """Build an app with one route behind the middleware.

    Args:
        sink (object): The sink.
        **options (object): Forwarded to the middleware.

    Returns:
        FastAPI: The app.
    """
    app = FastAPI()

    @app.get("/ping")
    async def ping() -> dict[str, str]:
        return {"ok": "yes"}

    app.add_middleware(
        EdgeQueueMiddleware,
        sink=sink,  # type: ignore[arg-type]
        clock=lambda: NOW,
        **options,  # type: ignore[arg-type]
    )
    return app


async def _get(app: FastAPI, headers: dict[str, str]) -> int:
    """Issue ``GET /ping``.

    Args:
        app (FastAPI): The app.
        headers (dict[str, str]): Request headers.

    Returns:
        int: The status.
    """
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        return (await client.get("/ping", headers=headers)).status_code


class TestMiddleware:
    """The middleware records the wait and never fails the request."""

    async def test_records_the_wait(self) -> None:
        sink = RecordingSink()
        status = await _get(_app(sink), {"X-Request-Start": "t=1735000000.300"})
        assert status == 200
        assert [record.key for record in sink.records] == [DEFAULT_EDGE_QUEUE_KEY]
        assert sink.records[0].duration_ms == pytest.approx(200.0, abs=0.01)

    async def test_no_header_records_nothing(self) -> None:
        sink = RecordingSink()
        assert await _get(_app(sink), {}) == 200
        assert sink.records == []

    async def test_custom_header_and_key(self) -> None:
        sink = RecordingSink()
        app = _app(sink, header="X-Queue-Start", key="edge.wait")
        await _get(app, {"X-Queue-Start": "1735000000.4"})
        assert [record.key for record in sink.records] == ["edge.wait"]

    async def test_broken_sink_is_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger=SINK_LOGGER_NAME):
            status = await _get(
                _app(_BrokenSink()), {"X-Request-Start": "t=1735000000.3"}
            )
        assert status == 200
        assert any(record.name == SINK_LOGGER_NAME for record in caplog.records)

    @pytest.mark.parametrize("options", [{"header": ""}, {"key": ""}, {"max_ms": 0.0}])
    def test_rejects_bad_configuration(self, options: dict[str, object]) -> None:
        with pytest.raises(ValueError):
            EdgeQueueMiddleware(FastAPI(), sink=RecordingSink(), **options)  # type: ignore[arg-type]

"""The SDK's 500 keeps the ``exception`` event on the OTel span (#994).

``ErrorEnvelopeMiddleware`` answers an unhandled exception before it reaches
the ``FastAPIInstrumentor`` middleware, so the request span used to end
``ERROR`` with no ``exception`` event — no type, message or stacktrace.
"""

import logging
import sys
from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import StatusCode

from tempest_fastapi_sdk import register_exception_handlers


@pytest.fixture(autouse=True)
def _quiet_handlers() -> Iterator[None]:
    """Keep the handler's 500 traceback out of the test output.

    Yields:
        None: While the test runs.
    """
    logging.disable(logging.CRITICAL)
    yield
    logging.disable(logging.NOTSET)


def _app(mode: str) -> FastAPI:
    """Build an app with a failing route, wired as ``mode`` says.

    Args:
        mode (str): ``"bare"`` (no SDK handlers), ``"handlers"`` or
            ``"reraise"`` (handlers with ``reraise_server_exceptions``).

    Returns:
        FastAPI: The app, not yet instrumented.
    """
    app = FastAPI()
    if mode == "handlers":
        register_exception_handlers(app)
    elif mode == "reraise":
        register_exception_handlers(app, reraise_server_exceptions=True)

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("kaboom")

    @app.get("/stream")
    def stream() -> StreamingResponse:
        async def chunks() -> AsyncIterator[bytes]:
            yield b"a"
            raise RuntimeError("mid-stream")

        return StreamingResponse(chunks())

    return app


def _root_span(app: FastAPI, path: str) -> ReadableSpan:
    """Instrument ``app``, request ``path`` and return the request span.

    Args:
        app (FastAPI): The app.
        path (str): The route to call.

    Returns:
        ReadableSpan: The server span of that request.
    """
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)
    try:
        TestClient(app, raise_server_exceptions=False).get(path)
    finally:
        FastAPIInstrumentor.uninstrument_app(app)
    return next(span for span in exporter.get_finished_spans() if span.parent is None)


def _exception_events(span: ReadableSpan) -> list[tuple[object, object]]:
    """List the ``exception`` events of ``span`` as ``(type, message)``.

    Args:
        span (ReadableSpan): The span.

    Returns:
        list[tuple[object, object]]: One pair per ``exception`` event.
    """
    return [
        (
            (event.attributes or {}).get("exception.type"),
            (event.attributes or {}).get("exception.message"),
        )
        for event in span.events
        if event.name == "exception"
    ]


class TestUnhandledExceptionEvent:
    """One ``exception`` event per 500, with or without the SDK handlers."""

    @pytest.mark.parametrize("mode", ["bare", "handlers", "reraise"])
    def test_the_span_carries_exactly_one_exception_event(self, mode: str) -> None:
        span = _root_span(_app(mode), "/boom")

        assert span.status.status_code is StatusCode.ERROR
        assert _exception_events(span) == [("RuntimeError", "kaboom")]

    @pytest.mark.parametrize("mode", ["bare", "handlers", "reraise"])
    def test_a_broken_stream_is_recorded_as_without_the_handlers(
        self, mode: str
    ) -> None:
        """The SDK adds nothing once the response started.

        The exception is re-raised there and reaches the instrumentor, so
        the event count is whatever the instrumentor writes on its own.
        """
        expected = _exception_events(_root_span(_app("bare"), "/stream"))

        assert expected
        assert _exception_events(_root_span(_app(mode), "/stream")) == expected


class TestWithoutOpenTelemetry:
    """A process that never imported ``opentelemetry.trace`` is untouched."""

    def test_the_500_is_answered_and_nothing_is_imported(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delitem(sys.modules, "opentelemetry.trace")
        app = _app("handlers")

        response = TestClient(app, raise_server_exceptions=False).get("/boom")

        assert response.status_code == 500
        assert "opentelemetry.trace" not in sys.modules

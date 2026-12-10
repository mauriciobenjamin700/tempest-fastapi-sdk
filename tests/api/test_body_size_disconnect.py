"""Issue #973: the ``ClientDisconnect`` after a streamed ``413`` is not an error.

The streaming guard answers ``413`` and then reports ``http.disconnect``,
so a handler that reads the body raises ``ClientDisconnect``. Until the
fix it escaped to the ASGI server (``Exception in ASGI application`` with a
traceback under uvicorn) or, with :func:`register_exception_handlers`, was
logged as an unhandled exception and handed to ``on_server_error`` — one
server error per oversized upload, at no cost to the client.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import BodySizeLimitMiddleware

MAX_BYTES: int = 10


def _chunks() -> Iterator[bytes]:
    """Stream 25 bytes in five chunks, with no ``Content-Length``.

    Yields:
        bytes: One five-byte chunk.
    """
    for _ in range(5):
        yield b"xxxxx"


def _build(*, handlers: bool, server_errors: list[Exception]) -> FastAPI:
    """Build an app whose ``/echo`` reads the whole body by hand.

    Args:
        handlers (bool): Call :func:`register_exception_handlers`.
        server_errors (list[Exception]): Collects every exception handed to
            ``on_server_error``.

    Returns:
        FastAPI: The configured application.
    """
    app = FastAPI()

    @app.post("/echo")
    async def echo(request: Request) -> PlainTextResponse:
        return PlainTextResponse(str(len(await request.body())))

    @app.post("/disconnects")
    async def disconnects() -> PlainTextResponse:
        raise ClientDisconnect()

    async def on_server_error(request: Request, exc: Exception) -> None:
        del request
        server_errors.append(exc)

    if handlers:
        register_exception_handlers(app, on_server_error=on_server_error)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=MAX_BYTES)
    return app


@pytest.mark.parametrize("handlers", [False, True], ids=["bare", "handlers"])
@pytest.mark.parametrize("body", ["chunked", "lying-content-length"])
class TestStreamedOverflowIsQuiet:
    """The client gets ``413`` and nothing is reported as a server error."""

    def test_413_without_error_log_or_escaping_exception(
        self,
        caplog: pytest.LogCaptureFixture,
        handlers: bool,
        body: str,
    ) -> None:
        server_errors: list[Exception] = []
        app = _build(handlers=handlers, server_errors=server_errors)

        with caplog.at_level(logging.DEBUG), TestClient(app) as client:
            if body == "chunked":
                response = client.post("/echo", content=_chunks())
            else:
                response = client.post(
                    "/echo", content=b"x" * 25, headers={"content-length": "5"}
                )

        assert response.status_code == 413
        assert response.json() == {
            "detail": "Request body too large.",
            "code": "REQUEST_BODY_TOO_LARGE",
            "details": {"max_bytes": MAX_BYTES},
        }
        assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []
        assert server_errors == []


class TestOtherDisconnectsStillSurface:
    """Only the disconnect the middleware caused is dropped."""

    def test_disconnect_without_413_is_still_reported(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        server_errors: list[Exception] = []
        app = _build(handlers=True, server_errors=server_errors)

        with caplog.at_level(logging.ERROR), TestClient(app) as client:
            response = client.post("/disconnects", content=b"x")

        assert response.status_code == 500
        assert any(r.levelno >= logging.ERROR for r in caplog.records)
        assert len(server_errors) == 1

    def test_disconnect_without_413_still_reaches_the_server(self) -> None:
        app = _build(handlers=False, server_errors=[])

        with TestClient(app) as client, pytest.raises(ClientDisconnect):
            client.post("/disconnects", content=b"x")

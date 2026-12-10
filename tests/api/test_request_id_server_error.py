"""Issue #964: an unhandled 500 keeps its ``request_id`` in either order.

With ``AccessLogMiddleware`` registered outside ``RequestIDMiddleware`` and
no :func:`register_exception_handlers`, the 500 answered by Starlette's
``ServerErrorMiddleware`` carried no ``x-request-id`` and the access line no
``request_id``: the context variable was already cleared and no response
header ever passed through the access log's ``send`` wrapper.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import AccessLogMiddleware, RequestIDMiddleware

LOGGER_NAME: str = "tempest.access.test_964"


class _Collect(logging.Handler):
    """Keep every record the access logger writes."""

    def __init__(self) -> None:
        """Start with no records."""
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        """Store ``record``.

        Args:
            record (logging.LogRecord): The access line.
        """
        self.records.append(record)


@pytest.fixture
def collected() -> Iterator[_Collect]:
    """Attach a collecting handler to the access logger.

    Yields:
        _Collect: The handler holding the access lines.
    """
    logger = logging.getLogger(LOGGER_NAME)
    handler = _Collect()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)


def _build(*, access_outside: bool, handlers: bool) -> FastAPI:
    """Build an app whose ``/boom`` raises, with the chosen wiring.

    Args:
        access_outside (bool): Register ``AccessLogMiddleware`` after (so
            outside) ``RequestIDMiddleware``.
        handlers (bool): Call :func:`register_exception_handlers`.

    Returns:
        FastAPI: The configured application.
    """
    app = FastAPI()

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("handler exploded")

    if handlers:
        register_exception_handlers(app)
    if access_outside:
        app.add_middleware(RequestIDMiddleware)
        app.add_middleware(AccessLogMiddleware, logger_name=LOGGER_NAME)
    else:
        app.add_middleware(AccessLogMiddleware, logger_name=LOGGER_NAME)
        app.add_middleware(RequestIDMiddleware)
    return app


@pytest.mark.parametrize("handlers", [False, True], ids=["bare", "handlers"])
@pytest.mark.parametrize("access_outside", [True, False], ids=["outside", "inside"])
class TestUnhandledErrorKeepsTheId:
    """Every wiring answers the 500 with the id and logs it."""

    def test_inbound_id_is_echoed_and_logged(
        self, collected: _Collect, access_outside: bool, handlers: bool
    ) -> None:
        app = _build(access_outside=access_outside, handlers=handlers)

        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.get("/boom", headers={"X-Request-ID": "req-1"})

        assert response.status_code == 500
        assert response.headers.get("x-request-id") == "req-1"
        assert len(collected.records) == 1
        assert getattr(collected.records[0], "request_id", None) == "req-1"

    def test_minted_id_matches_between_header_and_log(
        self, collected: _Collect, access_outside: bool, handlers: bool
    ) -> None:
        app = _build(access_outside=access_outside, handlers=handlers)

        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.get("/boom")

        minted = response.headers.get("x-request-id")
        assert response.status_code == 500
        assert minted
        assert getattr(collected.records[0], "request_id", None) == minted


class TestDefaultResponseIsUnchanged:
    """The 500 the middleware sends is the one Starlette would have sent."""

    def test_body_and_content_type_match_starlette(self) -> None:
        app = _build(access_outside=True, handlers=False)

        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.get("/boom")

        assert response.text == "Internal Server Error"
        assert response.headers["content-type"].startswith("text/plain")

    def test_exception_still_reaches_the_test_client(self) -> None:
        app = _build(access_outside=True, handlers=False)

        with (
            TestClient(app) as client,
            pytest.raises(RuntimeError, match="handler exploded"),
        ):
            client.get("/boom")


class TestApplicationHandlerStillAnswers:
    """An app's own ``Exception`` handler keeps rendering the 500."""

    def test_custom_handler_body_wins_and_log_keeps_the_id(
        self, collected: _Collect
    ) -> None:
        app = _build(access_outside=True, handlers=False)

        async def custom(request: Request, exc: Exception) -> Response:
            del request, exc
            return JSONResponse(status_code=500, content={"custom": True})

        app.add_exception_handler(Exception, custom)

        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.get("/boom", headers={"X-Request-ID": "req-2"})

        assert response.json() == {"custom": True}
        assert getattr(collected.records[0], "request_id", None) == "req-2"

"""The traceback of a 500 body is redacted as the log is (#1290)."""

from __future__ import annotations

import io
import logging
from collections.abc import Callable, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from tempest_fastapi_sdk.api import register_exception_handlers
from tempest_fastapi_sdk.core import RedactionFilter, RedactionPolicy

SECRET: str = "segredo-interno"


class Internal(BaseModel):
    """A schema built by the server, not by the client."""

    count: int


@pytest.fixture
def log() -> Iterator[tuple[logging.Logger, io.StringIO]]:
    """Give a logger of its own, with the filter of a custom policy."""
    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    handler.addFilter(RedactionFilter(RedactionPolicy(extra_keys={"cpf"})))
    logger = logging.getLogger("tests.traceback_redaction")
    logger.propagate = False
    logger.addHandler(handler)
    yield logger, buffer
    logger.removeHandler(handler)


def _body(
    action: Callable[[], object], logger: logging.Logger | None = None, **options: None
) -> str:
    """Return the traceback the 500 of ``action`` answers with."""
    app = FastAPI()
    register_exception_handlers(app, include_traceback=True, logger=logger, **options)

    @app.get("/broken")
    async def broken() -> None:
        action()

    response = TestClient(app, raise_server_exceptions=False).get("/broken")
    assert response.status_code == 500
    return "".join(response.json()["details"]["traceback"])


def _invalid() -> None:
    """Fail validation on a value the server had."""
    Internal(count=SECRET)  # type: ignore[arg-type]


def test_a_refused_value_is_not_in_the_body() -> None:
    shown = _body(_invalid)

    assert SECRET not in shown
    assert "count" in shown
    assert "int_parsing" in shown
    assert "in _invalid" in shown


def test_the_body_shows_the_traceback_of_the_log(
    log: tuple[logging.Logger, io.StringIO],
) -> None:
    logger, buffer = log

    def fail() -> None:
        try:
            _invalid()
        except ValueError as error:
            raise RuntimeError("ana@example.com sent token=abc cpf=123") from error

    shown = _body(fail, logger)

    assert shown.strip() in buffer.getvalue()
    for hidden in (SECRET, "ana@example.com sent", "token=abc", "cpf=123 "):
        assert hidden not in shown.splitlines()[-1]
    assert shown.splitlines()[-1].endswith("cpf=[REDACTED]")


def test_with_no_redactor_the_body_is_raw() -> None:
    assert SECRET in _body(_invalid, redact_exception=None)

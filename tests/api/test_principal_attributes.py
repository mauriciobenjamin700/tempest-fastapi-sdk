"""Tests for :func:`tempest_fastapi_sdk.api.principal_attributes` (#1158)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, Request
from starlette.requests import Request as StarletteRequest

from tempest_fastapi_sdk.api import (
    LatencyMiddleware,
    SlowRequestMiddleware,
    SlowRequestSample,
    principal_attributes,
)
from tempest_fastapi_sdk.metrics import RecordingSink


def _request() -> StarletteRequest:
    """Build a bare request with an empty state.

    Returns:
        StarletteRequest: The request.
    """
    return StarletteRequest({"type": "http", "state": {}})


class TestExtractor:
    """The extractor reads the principal and never raises."""

    def test_missing_principal_is_none(self) -> None:
        assert principal_attributes("auth_user")(_request()) == {"user_id": None}

    def test_object_principal(self) -> None:
        request = _request()
        request.state.auth_user = SimpleNamespace(id=7)
        assert principal_attributes("auth_user")(request) == {"user_id": 7}

    def test_mapping_principal_and_custom_names(self) -> None:
        request = _request()
        request.state.claims = {"sub": "abc"}
        extract = principal_attributes("claims", id_field="sub", key="subject")
        assert extract(request) == {"subject": "abc"}

    def test_uuid_becomes_text(self) -> None:
        value = uuid.uuid4()
        request = _request()
        request.state.auth_user = SimpleNamespace(id=value)
        assert principal_attributes("auth_user")(request) == {"user_id": str(value)}

    def test_principal_without_the_field(self) -> None:
        request = _request()
        request.state.auth_user = SimpleNamespace(name="x")
        assert principal_attributes("auth_user")(request) == {"user_id": None}

    @pytest.mark.parametrize(
        "options",
        [
            {"state_attr": ""},
            {"state_attr": "u", "id_field": ""},
            {"state_attr": "u", "key": ""},
        ],
    )
    def test_rejects_empty_names(self, options: dict[str, str]) -> None:
        with pytest.raises(ValueError):
            principal_attributes(**options)


async def test_both_middlewares_report_the_principal() -> None:
    """The id the route stored reaches the exemplar and the slow sample."""
    sink = RecordingSink()
    samples: list[SlowRequestSample] = []
    extract = principal_attributes("auth_user")
    app = FastAPI()

    @app.get("/me")
    async def me(request: Request) -> dict[str, str]:
        request.state.auth_user = SimpleNamespace(id="u-1")
        return {"ok": "yes"}

    @app.get("/public")
    async def public() -> dict[str, str]:
        return {"ok": "yes"}

    app.add_middleware(LatencyMiddleware, sink=sink, attributes=extract)
    app.add_middleware(
        SlowRequestMiddleware,
        threshold_ms=0.0,
        on_slow=samples.append,
        attributes=extract,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        await client.get("/me")
        await client.get("/public")
    exemplars = [dict(record.exemplar or {}) for record in sink.records]
    assert [exemplar["user_id"] for exemplar in exemplars] == ["u-1", None]
    assert [sample.attributes for sample in samples] == [
        {"user_id": "u-1"},
        {"user_id": None},
    ]

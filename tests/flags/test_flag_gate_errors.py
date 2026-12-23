"""A closed flag gate answers the same, whatever FastAPI fails first (#1005)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, FastAPI, Form, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel

from tempest_fastapi_sdk import AppException, register_exception_handlers
from tempest_fastapi_sdk.flags import (
    FeatureFlags,
    MemoryFeatureFlagBackend,
    make_flag_dependency,
)

GATE_BODY: dict[str, object] = {
    "detail": "Feature not available",
    "code": "FEATURE_DISABLED",
    "details": {},
}
JSON: dict[str, str] = {"content-type": "application/json"}


class _Payload(BaseModel):
    """Body of the gated routes."""

    value: int = 0


def _require_token() -> None:
    """Fail like an auth dependency declared before the gate.

    Raises:
        HTTPException: Always, with ``401``.
    """
    raise HTTPException(status_code=401, detail="missing token")


def _app(
    flag_on: bool,
    *,
    envelope_validation_errors: bool = False,
    status_code: int = 404,
    detail: str = "Feature not available",
) -> FastAPI:
    """Build an app with one gated JSON route, one form route and one open route.

    Args:
        flag_on (bool): The state of the ``beta`` flag.
        envelope_validation_errors (bool): Forwarded to
            ``register_exception_handlers``.
        status_code (int): The gate's status code.
        detail (str): The gate's detail.

    Returns:
        FastAPI: The app.
    """
    flags = FeatureFlags(MemoryFeatureFlagBackend({"beta": flag_on}))
    gate = Depends(
        make_flag_dependency(flags, "beta", status_code=status_code, detail=detail),
    )
    app = FastAPI()
    register_exception_handlers(
        app,
        envelope_validation_errors=envelope_validation_errors,
    )

    @app.post("/gated", dependencies=[gate])
    async def gated(payload: _Payload) -> dict[str, int]:
        return {"value": payload.value}

    @app.post("/gated-form", dependencies=[gate])
    async def gated_form(value: str = Form()) -> dict[str, str]:
        return {"value": value}

    @app.post("/gated-auth", dependencies=[Depends(_require_token), gate])
    async def gated_auth(payload: _Payload) -> dict[str, int]:
        return {"value": payload.value}

    @app.post("/open")
    async def open_route(payload: _Payload) -> dict[str, int]:
        return {"value": payload.value}

    return app


def test_closed_route_answers_the_gate_for_malformed_json() -> None:
    """Malformed JSON no longer answers ``422`` and reveals the route."""
    client = TestClient(_app(flag_on=False))
    malformed = client.post("/gated", content="{not json", headers=JSON)
    valid = client.post("/gated", content="{}", headers=JSON)
    assert (malformed.status_code, malformed.json()) == (404, GATE_BODY)
    assert (valid.status_code, valid.json()) == (404, GATE_BODY)


def test_closed_route_answers_the_gate_with_enveloped_validation() -> None:
    """The enveloped validation handler is gated too."""
    client = TestClient(_app(flag_on=False, envelope_validation_errors=True))
    response = client.post("/gated", content="{not json", headers=JSON)
    assert (response.status_code, response.json()) == (404, GATE_BODY)


def test_closed_route_answers_the_gate_for_a_broken_form() -> None:
    """A multipart body FastAPI cannot parse (``400``) is gated too."""
    client = TestClient(_app(flag_on=False))
    response = client.post(
        "/gated-form",
        content=b"--x\r\nnot a part",
        headers={"content-type": "multipart/form-data; boundary=x"},
    )
    assert (response.status_code, response.json()) == (404, GATE_BODY)


def test_closed_route_answers_the_gate_before_an_earlier_dependency() -> None:
    """An ``HTTPException`` from a dependency declared before the gate."""
    client = TestClient(_app(flag_on=False))
    response = client.post("/gated-auth", content="{}", headers=JSON)
    assert (response.status_code, response.json()) == (404, GATE_BODY)


def test_closed_route_answers_the_gate_for_a_wrong_method() -> None:
    """``GET`` on a closed ``POST`` route no longer answers ``405``."""
    client = TestClient(_app(flag_on=False))
    response = client.get("/gated")
    assert (response.status_code, response.json()) == (404, GATE_BODY)


def test_closed_route_uses_the_configured_status() -> None:
    """The gate's own ``status_code`` is what a malformed body gets."""
    client = TestClient(_app(flag_on=False, status_code=403))
    response = client.post("/gated", content="{not json", headers=JSON)
    assert response.status_code == 403
    assert response.json()["code"] == "FEATURE_DISABLED"


def test_open_gate_keeps_framework_errors() -> None:
    """With the flag on, malformed JSON still answers FastAPI's ``422``."""
    client = TestClient(_app(flag_on=True))
    gated = client.post("/gated", content="{not json", headers=JSON)
    auth = client.post("/gated-auth", content="{}", headers=JSON)
    assert gated.status_code == 422
    assert gated.json()["detail"][0]["type"] == "json_invalid"
    assert auth.status_code == 401


def test_route_without_gate_keeps_framework_errors() -> None:
    """An ungated route on the same app is untouched."""
    client = TestClient(_app(flag_on=False))
    response = client.post("/open", content="{not json", headers=JSON)
    assert response.status_code == 422


def test_validation_handler_registered_before_is_kept() -> None:
    """A ``RequestValidationError`` handler registered earlier still answers."""

    async def teapot(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"custom": True}, status_code=418)

    app = FastAPI()
    app.add_exception_handler(RequestValidationError, teapot)
    register_exception_handlers(app)
    register_exception_handlers(app)

    @app.post("/open")
    async def open_route(payload: _Payload) -> dict[str, int]:
        return {"value": payload.value}

    response = TestClient(app).post("/open", content="{not json", headers=JSON)
    assert (response.status_code, response.json()) == (418, {"custom": True})


def test_empty_detail_is_kept() -> None:
    """``detail=""`` answers an empty detail, not ``Internal server error``."""
    client = TestClient(_app(flag_on=False, detail=""))
    response = client.post("/gated", content="{}", headers=JSON)
    assert response.status_code == 404
    assert response.json()["detail"] == ""


def test_app_exception_keeps_an_empty_message() -> None:
    """Only ``None`` falls back to the class message."""
    assert AppException("").message == ""
    assert AppException(None).message == AppException.message


def test_gate_declared_on_include_router_wins_over_malformed_json() -> None:
    """A gate given to ``include_router(dependencies=...)`` is still found (#1164).

    FastAPI keeps the include-level dependencies only in the effective
    route context; ``scope["route"].dependant`` does not list them.
    """
    flags = FeatureFlags(MemoryFeatureFlagBackend({"beta": False}))
    router = APIRouter()

    @router.post("/gated")
    async def gated(payload: _Payload) -> dict[str, int]:
        return {"value": payload.value}

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(
        router,
        prefix="/api",
        dependencies=[Depends(make_flag_dependency(flags, "beta"))],
    )
    response = TestClient(app).post("/api/gated", content=b"{", headers=JSON)
    assert response.status_code == 404
    assert response.json()["code"] == "FEATURE_DISABLED"

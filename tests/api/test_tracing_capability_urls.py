"""``setup_tracing`` exports no capability URL credential in a span attribute.

The ASGI instrumentation records the raw path in ``http.target`` and the
full URL, query included, in ``http.url``. Without a hook, the token of
``/auth/password-reset/{token}``, the ``signature`` of a signed URL and the
OAuth callback's ``code`` / ``state`` reached whatever read the traces. The
WebSocket handshake gets a server span too, with the ``?token=`` in it.
"""

from __future__ import annotations

from collections.abc import Iterator
from uuid import UUID

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from starlette.websockets import WebSocketDisconnect

from tempest_fastapi_sdk.api import setup_tracing
from tempest_fastapi_sdk.settings import WebSocketSettings
from tempest_fastapi_sdk.websockets import (
    WebSocketConnection,
    WebSocketHub,
    make_websocket_router,
)

TOKEN: str = "SPANRESETTOKEN0001"
SIGNATURE: str = "SPANSIGNATURE0002"
OAUTH_CODE: str = "SPANOAUTHCODE0003"
OAUTH_STATE: str = "SPANOAUTHSTATE0004"


@pytest.fixture
def spans() -> Iterator[InMemorySpanExporter]:
    """Capture every span the shared tracer provider finishes.

    Yields:
        InMemorySpanExporter: The exporter.
    """
    provider = setup_tracing(FastAPI(), service_name="svc", otlp_endpoint=None)
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    try:
        yield exporter
    finally:
        provider.force_flush()
        exporter.shutdown()


def _app() -> FastAPI:
    """Build an app with the three kinds of capability URL.

    Returns:
        FastAPI: The app, not yet instrumented.
    """
    app = FastAPI()

    @app.get("/auth/password-reset/{token}")
    async def reset(token: str) -> dict[str, str]:
        return {}

    @app.get("/files/{key}")
    async def files(key: str) -> dict[str, str]:
        return {}

    @app.get("/auth/oauth/{provider}/callback")
    async def callback(provider: str) -> dict[str, str]:
        return {}

    return app


def _exercise(app: FastAPI) -> None:
    """Send one request to each capability URL.

    Args:
        app (FastAPI): The instrumented app.
    """
    with TestClient(app) as client:
        client.get(f"/auth/password-reset/{TOKEN}")
        client.get(f"/files/report.pdf?expires=9999999999&signature={SIGNATURE}")
        client.get(f"/auth/oauth/google/callback?code={OAUTH_CODE}&state={OAUTH_STATE}")


def _exported(exporter: InMemorySpanExporter) -> str:
    """Render every finished span's name and attributes.

    Args:
        exporter (InMemorySpanExporter): The span sink.

    Returns:
        str: One line per span.
    """
    return "\n".join(
        f"{span.name} {dict(span.attributes or {})!r}"
        for span in exporter.get_finished_spans()
    )


def test_span_attributes_carry_no_credential(spans: InMemorySpanExporter) -> None:
    app = _app()
    setup_tracing(app, service_name="svc", otlp_endpoint=None)
    _exercise(app)
    exported = _exported(spans)
    assert "/auth/password-reset/[REDACTED]" in exported
    assert "signature=[REDACTED]" in exported
    for secret in (TOKEN, SIGNATURE, OAUTH_CODE, OAUTH_STATE):
        assert secret not in exported


def test_opt_out_exports_the_raw_url(spans: InMemorySpanExporter) -> None:
    app = _app()
    setup_tracing(
        app, service_name="svc", otlp_endpoint=None, redact_capability_urls=False
    )
    _exercise(app)
    exported = _exported(spans)
    assert TOKEN in exported
    assert SIGNATURE in exported


def test_websocket_handshake_span_hides_the_token(
    spans: InMemorySpanExporter,
) -> None:
    async def resolve(token: str) -> UUID | None:
        return None

    async def handler(
        ws: WebSocket, connection: WebSocketConnection, hub: WebSocketHub
    ) -> None:
        return None

    app = FastAPI()
    app.include_router(
        make_websocket_router(
            handler,
            hub=WebSocketHub(),
            bearer_resolver=resolve,
            settings=WebSocketSettings(_env_file=None),
        )
    )
    setup_tracing(app, service_name="svc", otlp_endpoint=None)
    with (
        TestClient(app) as client,
        client.websocket_connect("/ws?token=SPANWSTOKEN0005&v=1") as ws,
        pytest.raises(WebSocketDisconnect),
    ):
        ws.receive_text()
    exported = _exported(spans)
    assert "/ws?token=[REDACTED]&v=1" in exported
    assert "SPANWSTOKEN0005" not in exported

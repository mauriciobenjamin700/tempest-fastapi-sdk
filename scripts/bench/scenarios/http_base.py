"""HTTP stack scenarios: FastAPI alone, then the SDK's layers one at a time.

Each app answers the same tiny JSON, so the difference between two
scenarios is the cost of what was added — handlers, middlewares, access log,
layer timings, the 500 path and the alert on it.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence

from fastapi import FastAPI
from pydantic import Field

from scripts.bench.scenario import Probe, Scenario
from tempest_fastapi_sdk import BaseSchema, register_exception_handlers
from tempest_fastapi_sdk.alerts import (
    AlertNotifier,
    AlertSchema,
    make_server_error_alert,
    static_recipients,
)
from tempest_fastapi_sdk.api.middlewares import (
    AccessLogMiddleware,
    PublicSchemeMiddleware,
    RequestIDMiddleware,
)
from tempest_fastapi_sdk.core import configure_logging


class ItemSchema(BaseSchema):
    """A small body with validation, like a typical create endpoint.

    Attributes:
        name (str): Item name.
        quantity (int): Quantity.
        tags (list[str]): Tags.
    """

    name: str = Field(min_length=1, max_length=80)
    quantity: int = Field(ge=0)
    tags: list[str] = Field(default_factory=list)


ITEM_BODY: str = '{"name": "widget", "quantity": 3, "tags": ["a", "b"]}'


class _CountingChannel:
    """An alert channel that only counts, so the bench measures the SDK."""

    def __init__(self) -> None:
        """Start at zero."""
        self.sent: int = 0

    async def send(self, alert: AlertSchema, recipients: Sequence[str], /) -> None:
        """Count one delivery.

        Args:
            alert (AlertSchema): Ignored.
            recipients (Sequence[str]): Ignored.
        """
        self.sent += 1


def _quiet_json_logging() -> None:
    """Configure the SDK's JSON logging, writing to ``/dev/null``.

    The formatting cost is real; the disk is not part of what is measured.
    """
    configure_logging(level="INFO", json_output=True, stdout=True, file_output=False)
    sink = open(os.devnull, "w")  # noqa: SIM115
    for handler in logging.getLogger().handlers:
        if isinstance(handler, logging.StreamHandler):
            handler.setStream(sink)


def _routes(app: FastAPI) -> FastAPI:
    """Add the routes every scenario shares.

    Args:
        app (FastAPI): The app.

    Returns:
        FastAPI: The same app.
    """

    @app.get("/ping")
    async def ping() -> dict[str, str]:
        """Answer a constant."""
        return {"ok": "1"}

    @app.post("/items", status_code=201)
    async def create_item(item: ItemSchema) -> ItemSchema:
        """Validate and echo a body."""
        return item

    @app.get("/boom")
    async def boom() -> dict[str, str]:
        """Fail like an unexpected bug."""
        raise RuntimeError("bench failure for maria@example.com token=abc")

    return app


def baseline() -> FastAPI:
    """FastAPI with no SDK piece.

    Returns:
        FastAPI: The app.
    """
    return _routes(FastAPI())


def handlers() -> FastAPI:
    """Only ``register_exception_handlers``.

    Returns:
        FastAPI: The app.
    """
    app = _routes(FastAPI())
    register_exception_handlers(app)
    return app


def template_stack() -> FastAPI:
    """The stack ``tempest new`` generates: request id, scheme, handlers.

    Returns:
        FastAPI: The app.
    """
    app = _routes(FastAPI())
    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(PublicSchemeMiddleware, scheme="https")
    register_exception_handlers(app)
    return app


def request_id_only() -> FastAPI:
    """Only ``RequestIDMiddleware``.

    Returns:
        FastAPI: The app.
    """
    app = _routes(FastAPI())
    app.add_middleware(RequestIDMiddleware)
    return app


def public_scheme_only() -> FastAPI:
    """Only ``PublicSchemeMiddleware``.

    Returns:
        FastAPI: The app.
    """
    app = _routes(FastAPI())
    app.add_middleware(PublicSchemeMiddleware, scheme="https")
    return app


def errors_baseline() -> FastAPI:
    """FastAPI alone answering 500 (Starlette's default error path).

    Returns:
        FastAPI: The app.
    """
    return _routes(FastAPI())


def access_log(include_layer_timings: bool = False) -> FastAPI:
    """Template stack plus the JSON access log.

    Args:
        include_layer_timings (bool): Turn the per-layer timing on.

    Returns:
        FastAPI: The app.
    """
    _quiet_json_logging()
    app = _routes(FastAPI())
    app.add_middleware(AccessLogMiddleware, include_layer_timings=include_layer_timings)
    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(PublicSchemeMiddleware, scheme="https")
    register_exception_handlers(app)
    return app


def access_log_timings() -> FastAPI:
    """Access log with ``include_layer_timings=True``.

    Returns:
        FastAPI: The app.
    """
    return access_log(include_layer_timings=True)


def errors_quiet() -> FastAPI:
    """Template stack answering 500, logging to ``/dev/null``.

    Returns:
        FastAPI: The app.
    """
    _quiet_json_logging()
    return template_stack()


def errors_alerting() -> FastAPI:
    """Template stack answering 500 with the alert callback on.

    Returns:
        FastAPI: The app.
    """
    _quiet_json_logging()
    app = _routes(FastAPI())
    app.add_middleware(RequestIDMiddleware)
    notifier = AlertNotifier(_CountingChannel(), static_recipients(["ops@bench.local"]))
    register_exception_handlers(app, on_server_error=make_server_error_alert(notifier))
    return app


_HERE = "scripts.bench.scenarios.http_base"

SCENARIOS: list[Scenario] = [
    Scenario(
        name="http_baseline",
        area="http",
        description="FastAPI alone, GET returning a constant",
        factory=f"{_HERE}:baseline",
        probe=Probe("/ping"),
    ),
    Scenario(
        name="http_handlers",
        area="http",
        description="+ register_exception_handlers",
        factory=f"{_HERE}:handlers",
        probe=Probe("/ping"),
        baseline="http_baseline",
    ),
    Scenario(
        name="http_template_stack",
        area="http",
        description="+ RequestID + PublicScheme (what tempest new ships)",
        factory=f"{_HERE}:template_stack",
        probe=Probe("/ping"),
        baseline="http_baseline",
    ),
    Scenario(
        name="http_request_id",
        area="http",
        description="+ RequestIDMiddleware only",
        factory=f"{_HERE}:request_id_only",
        probe=Probe("/ping"),
        baseline="http_baseline",
    ),
    Scenario(
        name="http_public_scheme",
        area="http",
        description="+ PublicSchemeMiddleware only",
        factory=f"{_HERE}:public_scheme_only",
        probe=Probe("/ping"),
        baseline="http_baseline",
    ),
    Scenario(
        name="http_access_log",
        area="http",
        description="template stack + JSON AccessLog",
        factory=f"{_HERE}:access_log",
        probe=Probe("/ping"),
        baseline="http_template_stack",
    ),
    Scenario(
        name="http_access_log_timings",
        area="http",
        description="AccessLog with include_layer_timings=True",
        factory=f"{_HERE}:access_log_timings",
        probe=Probe("/ping"),
        baseline="http_access_log",
    ),
    Scenario(
        name="http_body_baseline",
        area="http",
        description="FastAPI alone, POST validating and echoing a body",
        factory=f"{_HERE}:baseline",
        probe=Probe(
            "/items",
            method="POST",
            body=ITEM_BODY,
            headers={"content-type": "application/json"},
            expect_status=201,
        ),
    ),
    Scenario(
        name="http_body_template_stack",
        area="http",
        description="template stack, POST validating and echoing a body",
        factory=f"{_HERE}:template_stack",
        probe=Probe(
            "/items",
            method="POST",
            body=ITEM_BODY,
            headers={"content-type": "application/json"},
            expect_status=201,
        ),
        baseline="http_body_baseline",
    ),
    Scenario(
        name="http_500_baseline",
        area="http",
        description="FastAPI alone, every request raises (Starlette default 500)",
        factory=f"{_HERE}:errors_baseline",
        probe=Probe("/boom", expect_status=500),
    ),
    Scenario(
        name="http_500",
        area="http",
        description="template stack, every request raises (500 envelope + 500 log)",
        factory=f"{_HERE}:errors_quiet",
        probe=Probe("/boom", expect_status=500),
        baseline="http_500_baseline",
    ),
    Scenario(
        name="http_500_alerts",
        area="http",
        description="500 storm with make_server_error_alert (dedup path)",
        factory=f"{_HERE}:errors_alerting",
        probe=Probe("/boom", expect_status=500),
        baseline="http_500",
    ),
]

__all__: list[str] = ["SCENARIOS"]

"""Tests for the API 5xx alert — wiring, fingerprint and redaction.

Every test goes through a real FastAPI app with the SDK's handlers, because
the alert runs as the ``on_server_error`` background task and that is the
path a consumer gets.
"""

from __future__ import annotations

from collections.abc import Collection

from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.alerts import (
    UNMATCHED_ROUTE,
    AlertNotifier,
    EmailAlertChannel,
    make_server_error_alert,
    static_recipients,
)
from tempest_fastapi_sdk.api.middlewares import RequestIDMiddleware
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils


def _app(mailer: FakeEmailUtils, *, statuses: Collection[int] | None = None) -> FastAPI:
    """Build an app whose 5xx e-mail ``mailer``.

    Args:
        mailer (FakeEmailUtils): Collects the alerts.
        statuses (Collection[int] | None): Passed to
            :func:`make_server_error_alert`.

    Returns:
        FastAPI: The app.
    """
    notifier = AlertNotifier(
        EmailAlertChannel(mailer), static_recipients(["ops@example.test"])
    )
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    register_exception_handlers(
        app, on_server_error=make_server_error_alert(notifier, statuses=statuses)
    )

    @app.get("/items/{item_id}")
    async def read_item(item_id: str) -> dict[str, str]:
        """Fail with a message holding secrets.

        Args:
            item_id (str): Ignored.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError(
            "lookup failed for maria@example.com token=abc123secret "
            "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig"
        )

    @app.get("/unavailable")
    async def unavailable() -> dict[str, str]:
        """Answer a deliberate 503.

        Raises:
            HTTPException: Always, 503.
        """
        raise HTTPException(status_code=503, detail="maintenance")

    return app


def _client(app: FastAPI) -> AsyncClient:
    """Wrap ``app`` in a client that returns the 500 instead of raising.

    Args:
        app (FastAPI): The app.

    Returns:
        AsyncClient: The client.
    """
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    return AsyncClient(transport=transport, base_url="http://test")


class TestWiring:
    """The callback fires after the response, and only once per bug."""

    async def test_unhandled_500_sends_one_email(self) -> None:
        """The client still gets the 500; the admin gets one e-mail."""
        mailer = FakeEmailUtils()

        async with _client(_app(mailer)) as client:
            response = await client.get("/items/42")

        assert response.status_code == 500
        assert len(mailer.outbox) == 1
        sent = mailer.outbox[0]
        assert sent.to == ("ops@example.test",)
        assert sent.subject == ("[ALERT] 500 GET /items/{item_id}: RuntimeError")

    async def test_same_bug_on_different_ids_is_one_alert(self) -> None:
        """The route template, not the path, is the fingerprint."""
        mailer = FakeEmailUtils()

        async with _client(_app(mailer)) as client:
            for item_id in ("1", "2", "3", "4"):
                response = await client.get(f"/items/{item_id}")
                assert response.status_code == 500

        assert len(mailer.outbox) == 1

    async def test_deliberate_503_alerts_by_default(self) -> None:
        """Every 5xx the handlers report alerts unless filtered."""
        mailer = FakeEmailUtils()

        async with _client(_app(mailer)) as client:
            response = await client.get("/unavailable")

        assert response.status_code == 503
        assert len(mailer.outbox) == 1
        assert mailer.outbox[0].subject.startswith("[ALERT] 503 GET /unavailable")

    async def test_statuses_filter_out_the_503(self) -> None:
        """``statuses={500}`` keeps a deliberate 503 quiet."""
        mailer = FakeEmailUtils()

        async with _client(_app(mailer, statuses={500})) as client:
            await client.get("/unavailable")
            await client.get("/items/1")

        assert [sent.subject.split()[1] for sent in mailer.outbox] == ["500"]

    async def test_smtp_failure_keeps_the_500_envelope(self) -> None:
        """A broken mailer changes nothing the client sees."""
        mailer = FakeEmailUtils()
        mailer.fail_next(OSError("smtp refused"))

        async with _client(_app(mailer)) as client:
            response = await client.get("/items/42")

        assert response.status_code == 500
        assert response.json()["code"] == "INTERNAL_SERVER_ERROR"
        assert mailer.outbox == []


class TestRedaction:
    """What the e-mail must never carry."""

    async def test_body_holds_no_secret_from_message_header_or_query(self) -> None:
        """E-mail, token, bearer, the concrete id and the query stay out."""
        mailer = FakeEmailUtils()

        async with _client(_app(mailer)) as client:
            await client.get(
                "/items/9f1c-private-id?api_key=querysecret",
                headers={"Authorization": "Bearer headersecret"},
            )

        sent = mailer.outbox[0]
        text = sent.subject + sent.body
        for leaked in (
            "maria@example.com",
            "abc123secret",
            "eyJhbGciOiJIUzI1NiJ9",
            "9f1c-private-id",
            "querysecret",
            "headersecret",
        ):
            assert leaked not in text, leaked
        assert "route: /items/{item_id}" in sent.body

    async def test_traceback_names_frames_without_source(self) -> None:
        """Frames are ``file:line in function``; no source line."""
        mailer = FakeEmailUtils()

        async with _client(_app(mailer)) as client:
            await client.get("/items/1")

        body = mailer.outbox[0].body
        assert "traceback (innermost last):" in body
        assert "in read_item" in body
        assert "raise RuntimeError(" not in body

    async def test_request_id_reaches_the_alert(self) -> None:
        """The id the client got in the header is the one in the e-mail."""
        mailer = FakeEmailUtils()

        async with _client(_app(mailer)) as client:
            response = await client.get("/items/1")

        request_id = response.headers["x-request-id"]
        assert f"request_id: {request_id}" in mailer.outbox[0].body


class TestUnmatchedRoute:
    """A failure before routing has no template."""

    async def test_middleware_failure_is_labelled_unmatched(self) -> None:
        """No route matched, so the label is the constant, not the path."""
        mailer = FakeEmailUtils()
        notifier = AlertNotifier(
            EmailAlertChannel(mailer), static_recipients(["ops@example.test"])
        )
        app = FastAPI()

        @app.middleware("http")
        async def explode(request: object, call_next: object) -> object:
            """Fail before routing.

            Args:
                request (object): Ignored.
                call_next (object): Ignored.

            Raises:
                ValueError: Always.
            """
            raise ValueError("middleware broke")

        register_exception_handlers(
            app, on_server_error=make_server_error_alert(notifier)
        )

        async with _client(app) as client:
            response = await client.get("/secret/path/123")

        assert response.status_code == 500
        assert len(mailer.outbox) == 1
        assert f"route: {UNMATCHED_ROUTE}" in mailer.outbox[0].body
        assert "/secret/path/123" not in mailer.outbox[0].body

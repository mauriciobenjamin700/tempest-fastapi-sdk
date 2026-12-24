"""No SDK diagnostic writer keeps a capability URL credential in clear.

``AccessLogMiddleware`` hid the password-reset token segment and the signed
URL ``signature`` by default, but the other writers of a request path did not:
the exception handlers logged ``request.url.path`` into ``error.log`` and
``500.log``, ``SlowRequestSample.path`` and the ``LatencyMiddleware`` exemplar
(persisted by ``RedisLatencyStore`` and ``LatencyRollup``) copied the raw
path, and nothing hid the OAuth callback ``code`` / ``state`` pair, which is
enough to replay a refused callback. The SSE ``?ticket=`` and any parameter
name the application chose for a credential stayed in clear until #1244.
"""

from __future__ import annotations

import asyncio
import logging

import fakeredis
import httpx
import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from tempest_fastapi_sdk import NotFoundException, register_exception_handlers
from tempest_fastapi_sdk.api import (
    AccessLogMiddleware,
    LatencyMiddleware,
    SlowRequestMiddleware,
    SlowRequestSample,
    make_bearer_token_dependency,
)
from tempest_fastapi_sdk.core import REDACTED
from tempest_fastapi_sdk.exceptions import UnauthorizedException
from tempest_fastapi_sdk.metrics import RecordingSink, RedisLatencyStore
from tempest_fastapi_sdk.sse import SSEBroker, make_sse_router
from tempest_fastapi_sdk.utils import JWTUtils

TOKEN: str = "LIVERESETTOKEN0123456789"
"""A dummy password-reset token that must never be written anywhere."""

OAUTH_CODE: str = "LIVEOAUTHCODE4567"
"""A dummy authorization code that must never be written anywhere."""

OAUTH_STATE: str = "LIVEOAUTHSTATE89"
"""A dummy OAuth ``state`` that must never be written anywhere."""


def _capability_app() -> FastAPI:
    """Build an app whose capability routes fail in every handled way.

    Returns:
        FastAPI: The app, with the SDK exception handlers registered.
    """
    app = FastAPI()
    register_exception_handlers(app, envelope_validation_errors=True)

    @app.get("/auth/password-reset/{token}")
    async def reset(token: str, mode: str = "ok") -> dict[str, str]:
        """Fail the way ``mode`` asks.

        Args:
            token (str): The capability token.
            mode (str): Which failure to raise.

        Returns:
            dict[str, str]: An empty body when ``mode`` is ``ok``.

        Raises:
            RuntimeError: For ``mode=crash``.
            NotFoundException: For ``mode=app``.
            HTTPException: For ``mode=http500`` and ``mode=http404``.
        """
        del token
        if mode == "crash":
            raise RuntimeError("database unavailable")
        if mode == "app":
            raise NotFoundException(message="gone")
        if mode == "http500":
            raise HTTPException(status_code=500, detail="down")
        if mode == "http404":
            raise HTTPException(status_code=404, detail="gone")
        return {}

    @app.get("/auth/email-verify/{token}")
    async def verify(token: str, attempt: int) -> dict[str, str]:
        """Answer ``422`` when ``attempt`` is not an integer.

        Args:
            token (str): The capability token.
            attempt (int): A typed query parameter.

        Returns:
            dict[str, str]: An empty body.
        """
        del token, attempt
        return {}

    return app


async def _get(app: FastAPI, url: str) -> int:
    """Issue one GET and return the status.

    Args:
        app (FastAPI): The app.
        url (str): Path and query.

    Returns:
        int: The status (500 when the app raised).
    """
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        return (await client.get(url)).status_code


def _leaks(records: list[logging.LogRecord], *secrets: str) -> list[str]:
    """Return the rendered records that still carry one of ``secrets``.

    Args:
        records (list[logging.LogRecord]): The captured records.
        *secrets (str): The values that must not appear.

    Returns:
        list[str]: Message plus attributes of every leaking SDK record. The
        test client's own ``httpx`` request line is not the SDK's.
    """
    rendered = [
        f"{record.getMessage()} {record.__dict__!r}"
        for record in records
        if not record.name.startswith("httpx")
    ]
    return [line for line in rendered if any(secret in line for secret in secrets)]


class TestExceptionHandlers:
    @pytest.mark.parametrize(
        ("url", "status"),
        [
            (f"/auth/password-reset/{TOKEN}?mode=crash", 500),
            (f"/auth/password-reset/{TOKEN}?mode=app", 404),
            (f"/auth/password-reset/{TOKEN}?mode=http500", 500),
            (f"/auth/password-reset/{TOKEN}?mode=http404", 404),
            (f"/auth/email-verify/{TOKEN}?attempt=x", 422),
        ],
    )
    async def test_failure_on_capability_route_logs_no_token(
        self,
        caplog: pytest.LogCaptureFixture,
        url: str,
        status: int,
    ) -> None:
        with caplog.at_level(logging.DEBUG):
            assert await _get(_capability_app(), url) == status
        handler_records = [r for r in caplog.records if hasattr(r, "path")]
        assert handler_records
        assert not _leaks(caplog.records, TOKEN)
        assert all(REDACTED in str(r.__dict__["path"]) for r in handler_records)

    async def test_failing_server_error_callback_logs_no_token(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        async def on_server_error(request: Request, exc: Exception) -> None:
            raise RuntimeError("alert channel down")

        app = FastAPI()
        register_exception_handlers(app, on_server_error=on_server_error)

        @app.get("/auth/password-reset/{token}")
        async def reset(token: str) -> None:
            raise RuntimeError("database unavailable")

        with caplog.at_level(logging.DEBUG):
            assert await _get(app, f"/auth/password-reset/{TOKEN}") == 500
            await asyncio.sleep(0)
        assert any("on_server_error" in r.getMessage() for r in caplog.records)
        assert not _leaks(caplog.records, TOKEN)


class TestSlowRequestSample:
    async def test_sample_path_is_redacted(self) -> None:
        samples: list[SlowRequestSample] = []
        app = FastAPI()

        @app.get("/auth/password-reset/{token}")
        async def reset(token: str) -> dict[str, str]:
            return {}

        app.add_middleware(
            SlowRequestMiddleware, threshold_ms=0, on_slow=samples.append
        )
        assert await _get(app, f"/auth/password-reset/{TOKEN}") == 200
        [sample] = samples
        assert sample.path == f"/auth/password-reset/{REDACTED}"
        assert sample.route == "/auth/password-reset/{token}"

    async def test_opt_out_keeps_the_raw_path(self) -> None:
        samples: list[SlowRequestSample] = []
        app = FastAPI()

        @app.get("/auth/password-reset/{token}")
        async def reset(token: str) -> dict[str, str]:
            return {}

        app.add_middleware(
            SlowRequestMiddleware,
            threshold_ms=0,
            on_slow=samples.append,
            redact_capability_urls=False,
        )
        assert await _get(app, f"/auth/password-reset/{TOKEN}") == 200
        assert samples[0].path == f"/auth/password-reset/{TOKEN}"


def _latency_app(sink: object, **options: object) -> FastAPI:
    """Build an app with a capability route behind ``LatencyMiddleware``.

    Args:
        sink (object): The metric sink.
        **options (object): Forwarded to the middleware.

    Returns:
        FastAPI: The app.
    """
    app = FastAPI()

    @app.get("/auth/password-reset/{token}")
    async def reset(token: str) -> dict[str, str]:
        return {}

    app.add_middleware(LatencyMiddleware, sink=sink, **options)  # type: ignore[arg-type]
    return app


class TestLatencyExemplar:
    async def test_exemplar_path_is_redacted(self) -> None:
        sink = RecordingSink()
        assert await _get(_latency_app(sink), f"/auth/password-reset/{TOKEN}") == 200
        [record] = sink.records
        assert record.exemplar["path"] == f"/auth/password-reset/{REDACTED}"

    async def test_token_never_reaches_redis(self) -> None:
        redis = fakeredis.FakeAsyncRedis()
        store = RedisLatencyStore(redis)
        app = _latency_app(store)
        assert await _get(app, f"/auth/password-reset/{TOKEN}") == 200
        await store.flush()
        dumped: list[str] = []
        for key in await redis.keys("*"):
            kind = (await redis.type(key)).decode()
            if kind == "hash":
                dumped.append(repr(await redis.hgetall(key)))
            elif kind == "string":
                dumped.append(repr(await redis.get(key)))
            elif kind == "zset":
                dumped.append(repr(await redis.zrange(key, 0, -1)))
            elif kind == "list":
                dumped.append(repr(await redis.lrange(key, 0, -1)))
        assert dumped
        assert not [blob for blob in dumped if TOKEN in blob]

    async def test_opt_out_keeps_the_raw_path(self) -> None:
        sink = RecordingSink()
        app = _latency_app(sink, redact_capability_urls=False)
        await _get(app, f"/auth/password-reset/{TOKEN}")
        assert sink.records[0].exemplar["path"] == f"/auth/password-reset/{TOKEN}"


class TestOAuthCallbackAccessLog:
    async def test_code_and_state_are_redacted(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        app = FastAPI()

        @app.get("/auth/oauth/{provider}/callback")
        async def callback(provider: str) -> JSONResponse:
            return JSONResponse({"detail": "state mismatch"}, status_code=400)

        app.add_middleware(AccessLogMiddleware, logger_name="tempest.access.oauth")
        url = (
            f"/auth/oauth/google/callback?code={OAUTH_CODE}"
            f"&state={OAUTH_STATE}&scope=email"
        )
        with caplog.at_level(logging.INFO, logger="tempest.access.oauth"):
            assert await _get(app, url) == 400
        [record] = [r for r in caplog.records if r.name == "tempest.access.oauth"]
        assert record.http_query == (f"code={REDACTED}&state={REDACTED}&scope=email")
        assert not _leaks(caplog.records, OAUTH_CODE, OAUTH_STATE)


async def _refuse_user() -> object:
    """Stand in for the ticket route's user dependency.

    Returns:
        object: Never; the routes under test do not reach it.

    Raises:
        UnauthorizedException: Always.
    """
    raise UnauthorizedException(message="no session")


class TestQueryCredentials:
    """The credentials the SDK's routes read from the query string (#1244)."""

    @pytest.mark.parametrize(
        ("url", "logged"),
        [
            (
                "/sse/stream?ticket=SEGREDO&code=OAUTHCODE",
                f"ticket={REDACTED}&code={REDACTED}",
            ),
            ("/live/stream?bilhete=SEGREDO&v=1", f"bilhete={REDACTED}&v=1"),
            ("/export?jwt=SEGREDO", f"jwt={REDACTED}"),
        ],
    )
    async def test_access_log_hides_them(
        self,
        caplog: pytest.LogCaptureFixture,
        url: str,
        logged: str,
    ) -> None:
        tokens = JWTUtils(secret="x" * 40)
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(
            make_sse_router(SSEBroker(), tokens=tokens, current_user=_refuse_user)
        )
        app.include_router(
            make_sse_router(
                SSEBroker(),
                tokens=tokens,
                current_user=_refuse_user,
                prefix="/live",
                ticket_param="bilhete",
            )
        )

        @app.get(
            "/export",
            dependencies=[
                Depends(make_bearer_token_dependency(tokens, query_param="jwt"))
            ],
        )
        async def export() -> dict[str, str]:
            return {}

        app.add_middleware(AccessLogMiddleware, logger_name="tempest.access.query")
        with caplog.at_level(logging.INFO):
            assert await _get(app, url) == 401
        [record] = [r for r in caplog.records if r.name == "tempest.access.query"]
        assert record.http_query == logged
        assert not _leaks(caplog.records, "SEGREDO", "OAUTHCODE")

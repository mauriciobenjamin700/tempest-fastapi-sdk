"""``HEAD`` on the ``GET`` routes of the SDK, which FastAPI 0.170.0 made run."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
from fastapi import APIRouter, FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import Response

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.auth import (
    ActivationToken,
    UserAuthService,
    make_auth_pages_router,
    make_auth_router,
)
from tempest_fastapi_sdk.sessions import MemorySessionStore, SessionAuth
from tempest_fastapi_sdk.settings import SessionSettings
from tempest_fastapi_sdk.sse import EventStream, SSEBroker
from tempest_fastapi_sdk.storage import object_download_response
from tempest_fastapi_sdk.testing.fakes import FakeObjectStorageClient
from tests.auth.service_world import _backend_service

PASSWORD: str = "Str0ng-pass-xyz!"


def client_for(app: FastAPI) -> AsyncClient:
    """Return a client that talks to the app in process.

    Args:
        app (FastAPI): The app.

    Returns:
        AsyncClient: The client.
    """
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _api_router(service: UserAuthService, session: AsyncSession) -> APIRouter:
    """Build the API router with the backend links.

    Args:
        service (UserAuthService): The service.
        session (AsyncSession): The session every request shares.

    Returns:
        APIRouter: The router.
    """

    async def factory() -> AsyncIterator[AsyncSession]:
        yield session

    return make_auth_router(service, session_factory=factory)


def _pages_router(service: UserAuthService, session: AsyncSession) -> APIRouter:
    """Build the pages router.

    Args:
        service (UserAuthService): The service.
        session (AsyncSession): The session every request shares.

    Returns:
        APIRouter: The router.
    """

    async def factory() -> AsyncIterator[AsyncSession]:
        yield session

    return make_auth_pages_router(
        service,
        factory,
        session_auth=SessionAuth(
            user_model=service.user_model,
            store=MemorySessionStore(),
            settings=SessionSettings(SESSION_COOKIE_SECURE=False),
        ),
    )


class TestLinksThatSpendAToken:
    @pytest.mark.parametrize(
        ("build", "prefix"), [(_api_router, "/auth"), (_pages_router, "")]
    )
    async def test_head_leaves_the_activation_for_the_click(
        self,
        session: AsyncSession,
        build: Callable[[UserAuthService, AsyncSession], APIRouter],
        prefix: str,
    ) -> None:
        service = _backend_service()
        user, activation = await service.signup(
            session, email="ana@example.com", password=PASSWORD
        )
        assert isinstance(activation, ActivationToken)
        await session.commit()
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(build(service, session))
        url = f"{prefix}/activate/{activation.token}"
        async with client_for(app) as client:
            assert (await client.head(url)).status_code == 405
            await session.refresh(user)
            assert not user.is_active
            assert (await client.get(url)).status_code in {200, 303}
        await session.refresh(user)
        assert user.is_active

    @pytest.mark.parametrize("path", ["email-change", "email-verify"])
    async def test_the_other_links(self, session: AsyncSession, path: str) -> None:
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(_api_router(_backend_service(), session))
        async with client_for(app) as client:
            assert (await client.head(f"/auth/{path}/x")).status_code == 405
            assert (await client.get(f"/auth/{path}/x")).status_code == 400


async def _sync_cleanup(calls: list[str]) -> None:
    """Record a call.

    Args:
        calls (list[str]): Where to record it.
    """
    calls.append("async")


class TestServerSentEvents:
    async def test_head_leaves_no_subscriber(self) -> None:
        broker = SSEBroker()
        app = FastAPI()

        @app.get("/stream")
        async def stream() -> Response:
            return broker.response("c")

        async with client_for(app) as client:
            for _ in range(3):
                head = await client.head("/stream")
                assert head.status_code in {200, 405}
        assert broker.local_subscribers("c") == 0

    @pytest.mark.parametrize("kind", ["sync", "async"])
    async def test_cleanup_runs_once_without_a_frame_read(self, kind: str) -> None:
        calls: list[str] = []
        cleanups: dict[str, Callable[[], None] | Callable[[], Awaitable[None]]] = {
            "sync": lambda: calls.append("sync"),
            "async": lambda: _sync_cleanup(calls),
        }
        response = EventStream().response(on_disconnect=cleanups[kind])

        async def receive() -> dict[str, str]:
            return {"type": "http.disconnect"}

        async def gone(message: object) -> None:
            raise OSError("client left")

        scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
        with pytest.raises(Exception):  # noqa: B017
            await response(scope, receive, gone)
        assert calls == [kind]

    async def test_cleanup_runs_once_when_the_stream_ends(self) -> None:
        calls: list[int] = []
        app = FastAPI()

        @app.get("/stream")
        async def stream() -> Response:
            events = EventStream()
            await events.publish("one")
            await events.close()
            return events.response(on_disconnect=lambda: calls.append(1))

        async with client_for(app) as client:
            assert "one" in (await client.get("/stream")).text
        assert calls == [1]


class TestDownloads:
    @pytest.mark.parametrize(
        ("headers", "status", "length"),
        [({}, 200, "5"), ({"Range": "bytes=1-2"}, 206, "2")],
    )
    async def test_head_does_not_open_the_object(
        self, headers: dict[str, str], status: int, length: str
    ) -> None:
        store = FakeObjectStorageClient()
        await store.put_object("a.txt", b"hello")
        app = FastAPI()

        @app.api_route("/file", methods=["GET", "HEAD"])
        async def file(request: Request) -> Response:
            return await object_download_response(store, "a.txt", request=request)

        async with client_for(app) as client:
            head = await client.head("/file", headers=headers)
            opened = [c for c in store.calls if "stream_object" in str(c)]
            assert opened == []
            get = await client.get("/file", headers=headers)
        assert (head.status_code, head.headers["content-length"]) == (status, length)
        assert dict(head.headers) == dict(get.headers)
        assert head.content == b""

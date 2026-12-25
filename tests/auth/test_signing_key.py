"""The auth flow signs with a key that only exists once the service started."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy import text

from tempest_fastapi_sdk.auth import (
    UserAuthService,
    bind_jwt_secret,
    make_auth_router,
)
from tempest_fastapi_sdk.db import (
    AsyncDatabaseManager,
    BaseModel,
    make_service_secret_model,
)
from tempest_fastapi_sdk.settings import AuthSettings, JWTSettings
from tempest_fastapi_sdk.utils import DeferredJWTUtils
from tests.auth.service_world import _TestUser, _TestUserToken

REAL: str = "a-real-key-with-more-than-32-characters"
CREDENTIALS: dict[str, str] = {
    "email": "ana@example.com",
    "password": "Correct-Horse-9",
}

SigningKeyModel = make_service_secret_model(
    tablename="signing_key_secrets", class_name="SigningKeyModel"
)


class Replica:
    """One process of the service: its own app, manager and signing key."""

    def __init__(self, url: str, settings: JWTSettings) -> None:
        """Assemble the application without a key.

        Args:
            url (str): The database shared by the replicas.
            settings (JWTSettings): The JWT settings.
        """
        self.settings: JWTSettings = settings
        self.db: AsyncDatabaseManager = AsyncDatabaseManager(url)
        self.tokens: DeferredJWTUtils = DeferredJWTUtils(
            **settings.deferred_jwt_kwargs()
        )
        self.service: UserAuthService = UserAuthService(
            user_model=_TestUser,
            token_model=_TestUserToken,
            auth_settings=AuthSettings(AUTH_AUTO_ACTIVATE=True),
            jwt_settings=settings,
            jwt=self.tokens,
            db=self.db,
        )
        self.app: FastAPI = FastAPI(lifespan=self._lifespan)
        self.app.include_router(
            make_auth_router(self.service, session_factory=self.db.session_dependency)
        )

    @asynccontextmanager
    async def _lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        """Create the tables and bind the key before the first request.

        Args:
            app (FastAPI): The application.

        Yields:
            None: While the application serves.
        """
        async with self.db.lifespan():
            async with self.db.get_session_context() as session:
                connection = await session.connection()
                await connection.run_sync(
                    BaseModel.metadata.create_all,
                    tables=[
                        BaseModel.metadata.tables[model.__tablename__]
                        for model in (_TestUser, _TestUserToken, SigningKeyModel)
                    ],
                )
            await bind_jwt_secret(
                self.tokens, self.db, SigningKeyModel, settings=self.settings
            )
            yield

    def running(self) -> AbstractAsyncContextManager[object]:
        """Return the context in which the application is started.

        Returns:
            AbstractAsyncContextManager[object]: The lifespan context.
        """
        return self.app.router.lifespan_context(self.app)

    async def send(
        self, method: str, path: str, *, token: str | None = None, **body: str
    ) -> Response:
        """Send one request to the application.

        Args:
            method (str): HTTP method.
            path (str): Path.
            token (str | None): Bearer token.
            **body (str): JSON body fields.

        Returns:
            Response: What the application answered.
        """
        headers = {} if token is None else {"Authorization": f"Bearer {token}"}
        async with AsyncClient(
            transport=ASGITransport(app=self.app), base_url="http://test"
        ) as client:
            return await client.request(
                method, path, headers=headers, json=body or None
            )


@pytest.fixture
def url(tmp_path: Path) -> str:
    """Return the URL of a SQLite file of this test.

    Args:
        tmp_path (Path): The test's directory.

    Returns:
        str: The URL.
    """
    return f"sqlite+aiosqlite:///{tmp_path / 'auth.db'}"


async def test_two_replicas_accept_each_others_tokens(url: str) -> None:
    settings = JWTSettings(JWT_SECRET_SOURCE="database")
    first, second = Replica(url, settings), Replica(url, settings)
    async with first.running(), second.running():
        assert (await first.send("POST", "/auth/signup", **CREDENTIALS)).is_success
        login = await first.send("POST", "/auth/login", **CREDENTIALS)
        assert login.status_code == 200
        answer = await second.send(
            "GET", "/auth/me", token=login.json()["access_token"]
        )
        assert answer.status_code == 200
        assert answer.json()["email"] == CREDENTIALS["email"]


async def test_deleting_the_row_and_restarting_ends_the_old_tokens(url: str) -> None:
    settings = JWTSettings(JWT_SECRET_SOURCE="database")
    before = Replica(url, settings)
    async with before.running():
        await before.send("POST", "/auth/signup", **CREDENTIALS)
        login = await before.send("POST", "/auth/login", **CREDENTIALS)
        async with before.db.get_session_context() as session:
            await session.execute(
                text("DELETE FROM signing_key_secrets WHERE name = 'jwt'")
            )
    after = Replica(url, settings)
    async with after.running():
        old = await after.send("GET", "/auth/me", token=login.json()["access_token"])
        assert old.status_code == 401
        assert (await after.send("POST", "/auth/login", **CREDENTIALS)).is_success


async def test_no_token_before_the_key(url: str) -> None:
    replica = Replica(url, JWTSettings(JWT_SECRET_SOURCE="database"))
    with pytest.raises(RuntimeError, match="bind"):
        replica.tokens.encode({"sub": "1"})
    assert replica.tokens.decode_or_none("x") is None


async def test_env_source_does_not_touch_the_database() -> None:
    tokens = DeferredJWTUtils()
    db = AsyncDatabaseManager("sqlite+aiosqlite:////nonexistent/directory/x.db")
    await bind_jwt_secret(
        tokens, db, SigningKeyModel, settings=JWTSettings(JWT_SECRET=SecretStr(REAL))
    )
    assert tokens._signing_key() == REAL


async def test_real_key_wins_with_the_database_source() -> None:
    tokens = DeferredJWTUtils()
    db = AsyncDatabaseManager("sqlite+aiosqlite:////nonexistent/directory/x.db")
    settings = JWTSettings(JWT_SECRET_SOURCE="database", JWT_SECRET=SecretStr(REAL))
    await bind_jwt_secret(tokens, db, SigningKeyModel, settings=settings)
    assert tokens._signing_key() == REAL


async def test_asymmetric_algorithm_is_refused(url: str) -> None:
    settings = JWTSettings(JWT_SECRET_SOURCE="database", JWT_ALGORITHM="RS256")
    replica = Replica(url, settings)
    with pytest.raises(ValueError, match="RS256"):
        async with replica.running():
            pass
    assert not replica.tokens.is_bound


async def test_missing_table_stops_the_boot(url: str) -> None:
    tokens = DeferredJWTUtils()
    db = AsyncDatabaseManager(url)
    with pytest.raises(Exception, match="no such table"):
        await bind_jwt_secret(
            tokens,
            db,
            SigningKeyModel,
            settings=JWTSettings(JWT_SECRET_SOURCE="database"),
        )
    await db.disconnect()
    assert not tokens.is_bound


def test_service_without_a_deferred_instance_is_refused() -> None:
    with pytest.raises(ValueError, match="DeferredJWTUtils"):
        UserAuthService(
            user_model=_TestUser,
            token_model=_TestUserToken,
            auth_settings=AuthSettings(),
            jwt_settings=JWTSettings(JWT_SECRET_SOURCE="database"),
        )

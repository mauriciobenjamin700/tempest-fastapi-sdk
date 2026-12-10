"""A well-signed token whose ``sub`` is not a UUID answers 401, not 500 (#1004).

The bundled router's user loader called ``UUID(user_id)`` without guarding
the ``ValueError``, so ``GET /auth/me`` with a token signed by the right
secret but carrying ``sub="not-a-uuid"`` reached the generic handler as
``500 INTERNAL_SERVER_ERROR``. A token from another service sharing the
secret, or any subject the SDK did not mint, is an invalid credential.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel, register_exception_handlers
from tempest_fastapi_sdk.auth import UserAuthService, make_auth_router
from tempest_fastapi_sdk.db import BaseUserModel, make_user_token_model
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tempest_fastapi_sdk.utils.token_types import ACCESS_TOKEN_TYPE


class _SubjectUser(BaseUserModel):
    """User model for the malformed-subject tests."""

    __tablename__ = "malformed_subject_users"


_SubjectUserToken = make_user_token_model(
    user_table="malformed_subject_users",
    tablename="malformed_subject_user_tokens",
    class_name="_SubjectUserToken",
)


@pytest.fixture
async def client() -> AsyncIterator[tuple[AsyncClient, UserAuthService]]:
    """Yield a client over the bundled router and the service signing its tokens.

    Yields:
        tuple[AsyncClient, UserAuthService]: The HTTP client and the service.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    service = UserAuthService(
        user_model=_SubjectUser,
        token_model=_SubjectUserToken,  # type: ignore[arg-type]
        auth_settings=AuthSettings(_env_file=None, AUTH_AUTO_ACTIVATE=True),
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
    )

    async def sessions() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(make_auth_router(service, session_factory=sessions))
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as http:
        yield http, service
    await engine.dispose()


@pytest.mark.parametrize("subject", ["not-a-uuid", "", "1234"])
async def test_me_with_a_non_uuid_subject_is_unauthorized(
    client: tuple[AsyncClient, UserAuthService], subject: str
) -> None:
    """``GET /auth/me`` refuses the token with ``401`` and the bearer challenge."""
    http, service = client
    token = service.jwt.encode({"sub": subject, "typ": ACCESS_TOKEN_TYPE})
    response = await http.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401, response.text
    assert response.headers["WWW-Authenticate"].startswith("Bearer")

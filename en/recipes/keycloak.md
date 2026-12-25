# Keycloak (accounts, roles and attributes)

Your service's accounts live in Keycloak, and your service has to create them, change
their roles and trigger the password change. `KeycloakAdminClient` does it through
Keycloak's admin API.

Checking the caller's token is not here: that is [`OIDCTokenVerifier`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/oauth.md) or
[`IntrospectionAuth`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/introspection-auth.md).

!!! info "No extra needed"
    The client only uses `httpx`, which comes with the base install. It lives in
    [`tempest-integrations`](https://mauriciobenjamin700.github.io/tempest-integrations/en/),
    which the SDK installs and re-exports. Outside FastAPI, import it from
    `tempest_integrations.identity.keycloak`.

## The whole example

One route creates the Keycloak account and the database row. If the database refuses the
row, the account is deleted. Copy it to `main.py`:

```python
from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, status
from pydantic import EmailStr, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    BaseSchema,
    register_exception_handlers,
)
from tempest_fastapi_sdk.integrations.identity.keycloak import (
    KeycloakAdminClient,
    KeycloakNewUser,
)


class Settings(BaseSettings):
    """Address and credential of the realm, read from KEYCLOAK_*."""

    model_config = SettingsConfigDict(env_prefix="KEYCLOAK_")

    base_url: str = "https://auth.example.com"
    realm: str = "shop"
    client_id: str = "shop-api"
    client_secret: SecretStr = SecretStr("change-me")


class ProducerModel(BaseModel):
    """The local row of the account: the id is Keycloak's."""

    __tablename__ = "producers"

    cpf: Mapped[str] = mapped_column(String(11), unique=True)


class ProducerCreateSchema(BaseSchema):
    """What the route receives."""

    username: str
    email: EmailStr
    password: SecretStr
    cpf: str


class ProducerResponseSchema(BaseSchema):
    """What the route returns."""

    id: UUID
    cpf: str


async def keycloak_admin() -> AsyncIterator[KeycloakAdminClient]:
    """Open one client per process and close it on shutdown."""
    settings: Settings = Settings()
    admin: KeycloakAdminClient = KeycloakAdminClient(
        base_url=settings.base_url,
        realm=settings.realm,
        client_id=settings.client_id,
        client_secret=settings.client_secret,
    )
    try:
        yield admin
    finally:
        await admin.aclose()


db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")

Admin = Annotated[KeycloakAdminClient, Depends(keycloak_admin, scope="lifespan")]
Session = Annotated[AsyncSession, Depends(db.session_dependency)]


async def create_tables() -> AsyncIterator[None]:
    """Create the tables. In production, use a migration."""
    await db.create_tables()
    yield


app: FastAPI = FastAPI(
    dependencies=[
        db.lifespan_dependency,
        Depends(create_tables, scope="lifespan"),
    ]
)
register_exception_handlers(app)


@app.post("/producers", status_code=status.HTTP_201_CREATED)
async def create_producer(
    payload: ProducerCreateSchema, admin: Admin, session: Session
) -> ProducerResponseSchema:
    """Create the Keycloak account and the database row, or neither."""
    new_user: KeycloakNewUser = KeycloakNewUser(
        username=payload.username,
        email=payload.email,
        password=payload.password,
        temporary_password=True,
    )
    async with admin.provisioned_user(new_user, roles=["producer"]) as user_id:
        producer: ProducerModel = ProducerModel(id=UUID(user_id), cpf=payload.cpf)
        session.add(producer)
        await session.commit()
    return ProducerResponseSchema.model_validate(producer)
```

What is going on:

- `keycloak_admin` is a [lifespan dependency](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/lifespan-dependencies.md): one client per
  process, because it holds the admin token and the connections.
- **Calling `aclose()` on shutdown is the app's job.** It waits for account deletions still
  running and closes the connections. `async with KeycloakAdminClient(...)` does the same.
- `provisioned_user` creates the account, grants the roles and hands you the id. Any
  exception inside the block deletes the account, a cancellation included.
- `register_exception_handlers` answers Keycloak's errors with `status` and `code`.

!!! danger "Commit inside the block"
    The block does not cover what runs after it. A `session.commit()` written after the
    `async with`, or at the end of the request, can fail with the account already created: it
    stays in Keycloak with no row in your database.

## What to turn on in Keycloak

In the `shop-api` client, inside the realm:

1. **Client authentication** and **Service accounts roles** on.
2. Under *Service accounts roles*, the `manage-users` role of the `realm-management` client.
3. Under *Client scopes*, the `kc-admin-api` scope.

!!! warning "`kc-admin-api` is required since Keycloak 26.8.2"
    Without that client scope on the service account, the admin API answers `401` to a valid
    token, and your route answers `502 KEYCLOAK_AUTH_ERROR`. It is in the
    [upgrading guide](https://www.keycloak.org/docs/26.8.4/upgrading/).

    *Default* scope: nothing else to do. *Optional* scope: pass
    `scope=KEYCLOAK_ADMIN_SCOPE` to the client. On a Keycloak that does not have the scope,
    leave it out: the token request is refused.

## Test without a Keycloak

`FakeKeycloakServer` is a realm in memory, and `server.client()` returns the **real** client
wired to it. Save this next to `main.py`, as `test_producers.py`:

```python
from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi.testclient import TestClient

from main import app, keycloak_admin
from tempest_fastapi_sdk.integrations.identity.keycloak import KeycloakAdminClient
from tempest_fastapi_sdk.testing.fakes import FakeKeycloakServer

ANA: dict[str, str] = {
    "username": "ana",
    "email": "ana@example.com",
    "password": "first-password",
    "cpf": "11111111111",
}


@pytest.fixture
def server() -> Iterator[FakeKeycloakServer]:
    """Replace Keycloak with a realm in memory that has the role the route grants."""
    server: FakeKeycloakServer = FakeKeycloakServer(roles=["producer"])

    async def fake_admin() -> AsyncIterator[KeycloakAdminClient]:
        async with server.client() as admin:
            yield admin

    app.dependency_overrides[keycloak_admin] = fake_admin
    yield server
    app.dependency_overrides.clear()


def test_a_refused_row_leaves_no_account(server: FakeKeycloakServer) -> None:
    """Bia's INSERT fails, and the account created for it is deleted."""
    bia: dict[str, str] = {**ANA, "username": "bia", "email": "bia@example.com"}
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.post("/producers", json=ANA).status_code == 201
        assert client.post("/producers", json=bia).status_code == 500
    assert [user["username"] for user in server.users.values()] == ["ana"]


def test_a_taken_username_answers_409(server: FakeKeycloakServer) -> None:
    """Keycloak's refusal arrives with its own status and code."""
    with TestClient(app) as client:
        client.post("/producers", json=ANA)
        response = client.post("/producers", json={**ANA, "cpf": "22222222222"})
    assert response.status_code == 409
    assert response.json()["code"] == "KEYCLOAK_CONFLICT"
```

`server.fail_next("POST", "/users", 403)` fails the next matching request, with a status or an
`httpx` exception. `server.emails` holds the e-mails asked for.

## Change the roles

```python
import asyncio

from tempest_fastapi_sdk.integrations.identity.keycloak import KeycloakNewUser
from tempest_fastapi_sdk.testing.fakes import FakeKeycloakServer

MANAGED: tuple[str, ...] = ("buyer", "producer")


async def main() -> None:
    """Move a person from buyer to producer."""
    server: FakeKeycloakServer = FakeKeycloakServer(roles=[*MANAGED, "auditor"])
    async with server.client() as admin:
        user_id: str = await admin.create_user(KeycloakNewUser(username="ana"))
        server.assign_role(user_id, "auditor")
        server.assign_role(user_id, "buyer")

        changes = await admin.sync_realm_roles(
            user_id, desired=["producer"], managed=MANAGED
        )
        print(changes.granted, changes.revoked)  # ('producer',) ('buyer',)
        print(server.roles_of(user_id))  # ['auditor', 'producer']


asyncio.run(main())
```

`managed` is everything this call may touch. `auditor` is outside it, so it stays as it was.
New roles go in before the old ones go out: if something fails halfway, calling again finishes
the job.

A role in `desired` and outside `managed` is a `ValueError`, with no request.

## Change attributes

Keycloak's `PUT` replaces the whole account. `merge_attributes` reads the account, changes only
what you passed and sends the rest back as it was.

```python
import asyncio

from tempest_fastapi_sdk.integrations.identity.keycloak import (
    KeycloakAttributesIgnoredError,
    KeycloakNewUser,
)
from tempest_fastapi_sdk.testing.fakes import FakeKeycloakServer


async def main() -> None:
    """Change a declared attribute and try one the realm does not know."""
    server: FakeKeycloakServer = FakeKeycloakServer(
        declared_attributes=["permissions", "tenant"]
    )
    async with server.client() as admin:
        user_id: str = await admin.create_user(
            KeycloakNewUser(username="ana", attributes={"tenant": "t1"})
        )
        user = await admin.merge_attributes(user_id, {"permissions": ["read"]})
        print(user.attributes)  # {'tenant': ['t1'], 'permissions': ['read']}

        try:
            await admin.merge_attributes(user_id, {"phone": "86 9999"})
        except KeycloakAttributesIgnoredError as error:
            print(error.attributes)  # ('phone',)


asyncio.run(main())
```

An empty list removes the attribute.

!!! warning "Keycloak drops an undeclared attribute and answers success"
    In a new realm, only an attribute declared in *Realm settings, User profile* gets in. The
    server drops the rest with a `204`. The client reads the account after writing and raises
    `KeycloakAttributesIgnoredError` with the names; in `create_user`, it also deletes the
    account that was born incomplete.

    Declare the attribute, or set *Unmanaged Attributes* to *Only administrators can write*.

## Send the password change

```python
import asyncio

from tempest_fastapi_sdk.integrations.identity.keycloak import KeycloakNewUser
from tempest_fastapi_sdk.testing.fakes import FakeKeycloakServer


async def main() -> None:
    """Ask Keycloak for the e-mail with the password-change link."""
    server: FakeKeycloakServer = FakeKeycloakServer()
    async with server.client() as admin:
        user_id: str = await admin.create_user(
            KeycloakNewUser(username="ana", email="ana@example.com")
        )
        await admin.send_required_actions(
            user_id, ["UPDATE_PASSWORD"], lifespan_seconds=3600
        )
    print(server.emails[0].actions)  # ('UPDATE_PASSWORD',)


asyncio.run(main())
```

Keycloak sends it, through the realm's mail server.

## The errors

Each error reaches the route as the SDK's exception. An `except` with the name in either column
catches the same thing.

| Client | SDK exception | Status | `code` |
| --- | --- | --- | --- |
| `KeycloakError` | `KeycloakException` | 502 | `KEYCLOAK_ERROR` |
| `KeycloakUnavailableError` | `KeycloakUnavailableException` | 503 | `KEYCLOAK_UNAVAILABLE` |
| `KeycloakAuthError` | `KeycloakAuthException` | 502 | `KEYCLOAK_AUTH_ERROR` |
| `KeycloakRefusedError` | `KeycloakRefusedException` | Keycloak's | `KEYCLOAK_REQUEST_REFUSED` |
| `KeycloakNotFoundError` | `KeycloakNotFoundException` | 404 | `KEYCLOAK_NOT_FOUND` |
| `KeycloakConflictError` | `KeycloakConflictException` | 409 | `KEYCLOAK_CONFLICT` |
| `KeycloakAttributesIgnoredError` | `KeycloakAttributesIgnoredException` | 502 | `KEYCLOAK_ATTRIBUTES_IGNORED` |

`KeycloakError` is the base of them all, and `KeycloakRefusedError`, of `NotFound` and `Conflict`.
The SDK's exceptions are in `tempest_fastapi_sdk.exceptions`, in the same hierarchy.

- `detail` is Keycloak's message. With the [message catalog](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-flow/i18n.md) it becomes a translated
  text; in `KEYCLOAK_REQUEST_REFUSED` Keycloak's message stays inside it, because it is what says,
  for example, which password rule failed.
- `details["status"]` is what Keycloak answered. `KEYCLOAK_AUTH_ERROR` goes out as `502`, not
  `401`, so your user's app does not think **its** session expired.
- `details["maybe_applied"]` equal to `true` says the write may have counted: its answer was lost.
  The client does not repeat that write. Check with `find_user_by_username` before trying again.

!!! tip "Set an alert on the `CRITICAL` log"
    If deleting the account fails, a `CRITICAL` with its id comes out on the
    `tempest_integrations.identity.keycloak.client` logger, and the error raised is still the
    original one.

## Recap

- Give the service account the `manage-users` role and, since Keycloak 26.8.2, the
  `kc-admin-api` client scope.
- One client per process, with `aclose()` on shutdown.
- `provisioned_user` with the commit **inside** the block.
- Declare in the realm the attributes the service writes.
- `maybe_applied`: check before repeating.

Reference: [`integrations.identity.keycloak`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/integrations-identity-keycloak/).

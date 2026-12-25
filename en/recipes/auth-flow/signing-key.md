# Signing key in the database: `JWT_SECRET_SOURCE`

Use to ship the service without `JWT_SECRET` in the environment: it generates the key on the first boot, stores it in the database and uses the same one in every replica.

Part of the recipe [Bundled auth flow (signup / activate / login / reset)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-flow.md).

## Before you choose it

!!! warning "The key is plain text in the database"
    Whoever reads the `service_secrets` table can sign a token for any user. So
    can whoever reads a **backup** or a dump of the database. Encrypting the
    column would take another key, which would need a place of its own.

    Do you have a secret manager, or a `.env` only the server reads? Keep
    `JWT_SECRET` in the environment, which is the default.

| `JWT_SECRET_SOURCE` | Where the key comes from |
| --- | --- |
| `env` (default) | `JWT_SECRET`. In production the placeholder is refused. |
| `database` | `JWT_SECRET`, if you set a real one. Otherwise the `jwt` row of the table, generated on the first boot. |

## The complete example

```python
# app.py
from fastapi import Depends, FastAPI
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, register_exception_handlers
from tempest_fastapi_sdk.auth import (
    UserAuthService,
    bind_jwt_secret,
    make_auth_router,
)
from tempest_fastapi_sdk.db import (
    BaseServiceSecretModel,
    BaseUserModel,
    make_user_token_model,
)
from tempest_fastapi_sdk.settings import (
    AuthSettings,
    BaseAppSettings,
    DatabaseSettings,
    JWTSettings,
)
from tempest_fastapi_sdk.utils import DeferredJWTUtils


class Settings(DatabaseSettings, JWTSettings, AuthSettings, BaseAppSettings):
    pass


class UserModel(BaseUserModel):
    __tablename__ = "users"

    name: Mapped[str | None] = mapped_column(default=None)


class ServiceSecretModel(BaseServiceSecretModel):
    __tablename__ = "service_secrets"


UserTokenModel = make_user_token_model(user_table="users")

settings: Settings = Settings(JWT_SECRET_SOURCE="database", AUTH_AUTO_ACTIVATE=True)
db: AsyncDatabaseManager = AsyncDatabaseManager(settings.DATABASE_URL)
tokens: DeferredJWTUtils = DeferredJWTUtils(**settings.deferred_jwt_kwargs())

auth_service: UserAuthService = UserAuthService(
    db=db,
    user_model=UserModel,
    token_model=UserTokenModel,
    auth_settings=settings,
    jwt_settings=settings,
    jwt=tokens,
)


async def load_signing_key() -> None:
    """Create the tables and hand over the key before the first request."""
    await db.create_tables()
    await bind_jwt_secret(tokens, db, ServiceSecretModel, settings=settings)


app: FastAPI = FastAPI(
    dependencies=[
        db.lifespan_dependency,
        Depends(load_signing_key, scope="lifespan"),
    ],
)
register_exception_handlers(app)
app.include_router(
    make_auth_router(auth_service, session_factory=db.session_dependency)
)
```

```bash
uv add "tempest-fastapi-sdk[auth]"
uv run fastapi dev app.py
```

What changes from the [minimum setup](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-flow/setup.md):

- `tokens` is a `DeferredJWTUtils`: a `JWTUtils` with no key yet. The router
  already captures it while the application is assembled.
- `bind_jwt_secret` runs at startup, with the database open, and hands over the
  key.
- Without a key the application **does not start**. Before `bind`, no token is
  issued or accepted.

!!! tip "In your project, the table comes from a migration"
    `db.create_tables()` is there so the example runs on its own. In a project,
    declare `ServiceSecretModel` in `src/db/models/service_secret.py`, import it in
    `src/db/models/__init__.py` and generate the migration:

    ```bash
    uv run tempest db revision -m "service_secrets"
    uv run tempest db upgrade
    ```

    The dependency that calls `bind_jwt_secret` comes **after** the one that
    migrates and after `db.lifespan_dependency` in the `dependencies` list.

## Several replicas on the first boot

Start as many as you like at the same time. The secret's name is unique in the
table, so only one of them can insert. The others read its row, and all of them
end up with the same key.

## Rotate the key

Rotate it when the key or a backup leaks.

1. Stop **every** replica.
2. Delete the row:

    ```sql
    DELETE FROM service_secrets WHERE name = 'jwt';
    ```

3. Start the service again. The first boot generates another key.

Every token issued before stops being valid (`401`), and each user logs in again.

!!! warning "A replica that did not restart keeps the old key"
    The key is read only at startup. A replica left running accepts the old
    tokens, forged ones included, and refuses the new ones.

!!! info "A refresh token stored in the database survives"
    With `refresh_token_model`, the refresh token is not a JWT: it stays valid
    after the change. If the key leaked, revoke the sessions too.

## What it refuses

Startup stops, and the message gives the reason without the value, when:

- the row holds a placeholder or fewer than 32 characters;
- the row has `is_active = false`;
- the row could not be written;
- `JWT_ALGORITHM` is not `HS256`, `HS384` or `HS512`: `RS256` needs a key pair,
  which you set in `JWT_SECRET`.

`JWT_SECRET` stops holding the placeholder: with `database` and no real key,
`settings.JWT_SECRET` is empty and `settings.jwt_kwargs()` raises `ValueError`.
No other part of the code signs with a public value.

!!! note "The admin panel needs its own key"
    `make_admin_router(secret_key=...)` takes the key while the application is
    assembled, before the database. Give it a variable of its own, with 32
    characters or more. An empty `settings.JWT_SECRET` is refused with a
    `ValueError`.

## Where the key does not show

The row's `repr`, `to_dict()`, the admin panel, the audit trail and the SQL
printed by `DATABASE_ECHO=true` show `**********`.

!!! warning "`DEBUG` on the SQLAlchemy logger shows the row it read"
    `logging.getLogger("sqlalchemy.engine")` at `DEBUG` prints every row a query
    returns, key included. Do not use that level in production.

## Another secret generated on the first boot

`resolve_service_secret` is the piece underneath, for a secret that is not the
JWT's:

```python
from pydantic import SecretStr

from tempest_fastapi_sdk.db import resolve_service_secret

from app import ServiceSecretModel, db


async def load_link_key() -> SecretStr:
    """Return the key that signs the download links."""
    return await resolve_service_secret(db, ServiceSecretModel, name="links")
```

Pass the value from the environment in `configured=`: it wins, unless it is a
placeholder.

## Recap

- `JWT_SECRET_SOURCE=database` makes `JWT_SECRET` optional in production.
- `DeferredJWTUtils` while assembling, `bind_jwt_secret` at startup.
- A real `JWT_SECRET` in the environment always beats the row.
- The key is plain text in the database and in its backups.
- To rotate: stop everything, delete the row, start again.

Reference: [`bind_jwt_secret`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/admin-data-api/auth/#tempest_fastapi_sdk.auth.signing_key.bind_jwt_secret) and [`resolve_service_secret`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/admin-data-api/db/#tempest_fastapi_sdk.db.service_secret.resolve_service_secret).

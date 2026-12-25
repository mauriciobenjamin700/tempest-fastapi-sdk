# Testing: app, login and fakes

Index: [Testing](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/testing.md).

## Run the app in a test with its lifespan — `conftest.py`

Use it when the test calls an HTTP route: this `conftest.py` pins the
environment, points the database at a temporary file and opens the lifespan,
which migrates and connects the database before the first request.

```python
# tests/conftest.py
"""Suite fixtures: pinned environment, database in a temporary file, lifespan running."""

import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

TEST_DATABASE_DIRECTORY: Path = Path(
    tempfile.mkdtemp(prefix=f"tests-{os.environ.get('PYTEST_XDIST_WORKER', 'main')}-")
)
"""One directory per process: each pytest-xdist worker migrates its own database."""

TEST_ENVIRONMENT: dict[str, str] = {
    "ENV": "test",
    "DATABASE_URL": f"sqlite+aiosqlite:///{TEST_DATABASE_DIRECTORY / 'test.db'}",
    "AUTH_AUTO_ACTIVATE": "true",
}
"""The suite's environment. Pinned before the app import, which reads the settings on load."""

os.environ.update(TEST_ENVIRONMENT)

import pytest_asyncio  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from src.api.app import create_app  # noqa: E402


@pytest_asyncio.fixture
async def app() -> AsyncIterator[FastAPI]:
    """Build the app and run its lifespan: startup migration, database connected.

    A fresh app per test, so a ``dependency_overrides`` entry does not leak
    into the next test.

    Yields:
        FastAPI: The app with its lifespan open; closed on teardown.
    """
    application: FastAPI = create_app()
    async with application.router.lifespan_context(application):
        yield application


@pytest_asyncio.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """HTTP client that talks to the app over ASGI, no network.

    Args:
        app (FastAPI): The app with its lifespan already open.

    Yields:
        AsyncClient: The client, with a fixed ``base_url``.
    """
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as http:
        yield http


@pytest_asyncio.fixture
async def auth_headers(client: AsyncClient) -> dict[str, str]:
    """Sign a user up, log in and return the ``Authorization`` header.

    Args:
        client (AsyncClient): The app's client.

    Returns:
        dict[str, str]: ``{"Authorization": "Bearer <access_token>"}``.
    """
    credentials: dict[str, str] = {
        "email": f"{uuid4().hex}@example.com",
        "password": "strong-pass-12-chars",
    }
    await client.post("/auth/signup", json=credentials)
    login = await client.post("/auth/login", json=credentials)
    return {"Authorization": f"Bearer {login.json()['access_token']}"}
```

| Piece | Why |
| --- | --- |
| `os.environ.update(...)` before the imports | The `src/core/settings.py` that `tempest new` writes builds the settings when imported, and the `AsyncDatabaseManager` is created with the `DATABASE_URL` of that moment. A variable set later never reaches the app. |
| SQLite in a **file**, not `:memory:` | The lifespan migration opens its own connection. With `:memory:` it creates the tables in a database that vanishes, and the first request fails with `sqlite3.OperationalError: no such table: users` (measured). |
| One directory per `PYTEST_XDIST_WORKER` | Each `tempest test` worker migrates its own file, and the suite never touches the project's `app.db`. |
| `application.router.lifespan_context(application)` | Runs the app's lifespan without a server. `ASGITransport` alone does not (next section). |
| `AUTH_AUTO_ACTIVATE=true` | Without it the account starts inactive and login answers `401` `invalid email or password` (measured). |
| email from `uuid4()` | The database is one per process, not one per test: a fixed email gets `409` on the second signup. |

### `ASGITransport` alone does not run the lifespan

Use this section to understand the error of building only the client.
`AsyncClient(transport=ASGITransport(app=app))` without `lifespan_context`
never enters the lifespan: the migration does not run and the database stays
empty. Measured on 2026-11-27 (httpx 0.28.1, FastAPI 0.165.0, Starlette
1.10.0), against the `tempest new --extras auth` app, with a spy on
`lifespan_context`:

| Shape | Lifespan entered? | `POST /auth/signup` |
| --- | --- | --- |
| `ASGITransport` alone | no | `500` with `code` `INTERNAL_SERVER_ERROR`; the `sqlite3.OperationalError: no such table: users` goes to the log |
| `lifespan_context` + `ASGITransport` | yes | `201` |

The error becomes a `500` response, not an exception out of `client.post`:
since #955 `register_exception_handlers` answers the envelope and does not
re-raise (measured on 2026-12-05 with the `tempest new` app and a route that
queries `users` without the lifespan). For the test to raise the cause out of
`client.post`, register with
`register_exception_handlers(app, reraise_server_exceptions=True)` —
`ASGITransport` passes on an exception that escapes the app.

!!! info "What about `asgi-lifespan`?"
    The `LifespanManager` from the `asgi-lifespan` package also opens the
    lifespan, but it is not an SDK dependency. `lifespan_context` ships with
    FastAPI, which you already have.

## Test signup, login and `/me`

Use it when the service mounts `make_auth_router`: the test signs up, logs in
and calls the protected route with the token.

The example app is the `tempest new --extras auth` one with auth mounted as in
the [auth recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-flow.md): a `UserTokenModel` built by
`make_user_token_model(user_table=USER_TABLE_NAME)` (with its migration
generated), `AuthSettings` in `Settings`, the `UserAuthService` below and, in
`create_app()`,
`app.include_router(make_auth_router(auth_service, session_factory=db.session_dependency))`.

```python
# src/api/dependencies/auth.py
"""Service auth: the ``UserAuthService`` and the logged-in user dependency."""

from tempest_fastapi_sdk.api import make_token_dependency
from tempest_fastapi_sdk.auth import UserAuthService

from src.core import settings
from src.db.models import UserModel, UserTokenModel

from .resources import db

require_token = make_token_dependency(
    settings.TOKEN_SECRET.get_secret_value(),
    allow_unauthenticated=settings.ENV != "production",
)

auth_service: UserAuthService = UserAuthService(
    db=db,
    user_model=UserModel,
    token_model=UserTokenModel,
    auth_settings=settings,
    jwt_settings=settings,
    email=None,
)
"""Signup, login and tokens; ``make_auth_router`` mounts the routes on top of it."""

get_current_user = auth_service.current_user_dependency()
"""``Depends(get_current_user)`` requires ``Authorization: Bearer <access_token>``."""

__all__: list[str] = ["auth_service", "get_current_user", "require_token"]
```

The test:

```python
# tests/integration/test_auth.py
from uuid import uuid4

from httpx import AsyncClient


async def test_signup_login_and_me(client: AsyncClient) -> None:
    """Scenario: new account, login with its password, ``/auth/me`` with the token.

    Expected: ``201`` on signup, ``200`` on login and the same email on ``/me``.
    """
    email: str = f"{uuid4().hex}@example.com"
    credentials: dict[str, str] = {"email": email, "password": "strong-pass-12-chars"}

    signup = await client.post("/auth/signup", json=credentials)
    assert signup.status_code == 201, signup.text

    login = await client.post("/auth/login", json=credentials)
    assert login.status_code == 200, login.text
    access_token: str = login.json()["access_token"]

    me = await client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert me.status_code == 200, me.text
    assert me.json()["email"] == email


async def test_me_without_token_is_401(client: AsyncClient) -> None:
    """Scenario: ``/auth/me`` with no ``Authorization`` header.

    Expected: ``401``.
    """
    response = await client.get("/auth/me")
    assert response.status_code == 401, response.text
```

A route of yours protected by `Depends(get_current_user)` is tested the same
way: the `auth_headers` fixture in `conftest.py` already returns the header,
and the next section uses it.

## Swap the LLM for a fake in a route

Use it when the route calls `chat_structured` or `generate_structured`:
[`FakeStructuredBackend`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/fakes.md#structured-output-fakestructuredbackend)
comes in through `dependency_overrides` and returns the instance the test
chose, with no model and no network.

The route receives the generator through `Depends` and never builds it
inline — that is what lets the test swap it:

```python
# src/api/dependencies/genai.py
"""The service's LLM generator, handed out through ``Depends``."""

from tempest_fastapi_sdk.genai import OllamaGenerator

generator: OllamaGenerator = OllamaGenerator(model="gpt-oss:20b")
"""One generator per process; the test swaps ``get_generator``, not this object."""


def get_generator() -> OllamaGenerator:
    """Return the process-wide generator.

    Returns:
        OllamaGenerator: The shared generator.
    """
    return generator
```

```python
# src/api/routers/extraction.py
"""``POST /api/invoices/extract`` — the model reads the invoice and returns its fields."""

from fastapi import Depends
from pydantic import BaseModel
from tempest_fastapi_sdk import TempestAPIRouter
from tempest_fastapi_sdk.genai import OllamaGenerator

from src.api.dependencies.auth import get_current_user
from src.api.dependencies.genai import get_generator
from src.db.models import UserModel


class InvoiceSchema(BaseModel):
    """The fields the model fills."""

    number: str
    total_cents: int


class DocumentSchema(BaseModel):
    """The invoice text the client sends."""

    text: str


router: TempestAPIRouter = TempestAPIRouter(prefix="/invoices", tags=["invoices"])


@router.post("/extract")
async def extract_invoice(
    payload: DocumentSchema,
    user: UserModel = Depends(get_current_user),
    generator: OllamaGenerator = Depends(get_generator),
) -> InvoiceSchema:
    """Extract the number and the total of an invoice.

    Args:
        payload (DocumentSchema): The invoice text.
        user (UserModel): The caller; the route requires login.
        generator (OllamaGenerator): The generator, swappable via ``dependency_overrides``.

    Returns:
        InvoiceSchema: The fields the model filled.
    """
    return await generator.chat_structured(
        [
            {"role": "system", "content": "Extract the number and the total of the invoice."},
            {"role": "user", "content": payload.text},
        ],
        InvoiceSchema,
        think="low",
    )
```

The test queues the reply, swaps the dependency and checks what the route
sent to the model:

```python
# tests/integration/test_extraction.py
from fastapi import FastAPI
from httpx import AsyncClient
from tempest_fastapi_sdk.testing.fakes import FakeStructuredBackend

from src.api.dependencies.genai import get_generator
from src.api.routers.extraction import InvoiceSchema


async def test_extract_returns_what_the_model_filled(
    app: FastAPI,
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    """Scenario: the extraction route with the generator swapped for the fake.

    Expected: the response JSON is the queued instance, and the fake
    recorded the document and the ``think`` the route sent.
    """
    fake: FakeStructuredBackend = FakeStructuredBackend()
    fake.queue(InvoiceSchema(number="42", total_cents=1990))
    app.dependency_overrides[get_generator] = lambda: fake

    response = await client.post(
        "/api/invoices/extract",
        json={"text": "Invoice 42, total $19.90"},
        headers=auth_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"number": "42", "total_cents": 1990}
    assert fake.prompts == ["Invoice 42, total $19.90"]
    assert fake.requests[0].schema is InvoiceSchema
    assert fake.requests[0].think == "low"
```

The `conftest.py` and the two test files above ran together in a
`tempest new --extras auth` project with these pieces, on 2026-11-27:
`3 passed` serially and with `-n 2`, both under `-W error`.

## Check a route's error envelope

Use it when the route raises an `AppException`: the test uses the `client`
from `conftest.py` and checks the envelope's `code`.

```python
# tests/api/test_users.py
from httpx import AsyncClient


class TestUsersAPI:
    async def test_get_user_not_found(self, client: AsyncClient) -> None:
        response = await client.get(
            "/api/users/00000000-0000-0000-0000-000000000000",
        )
        assert response.status_code == 404
        body = response.json()
        # SDK envelope is always {detail, code, details}. The `code` value
        # is set by your project's UserNotFoundError subclass — use whichever
        # constant your project chose (see Tutorial §5).
        assert "code" in body
```

!!! note "About the `code` field on the error envelope"
    The SDK serializes every `AppException` as `{detail, code, details}`. The exact `code` value depends on the domain subclass **your project** defines — `UserNotFoundError(NotFoundException, code="USER_NOT_FOUND")` is just a tutorial convention. See tutorial §5 to create your own subclasses.

## Check the documentation against the routes

Use it when the docs name routes, or when the OpenAPI text lives in `api/docs/`: both
go stale without anyone noticing. Two asserts read the app and the packages:

```python
# tests/unit/architecture/test_api_docs.py
from pathlib import Path

from tempest_fastapi_sdk.testing import (
    assert_documented_routes,
    assert_endpoint_docs,
)

from src.api import docs, routers
from src.api.app import create_app

ROOT: Path = Path(__file__).resolve().parents[3]
"""The project root, where the documentation files live."""


def test_every_route_in_the_docs_exists() -> None:
    """Cenário: every ``METHOD /path`` of the README and ``docs/``.

    Esperado: the app serves them all.
    """
    files = [ROOT / "README.md", *ROOT.glob("docs/**/*.md")]
    assert_documented_routes(create_app(), files, allow=["GET /admin/*"])


def test_every_handler_has_a_doc() -> None:
    """Cenário: the handlers of ``src.api.routers``.

    Esperado: each one has its ``EndpointDoc``, and none is left over.
    """
    assert_endpoint_docs(routers, docs)
```

In a `tempest new` project whose `docs/api.md` names `GET /orders/{id}`, a route that
does not exist, the first test fails like this:

```text
AssertionError: 1 documented route(s) the app does not serve:
docs/api.md:8: GET /orders/{id}
```

**`assert_documented_routes(app, files, allow=...)`** looks each `METHOD /path` up in
`app.openapi()`: loose, in backticks or in the cells of a table. `{id}` matches a
parameter of any name, and so do `<id>`, `:id`, a number and a UUID. A page outside
the schema (`include_in_schema=False`) goes into `allow`, with `*` as a wildcard. When
a similar route exists, the message names it: `POST /users/login (did you mean POST
/api/users/login?)`.

**`assert_endpoint_docs(routers, docs)`** pairs the handler `create_order` with the
constant `CREATE_ORDER`, in any module of the docs package. It reports the handler
without a constant, the constant without a handler, and the route that spreads another
one's doc. [`RTR006`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/cli/lint-layers.md) only reads the decorator.

!!! check "A test that read nothing fails"
    A glob that matches no file, docs without a single route and a routers package
    without handlers raise `AssertionError`: passing there would prove nothing.

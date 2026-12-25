# Testes: app, login e fakes

Índice: [Testes](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/testing.md).

## Subir o app no teste com o lifespan — `conftest.py`

Use quando o teste chama rota HTTP: este `conftest.py` fixa o ambiente, aponta
o banco para um arquivo temporário e abre o lifespan, que migra e conecta o
banco antes do primeiro request.

```python
# tests/conftest.py
"""Fixtures da suíte: ambiente fixo, banco em arquivo temporário, lifespan rodando."""

import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

TEST_DATABASE_DIRECTORY: Path = Path(
    tempfile.mkdtemp(prefix=f"tests-{os.environ.get('PYTEST_XDIST_WORKER', 'main')}-")
)
"""Um diretório por processo: cada worker do pytest-xdist migra o próprio banco."""

TEST_ENVIRONMENT: dict[str, str] = {
    "ENV": "test",
    "DATABASE_URL": f"sqlite+aiosqlite:///{TEST_DATABASE_DIRECTORY / 'test.db'}",
    "AUTH_AUTO_ACTIVATE": "true",
}
"""O ambiente da suíte. Fixado antes do import do app, que lê as settings ao carregar."""

os.environ.update(TEST_ENVIRONMENT)

import pytest_asyncio  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from src.api.app import create_app  # noqa: E402


@pytest_asyncio.fixture
async def app() -> AsyncIterator[FastAPI]:
    """Monta o app e roda o lifespan dele: migração no startup, banco conectado.

    Um app novo por teste, então um ``dependency_overrides`` não vaza para o
    teste seguinte.

    Yields:
        FastAPI: O app com o lifespan aberto; fecha no teardown.
    """
    application: FastAPI = create_app()
    async with application.router.lifespan_context(application):
        yield application


@pytest_asyncio.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Cliente HTTP que fala com o app pela interface ASGI, sem rede.

    Args:
        app (FastAPI): O app com o lifespan já aberto.

    Yields:
        AsyncClient: O cliente, com ``base_url`` fixo.
    """
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as http:
        yield http


@pytest_asyncio.fixture
async def auth_headers(client: AsyncClient) -> dict[str, str]:
    """Cadastra um usuário, faz login e devolve o header ``Authorization``.

    Args:
        client (AsyncClient): O cliente do app.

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

| Peça | Por quê |
| --- | --- |
| `os.environ.update(...)` antes dos imports | O `src/core/settings.py` do `tempest new` monta as settings ao ser importado, e o `AsyncDatabaseManager` nasce com o `DATABASE_URL` daquele instante. Variável fixada depois não chega ao app. |
| SQLite em **arquivo**, não `:memory:` | A migração do lifespan abre a própria conexão. Com `:memory:` ela cria as tabelas num banco que some, e o primeiro request falha com `sqlite3.OperationalError: no such table: users` (medido). |
| Um diretório por `PYTEST_XDIST_WORKER` | Cada worker do `tempest test` migra o próprio arquivo, e a suíte não toca o `app.db` do projeto. |
| `application.router.lifespan_context(application)` | Roda o lifespan do app sem servidor. O `ASGITransport` sozinho não roda (próxima seção). |
| `AUTH_AUTO_ACTIVATE=true` | Sem ele a conta nasce inativa e o login responde `401` `invalid email or password` (medido). |
| e-mail com `uuid4()` | O banco é um por processo, não um por teste: e-mail fixo dá `409` no segundo cadastro. |

### `ASGITransport` sozinho não roda o lifespan

Use esta seção para entender o erro de quem monta só o cliente.
`AsyncClient(transport=ASGITransport(app=app))` sem o `lifespan_context` não
entra no lifespan: a migração não roda e o banco fica vazio. Medido em
2026-11-27 (httpx 0.28.1, FastAPI 0.165.0, Starlette 1.10.0), contra o app do
`tempest new --extras auth`, com um espião no `lifespan_context`:

| Forma | Lifespan entrou? | `POST /auth/signup` |
| --- | --- | --- |
| só `ASGITransport` | não | `500` com `code` `INTERNAL_SERVER_ERROR`; o `sqlite3.OperationalError: no such table: users` vai para o log |
| `lifespan_context` + `ASGITransport` | sim | `201` |

O erro vira resposta `500`, não exceção no `client.post`: desde o #955 o
`register_exception_handlers` responde o envelope e não relança a exceção
(medido em 2026-12-05 com o app do `tempest new` e uma rota que consulta
`users` sem o lifespan). Para o teste levantar a causa no `client.post`,
registre com `register_exception_handlers(app, reraise_server_exceptions=True)`
— o `ASGITransport` repassa a exceção que escapa do app.

!!! info "E o `asgi-lifespan`?"
    O `LifespanManager` do pacote `asgi-lifespan` também abre o lifespan, mas
    não é dependência do SDK. O `lifespan_context` vem com o FastAPI, que
    você já tem.

## Testar signup, login e `/me`

Use quando o serviço monta o `make_auth_router`: o teste cadastra, faz login e
chama a rota protegida com o token.

O app do exemplo é o do `tempest new --extras auth` com o auth montado como na
[receita de auth](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow.md): um `UserTokenModel` criado por
`make_user_token_model(user_table=USER_TABLE_NAME)` (com a migração gerada),
`AuthSettings` no `Settings`, o `UserAuthService` abaixo e, em `create_app()`,
`app.include_router(make_auth_router(auth_service, session_factory=db.session_dependency))`.

```python
# src/api/dependencies/auth.py
"""Auth do serviço: o ``UserAuthService`` e a dependência de usuário logado."""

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
"""Signup, login e tokens; ``make_auth_router`` monta as rotas em cima dele."""

get_current_user = auth_service.current_user_dependency()
"""``Depends(get_current_user)`` exige ``Authorization: Bearer <access_token>``."""

__all__: list[str] = ["auth_service", "get_current_user", "require_token"]
```

O teste:

```python
# tests/integration/test_auth.py
from uuid import uuid4

from httpx import AsyncClient


async def test_signup_login_and_me(client: AsyncClient) -> None:
    """Cenário: conta nova, login com a senha dela, ``/auth/me`` com o token.

    Esperado: ``201`` no cadastro, ``200`` no login e o mesmo e-mail em ``/me``.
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
    """Cenário: ``/auth/me`` sem header ``Authorization``.

    Esperado: ``401``.
    """
    response = await client.get("/auth/me")
    assert response.status_code == 401, response.text
```

Uma rota sua protegida por `Depends(get_current_user)` se testa igual: o
fixture `auth_headers` do `conftest.py` já devolve o header pronto, e a
próxima seção o usa.

## Trocar o LLM por um fake numa rota

Use quando a rota chama `chat_structured` ou `generate_structured`: o
[`FakeStructuredBackend`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/fakes.md#saida-estruturada-fakestructuredbackend)
entra pelo `dependency_overrides` e devolve a instância que o teste escolheu,
sem modelo e sem rede.

A rota recebe o gerador por `Depends`, nunca o constrói por dentro — é isso
que deixa o teste trocá-lo:

```python
# src/api/dependencies/genai.py
"""O gerador de LLM do serviço, entregue por ``Depends``."""

from tempest_fastapi_sdk.genai import OllamaGenerator

generator: OllamaGenerator = OllamaGenerator(model="gpt-oss:20b")
"""Um gerador por processo; o teste troca ``get_generator``, não este objeto."""


def get_generator() -> OllamaGenerator:
    """Devolve o gerador do processo.

    Returns:
        OllamaGenerator: O gerador compartilhado.
    """
    return generator
```

```python
# src/api/routers/extraction.py
"""``POST /api/invoices/extract`` — o modelo lê a nota e devolve os campos."""

from fastapi import Depends
from pydantic import BaseModel
from tempest_fastapi_sdk import TempestAPIRouter
from tempest_fastapi_sdk.genai import OllamaGenerator

from src.api.dependencies.auth import get_current_user
from src.api.dependencies.genai import get_generator
from src.db.models import UserModel


class InvoiceSchema(BaseModel):
    """Os campos que o modelo preenche."""

    number: str
    total_cents: int


class DocumentSchema(BaseModel):
    """O texto da nota enviado pelo cliente."""

    text: str


router: TempestAPIRouter = TempestAPIRouter(prefix="/invoices", tags=["invoices"])


@router.post("/extract")
async def extract_invoice(
    payload: DocumentSchema,
    user: UserModel = Depends(get_current_user),
    generator: OllamaGenerator = Depends(get_generator),
) -> InvoiceSchema:
    """Extrai número e total de uma nota.

    Args:
        payload (DocumentSchema): O texto da nota.
        user (UserModel): Quem chama; a rota exige login.
        generator (OllamaGenerator): O gerador, trocável por ``dependency_overrides``.

    Returns:
        InvoiceSchema: Os campos que o modelo preencheu.
    """
    return await generator.chat_structured(
        [
            {"role": "system", "content": "Extraia o número e o total da nota."},
            {"role": "user", "content": payload.text},
        ],
        InvoiceSchema,
        think="low",
    )
```

O teste enfileira a resposta, troca a dependência e confere o que a rota
mandou ao modelo:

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
    """Cenário: a rota de extração com o gerador trocado pelo fake.

    Esperado: o JSON da resposta é a instância enfileirada, e o fake
    registrou o documento e o ``think`` que a rota mandou.
    """
    fake: FakeStructuredBackend = FakeStructuredBackend()
    fake.queue(InvoiceSchema(number="42", total_cents=1990))
    app.dependency_overrides[get_generator] = lambda: fake

    response = await client.post(
        "/api/invoices/extract",
        json={"text": "Nota 42, total R$ 19,90"},
        headers=auth_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"number": "42", "total_cents": 1990}
    assert fake.prompts == ["Nota 42, total R$ 19,90"]
    assert fake.requests[0].schema is InvoiceSchema
    assert fake.requests[0].think == "low"
```

O `conftest.py` e os dois arquivos de teste acima rodaram juntos num projeto
do `tempest new --extras auth` com estas peças, em 2026-11-27: `3 passed` em
série e com `-n 2`, os dois sob `-W error`.

## Conferir o envelope de erro de uma rota

Use quando a rota levanta uma `AppException`: o teste usa o `client` do
`conftest.py` e confere o `code` do envelope.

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
        # is set by the project's UserNotFoundError subclass — use whichever
        # constant your project chose (see Tutorial §5).
        assert "code" in body
```

!!! note "O `code` na resposta de erro"
    O SDK serializa toda `AppException` no envelope `{detail, code, details}`. O valor exato de `code` depende da subclasse de domínio que **o projeto** define — `UserNotFoundError(NotFoundException, code="USER_NOT_FOUND")` é só uma convenção do tutorial. Veja o passo 5 do tutorial pra criar suas próprias subclasses.

## Conferir a documentação contra as rotas

Use quando a doc cita rota, ou quando o texto do OpenAPI mora em `api/docs/`: os
dois envelhecem sem ninguém notar. Dois asserts leem o app e os pacotes:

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
"""A raiz do projeto, de onde saem os arquivos de documentação."""


def test_every_route_in_the_docs_exists() -> None:
    """Cenário: os ``METHOD /path`` do README e de ``docs/``.

    Esperado: o app serve todos.
    """
    files = [ROOT / "README.md", *ROOT.glob("docs/**/*.md")]
    assert_documented_routes(create_app(), files, allow=["GET /admin/*"])


def test_every_handler_has_a_doc() -> None:
    """Cenário: os handlers de ``src.api.routers``.

    Esperado: cada um tem o seu ``EndpointDoc``, e nenhum sobra.
    """
    assert_endpoint_docs(routers, docs)
```

Num projeto do `tempest new` com um `docs/api.md` que cita `GET /orders/{id}`, uma
rota que não existe, o primeiro teste falha assim:

```text
AssertionError: 1 documented route(s) the app does not serve:
docs/api.md:8: GET /orders/{id}
```

**`assert_documented_routes(app, files, allow=...)`** procura cada `METHOD /path`
no `app.openapi()`: escrito solto, com crase ou em célula de tabela. `{id}` casa com
parâmetro de qualquer nome, e `<id>`, `:id`, um número ou um UUID também. Uma página
fora do schema (`include_in_schema=False`) entra no `allow`, com `*` como curinga.
Quando existe rota parecida, a mensagem diz qual: `POST /users/login (did you mean
POST /api/users/login?)`.

**`assert_endpoint_docs(routers, docs)`** casa o handler `create_order` com a
constante `CREATE_ORDER`, em qualquer módulo do pacote de docs. Ele acusa o handler
sem constante, a constante sem handler e a rota que espalha a doc de outra. A
[`RTR006`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/cli/lint-layers.md) só olha o decorator.

!!! check "O teste que não leu nada falha"
    Um glob que não casa arquivo, uma doc sem nenhuma rota e um pacote de routers sem
    handler levantam `AssertionError`: passar ali não provaria nada.

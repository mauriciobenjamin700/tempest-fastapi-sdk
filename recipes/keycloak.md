# Keycloak (contas, roles e atributos)

As contas do seu serviço moram no Keycloak, e o seu serviço precisa criá-las,
trocar as roles e disparar a troca de senha. O `KeycloakAdminClient` faz isso pela
API administrativa do Keycloak.

Conferir o token de quem chama não é aqui: isso é o
[`OIDCTokenVerifier`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/oauth.md) ou o [`IntrospectionAuth`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/introspection-auth.md).

!!! info "Sem extra"
    O cliente usa só `httpx`, que já vem na instalação base. Ele mora no
    [`tempest-integrations`](https://mauriciobenjamin700.github.io/tempest-integrations/),
    que o SDK instala e reexporta. Fora do FastAPI, importe de
    `tempest_integrations.identity.keycloak`.

## O exemplo inteiro

Uma rota cria a conta no Keycloak e a linha no banco. Se o banco recusar a linha, a
conta é apagada. Copie para `main.py`:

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
    """Endereço e credencial do realm, lidos de KEYCLOAK_*."""

    model_config = SettingsConfigDict(env_prefix="KEYCLOAK_")

    base_url: str = "https://auth.example.com"
    realm: str = "loja"
    client_id: str = "loja-api"
    client_secret: SecretStr = SecretStr("troque-me")


class ProducerModel(BaseModel):
    """A linha local da conta: o id é o do Keycloak."""

    __tablename__ = "producers"

    cpf: Mapped[str] = mapped_column(String(11), unique=True)


class ProducerCreateSchema(BaseSchema):
    """O que a rota recebe."""

    username: str
    email: EmailStr
    password: SecretStr
    cpf: str


class ProducerResponseSchema(BaseSchema):
    """O que a rota devolve."""

    id: UUID
    cpf: str


async def keycloak_admin() -> AsyncIterator[KeycloakAdminClient]:
    """Abre um cliente por processo e o fecha no shutdown."""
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
    """Cria as tabelas. Em produção, use uma migração."""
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
    """Cria a conta no Keycloak e a linha no banco, ou nenhuma das duas."""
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

O que está acontecendo:

- `keycloak_admin` é uma [dependência de lifespan](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/lifespan-dependencies.md): um
  cliente por processo, porque ele guarda o token administrativo e as conexões.
- **O `aclose()` no shutdown é obrigação do app.** Ele espera as exclusões de conta que
  ainda estão rodando e fecha as conexões. `async with KeycloakAdminClient(...)` faz o
  mesmo.
- `provisioned_user` cria a conta, concede as roles e entrega o id. Qualquer exceção
  dentro do bloco apaga a conta, inclusive um cancelamento.
- `register_exception_handlers` devolve os erros do Keycloak com `status` e `code`.

!!! danger "Faça o commit dentro do bloco"
    O bloco não cobre o que roda depois dele. Um `session.commit()` escrito depois do
    `async with`, ou no fim da requisição, pode falhar com a conta já criada: ela fica no
    Keycloak sem linha no seu banco.

## O que ligar no Keycloak

No client `loja-api`, dentro do realm:

1. **Client authentication** e **Service accounts roles** ligados.
2. Em *Service accounts roles*, a role `manage-users` do client `realm-management`.
3. Em *Client scopes*, o escopo `kc-admin-api`.

!!! warning "O `kc-admin-api` é obrigatório desde o Keycloak 26.8.2"
    Sem esse client scope na service account, a API administrativa responde `401` a um
    token válido, e a sua rota responde `502 KEYCLOAK_AUTH_ERROR`. Está no
    [guia de atualização](https://www.keycloak.org/docs/26.8.4/upgrading/).

    Escopo *Default*: não há mais nada a fazer. Escopo *Optional*: passe
    `scope=KEYCLOAK_ADMIN_SCOPE` ao cliente. Num Keycloak que não tem esse escopo, não
    passe: o pedido do token é recusado.

## Testar sem um Keycloak

O `FakeKeycloakServer` é um realm em memória, e `server.client()` devolve o cliente
**de verdade** ligado a ele. Salve ao lado do `main.py`, como `test_producers.py`:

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
    "password": "senha-inicial",
    "cpf": "11111111111",
}


@pytest.fixture
def server() -> Iterator[FakeKeycloakServer]:
    """Troca o Keycloak por um realm em memória, com a role que a rota concede."""
    server: FakeKeycloakServer = FakeKeycloakServer(roles=["producer"])

    async def fake_admin() -> AsyncIterator[KeycloakAdminClient]:
        async with server.client() as admin:
            yield admin

    app.dependency_overrides[keycloak_admin] = fake_admin
    yield server
    app.dependency_overrides.clear()


def test_a_refused_row_leaves_no_account(server: FakeKeycloakServer) -> None:
    """O INSERT da Bia falha, e a conta criada para ela é apagada."""
    bia: dict[str, str] = {**ANA, "username": "bia", "email": "bia@example.com"}
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.post("/producers", json=ANA).status_code == 201
        assert client.post("/producers", json=bia).status_code == 500
    assert [user["username"] for user in server.users.values()] == ["ana"]


def test_a_taken_username_answers_409(server: FakeKeycloakServer) -> None:
    """A recusa do Keycloak chega com o status e o code dela."""
    with TestClient(app) as client:
        client.post("/producers", json=ANA)
        response = client.post("/producers", json={**ANA, "cpf": "22222222222"})
    assert response.status_code == 409
    assert response.json()["code"] == "KEYCLOAK_CONFLICT"
```

`server.fail_next("POST", "/users", 403)` derruba a próxima requisição que casar, com um
status ou uma exceção do `httpx`. `server.emails` guarda os e-mails pedidos.

## Trocar as roles

```python
import asyncio

from tempest_fastapi_sdk.integrations.identity.keycloak import KeycloakNewUser
from tempest_fastapi_sdk.testing.fakes import FakeKeycloakServer

MANAGED: tuple[str, ...] = ("buyer", "producer")


async def main() -> None:
    """Passa uma pessoa de buyer para producer."""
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

`managed` é tudo o que esta chamada pode mexer. `auditor` está fora, então fica como
estava. As roles novas entram antes de as antigas saírem: se algo falhar no meio, chamar
de novo termina o serviço.

Role em `desired` e fora de `managed` é `ValueError`, sem nenhuma requisição.

## Mudar atributos

O `PUT` do Keycloak substitui a conta inteira. O `merge_attributes` lê a conta, troca só
o que você passou e devolve o resto igual.

```python
import asyncio

from tempest_fastapi_sdk.integrations.identity.keycloak import (
    KeycloakAttributesIgnoredError,
    KeycloakNewUser,
)
from tempest_fastapi_sdk.testing.fakes import FakeKeycloakServer


async def main() -> None:
    """Muda um atributo declarado e tenta um que o realm não conhece."""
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

Uma lista vazia remove o atributo.

!!! warning "O Keycloak descarta atributo não declarado e responde sucesso"
    Num realm novo, só entra o atributo declarado em *Realm settings, User profile*. O
    resto o servidor descarta com um `204`. O cliente lê a conta depois de gravar e
    levanta `KeycloakAttributesIgnoredError` com os nomes; no `create_user`, também apaga
    a conta que nasceu incompleta.

    Declare o atributo, ou mude *Unmanaged Attributes* para *Only administrators can
    write*.

## Disparar a troca de senha

```python
import asyncio

from tempest_fastapi_sdk.integrations.identity.keycloak import KeycloakNewUser
from tempest_fastapi_sdk.testing.fakes import FakeKeycloakServer


async def main() -> None:
    """Pede ao Keycloak o e-mail com o link de troca de senha."""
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

Quem envia é o Keycloak, com o servidor de e-mail do realm.

## Os erros

Cada erro chega à rota como a exceção do SDK. `except` com o nome de qualquer uma das
duas colunas pega a mesma coisa.

| Cliente | Exceção do SDK | Status | `code` |
| --- | --- | --- | --- |
| `KeycloakError` | `KeycloakException` | 502 | `KEYCLOAK_ERROR` |
| `KeycloakUnavailableError` | `KeycloakUnavailableException` | 503 | `KEYCLOAK_UNAVAILABLE` |
| `KeycloakAuthError` | `KeycloakAuthException` | 502 | `KEYCLOAK_AUTH_ERROR` |
| `KeycloakRefusedError` | `KeycloakRefusedException` | o do Keycloak | `KEYCLOAK_REQUEST_REFUSED` |
| `KeycloakNotFoundError` | `KeycloakNotFoundException` | 404 | `KEYCLOAK_NOT_FOUND` |
| `KeycloakConflictError` | `KeycloakConflictException` | 409 | `KEYCLOAK_CONFLICT` |
| `KeycloakAttributesIgnoredError` | `KeycloakAttributesIgnoredException` | 502 | `KEYCLOAK_ATTRIBUTES_IGNORED` |

`KeycloakError` é a base de todos, e `KeycloakRefusedError`, a de `NotFound` e `Conflict`.
As exceções do SDK ficam em `tempest_fastapi_sdk.exceptions`, na mesma hierarquia.

- `detail` é a mensagem do Keycloak. Com o
  [catálogo de mensagens](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow/i18n.md), vira um texto traduzido; em
  `KEYCLOAK_REQUEST_REFUSED` a mensagem do Keycloak continua dentro dele, porque é ela que
  diz, por exemplo, qual regra de senha falhou.
- `details["status"]` é o que o Keycloak respondeu. O `KEYCLOAK_AUTH_ERROR` sai como `502`,
  e não `401`, para o app do seu usuário não achar que a sessão **dele** expirou.
- `details["maybe_applied"]` igual a `true` diz que a escrita pode ter valido: a resposta se
  perdeu. O cliente não repete essa escrita. Confira com `find_user_by_username` antes de
  tentar de novo.

!!! tip "Crie um alerta para o log `CRITICAL`"
    Se apagar a conta falhar, sai um `CRITICAL` com o id dela no logger
    `tempest_integrations.identity.keycloak.client`, e o erro que sobe continua sendo o
    original.

## Recapitulando

- Dê à service account a role `manage-users` e, desde o Keycloak 26.8.2, o client scope
  `kc-admin-api`.
- Um cliente por processo, com `aclose()` no shutdown.
- `provisioned_user` com o commit **dentro** do bloco.
- Declare no realm os atributos que o serviço grava.
- `maybe_applied`: confira antes de repetir.

Referência: [`integrations.identity.keycloak`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/integrations-identity-keycloak.md).

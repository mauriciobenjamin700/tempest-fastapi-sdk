# Chave de assinatura no banco: `JWT_SECRET_SOURCE`

Use para publicar o serviço sem `JWT_SECRET` no ambiente: ele gera a chave no primeiro boot, guarda no banco e usa a mesma em todas as réplicas.

Parte da receita [Bundled auth flow (signup / activate / login / reset)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow.md).

## Antes de escolher

!!! warning "A chave fica em texto puro no banco"
    Quem lê a tabela `service_secrets` assina um token de qualquer usuário. Isso
    vale também para quem lê um **backup** ou um dump do banco. Cifrar a coluna
    exigiria outra chave, que voltaria a precisar de um lugar.

    Tem um cofre de segredos ou um `.env` que só o servidor lê? Fique com
    `JWT_SECRET` no ambiente, que é o padrão.

| `JWT_SECRET_SOURCE` | De onde vem a chave |
| --- | --- |
| `env` (padrão) | `JWT_SECRET`. Em produção, o placeholder não passa. |
| `database` | `JWT_SECRET`, se você definiu um de verdade. Senão, a linha `jwt` da tabela, gerada no primeiro boot. |

## O exemplo completo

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
    """Cria as tabelas e entrega a chave antes da primeira requisição."""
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

O que muda em relação ao [setup mínimo](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow/setup.md):

- `tokens` é um `DeferredJWTUtils`: um `JWTUtils` ainda sem chave. O router já o
  captura enquanto a aplicação é montada.
- `bind_jwt_secret` roda na partida, com o banco aberto, e entrega a chave.
- Sem chave, a aplicação **não sobe**. Antes do `bind`, nenhum token é emitido
  nem aceito.

!!! tip "No seu projeto, a tabela vem da migration"
    `db.create_tables()` está ali para o exemplo rodar sozinho. No projeto,
    declare o `ServiceSecretModel` em `src/db/models/service_secret.py`, importe-o em
    `src/db/models/__init__.py` e gere a migration:

    ```bash
    uv run tempest db revision -m "service_secrets"
    uv run tempest db upgrade
    ```

    A dependência que chama `bind_jwt_secret` vem **depois** da que migra e de
    `db.lifespan_dependency` na lista `dependencies`.

## Várias réplicas no primeiro boot

Suba quantas quiser ao mesmo tempo. O nome do segredo é único na tabela, então
só uma consegue inserir. As outras leem a linha dela, e todas ficam com a mesma
chave.

## Rotacionar a chave

Rotacione quando a chave ou um backup vazar.

1. Pare **todas** as réplicas.
2. Apague a linha:

    ```sql
    DELETE FROM service_secrets WHERE name = 'jwt';
    ```

3. Suba o serviço de novo. O primeiro boot gera outra chave.

Todo token emitido antes deixa de valer (`401`), e cada usuário entra de novo.

!!! warning "Uma réplica que não reiniciou continua com a chave antiga"
    A chave é lida só na partida. Uma réplica de pé aceita os tokens antigos,
    inclusive os forjados, e recusa os novos.

!!! info "O refresh token guardado no banco sobrevive"
    Com `refresh_token_model`, o refresh token não é um JWT: ele continua valendo
    depois da troca. Se a chave vazou, revogue também as sessões.

## O que ele recusa

A partida para, e a mensagem diz o motivo sem mostrar o valor, quando:

- a linha tem um placeholder ou menos de 32 caracteres;
- a linha está com `is_active = false`;
- a linha não pôde ser gravada;
- `JWT_ALGORITHM` não é `HS256`, `HS384` nem `HS512`: `RS256` pede um par de
  chaves, que você define em `JWT_SECRET`.

`JWT_SECRET` deixa de guardar o placeholder: com `database` e sem uma chave de
verdade, `settings.JWT_SECRET` é vazio e `settings.jwt_kwargs()` levanta
`ValueError`. Nenhum outro ponto do código assina com um valor público.

!!! note "O painel admin precisa da chave dele"
    `make_admin_router(secret_key=...)` recebe a chave enquanto a aplicação é
    montada, antes do banco. Defina uma variável só para ele, com 32 caracteres ou
    mais. Passar o `settings.JWT_SECRET` vazio é recusado com `ValueError`.

## Onde a chave não aparece

O `repr` da linha, o `to_dict()`, o painel admin, a trilha de auditoria e o SQL
de `DATABASE_ECHO=true` mostram `**********`.

!!! warning "`DEBUG` no logger do SQLAlchemy mostra a linha lida"
    `logging.getLogger("sqlalchemy.engine")` em `DEBUG` imprime cada linha que
    uma consulta devolve, e a chave vai junto. Não use esse nível em produção.

## Outro segredo gerado no primeiro boot

`resolve_service_secret` é a peça de baixo, para um segredo que não é o do JWT:

```python
from pydantic import SecretStr

from tempest_fastapi_sdk.db import resolve_service_secret

from app import ServiceSecretModel, db


async def load_link_key() -> SecretStr:
    """Devolve a chave que assina os links de download."""
    return await resolve_service_secret(db, ServiceSecretModel, name="links")
```

Passe o valor do ambiente em `configured=`: ele vence, a não ser que seja um
placeholder.

## Recap

- `JWT_SECRET_SOURCE=database` dispensa o `JWT_SECRET` em produção.
- `DeferredJWTUtils` na montagem, `bind_jwt_secret` na partida.
- `JWT_SECRET` de verdade no ambiente sempre vence a linha.
- A chave está em texto puro no banco e nos backups.
- Rotacionar: pare tudo, apague a linha, suba de novo.

Referência: [`bind_jwt_secret`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/admin-data-api/auth.md#tempest_fastapi_sdk.auth.signing_key.bind_jwt_secret) e [`resolve_service_secret`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/admin-data-api/db.md#tempest_fastapi_sdk.db.service_secret.resolve_service_secret).

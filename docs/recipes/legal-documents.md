---
description: "Use para servir termos e política de privacidade versionados e provar o aceite (LGPD); contém arquivos por versão, SHA-256, status pendente, Redis opcional e migração."
---

# Documentos legais e aceite

Todo produto serve uma política de privacidade e termos de uso, e precisa provar
que a pessoa concordou. Não basta guardar um `accepted = true`: a prova é **qual
texto** ela aceitou, quando e de onde. E quando o texto muda, é preciso perguntar
de novo.

O módulo `tempest_fastapi_sdk.legal` resolve isso com arquivos. Cada versão é um
`v<N>.md` no seu repositório, e a vigente é a de maior número. Publicar uma
versão nova é adicionar um arquivo.

!!! info "Sem extra"
    O módulo usa só o núcleo do SDK. Redis é opcional e entra por um `Protocol`,
    então o extra `[cache]` não é exigido.

## Os arquivos

A pasta tem uma subpasta por tipo de documento:

```text
data/legal/
├── privacy/
│   └── v1.md
└── terms/
    ├── v1.md
    └── v2.md
```

Cada arquivo começa com um cabeçalho, e o texto vem depois:

```markdown
---
published_at: 2026-12-01T00:00:00-03:00
---
# Termos de uso

Use com carinho.
```

`published_at` é obrigatório e precisa de fuso. Tudo é lido quando a API sobe:
pasta ausente, cabeçalho errado ou um `V2.md` que seria ignorado param o boot, com
o nome do arquivo na mensagem.

!!! danger "Nunca edite uma versão publicada"
    O aceite guarda o SHA-256 do texto. Se você corrigir uma vírgula no `v1.md`,
    os aceites antigos deixam de bater com o arquivo e a prova enfraquece. Mudou o
    texto, crie o `v2.md`.

## O exemplo inteiro

Crie `data/legal/terms/v1.md` e `data/legal/privacy/v1.md` como acima e copie para
`main.py`:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from enum import StrEnum
from uuid import UUID

from fastapi import FastAPI, Header
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    BaseRepository,
    register_exception_handlers,
)
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.legal import (
    BaseLegalAcceptanceModel,
    LegalDocuments,
    LegalService,
    make_legal_acceptance_model,
    make_legal_router,
)


class LegalKindEnum(StrEnum):
    TERMS = "terms"
    PRIVACY = "privacy"


class UserModel(BaseUserModel):
    __tablename__ = "users"


LegalAcceptanceModel = make_legal_acceptance_model()

db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
documents: LegalDocuments = LegalDocuments("data/legal", LegalKindEnum)


def build_legal(session: AsyncSession) -> LegalService[BaseLegalAcceptanceModel]:
    return LegalService(documents, BaseRepository(session, model=LegalAcceptanceModel))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await db.connect()
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    yield
    await db.disconnect()


async def get_session() -> AsyncIterator[AsyncSession]:
    async with db.get_session_context() as session:
        yield session


async def current_user_id(x_user_id: UUID = Header()) -> UUID:
    return x_user_id


app = FastAPI(lifespan=lifespan)
register_exception_handlers(app)
app.include_router(
    make_legal_router(
        documents=documents,
        service_factory=build_legal,
        session_factory=get_session,
        current_user_id=current_user_id,
    )
)


@app.post("/demo/users")
async def create_user(email: str) -> dict[str, UUID]:
    async with db.get_session_context() as session:
        user = UserModel(email=email, hashed_password="demo")
        session.add(user)
        await session.flush()
        user_id: UUID = user.id
    return {"id": user_id}
```

Rode e leia o documento, sem usuário nenhum:

```bash
uv run uvicorn main:app

curl localhost:8000/api/legal/terms
```

```json
{
  "kind": "terms",
  "version": 1,
  "published_at": "2026-12-01T00:00:00-03:00",
  "content": "# Termos de uso\n\nUse com carinho.",
  "content_sha256": "c93e7254c21ba2638e3ec34678ccd6e52e85281e112049b36fe7cdddea9c0900"
}
```

Agora aceite e veja o que falta:

```bash
curl -X POST "localhost:8000/demo/users?email=ana@example.com"
# {"id":"2f1b..."}

curl -X POST localhost:8000/api/legal/terms/accept \
  -H "X-User-Id: 2f1b..." -H "Content-Type: application/json" -d '{"version": 1}'

curl localhost:8000/api/legal/status -H "X-User-Id: 2f1b..."
```

```json
{
  "items": [
    {
      "kind": "terms",
      "current_version": 1,
      "accepted_version": 1,
      "accepted_at": "2026-12-24T14:53:59.972804Z",
      "pending": false
    },
    {
      "kind": "privacy",
      "current_version": 1,
      "accepted_version": null,
      "accepted_at": null,
      "pending": true
    }
  ],
  "pending": true
}
```

| Rota | Quem chama | O que faz |
| --- | --- | --- |
| `GET /api/legal/{kind}` | qualquer um | devolve a versão vigente |
| `POST /api/legal/{kind}/accept` | usuário | registra o aceite da vigente |
| `GET /api/legal/status` | usuário | diz o que falta aceitar |

Adicione o `terms/v2.md` e reinicie: o `status` volta a `pending: true` para os
termos, sem migração e sem rodar nada.

## Aceitar o que foi lido

A pessoa abre a versão 1, sai a versão 2 e só então ela toca em "aceito".
Registrar a 2 seria provar o aceite de um texto que ela não viu. Por isso o app
manda no corpo a versão que estava na tela. Se já saiu outra, a resposta é `409`
com a versão a mostrar:

```json
{
  "detail": "A newer version of this document must be read first",
  "code": "LEGAL_VERSION_OUTDATED",
  "details": {"kind": "terms", "version": 2}
}
```

O corpo é opcional. Sem ele, vale a versão vigente no servidor.

Aceitar de novo devolve o **primeiro** aceite, com o horário original. Dois toques
ao mesmo tempo terminam em uma linha só, porque usuário, tipo e versão são únicos
no banco.

!!! warning "IP atrás de proxy"
    O aceite guarda o IP e o `User-Agent` (cortado em 255 caracteres). Atrás de um
    proxy, o IP da conexão é o do proxy. Passe
    `trusted_ip_header="x-real-ip"` ao `make_legal_router`, com o header que o seu
    proxy **sobrescreve**. Um header que o cliente consegue mandar não prova nada.

## Várias réplicas

Sem nada a mais, cada processo guarda os textos em memória. Durante um deploy
gradual, uma réplica antiga ainda responde a versão 1 enquanto a nova já responde
a 2. Se isso importa para você, dê às réplicas um lugar em comum:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis

from tempest_fastapi_sdk.legal import LegalDocuments

redis: Redis = Redis.from_url("redis://localhost:6379/0")
documents: LegalDocuments = LegalDocuments(
    "data/legal", ["terms", "privacy"], store=redis
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Publish this replica's versions before serving."""
    await documents.warm_up()
    yield
    await redis.aclose()
```

`warm_up` publica as versões desta réplica e nunca troca uma mais nova por uma
mais velha. Com o Redis fora do ar, o erro vai para o log e o arquivo responde.

## Apagar a conta

Por padrão, o banco **recusa** apagar um usuário que tem aceite
(`ON DELETE RESTRICT`), para a prova não sumir por acidente. Decida o que a sua
política de retenção manda. Se o aceite deve sair junto, diga isso na fábrica:

```python
from tempest_fastapi_sdk.legal import make_legal_acceptance_model

LegalAcceptanceModel = make_legal_acceptance_model(ondelete="CASCADE")
```

## No painel admin

Um aceite é prova, então ninguém o edita, nem um operador. Registre a tabela só
para leitura:

```python
from tempest_fastapi_sdk.admin import AdminModel, AdminSite

from src.db.models import LegalAcceptanceModel


def register_legal(site: AdminSite) -> None:
    """Show the acceptances, and let nobody change them."""
    site.register(
        AdminModel(
            model=LegalAcceptanceModel,
            list_display=["user_id", "kind", "version", "accepted_at"],
            can_create=False,
            can_edit=False,
            can_delete=False,
        )
    )
```

## A migração

É uma tabela só, e ela não muda quando sai uma versão nova.
`tempest db revision -m "legal acceptances"` gera a partir do seu model:

```python
import sqlalchemy as sa
from alembic import op

from tempest_fastapi_sdk.db import UtcDateTime


def upgrade() -> None:
    """Create the table of acceptances."""
    op.create_table(
        "legal_acceptances",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            UtcDateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            UtcDateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("accepted_at", UtcDateTime(timezone=True), nullable=False),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_legal_acceptances"),
        sa.UniqueConstraint(
            "user_id",
            "kind",
            "version",
            name="uq_legal_acceptances_user_id_kind_version",
        ),
    )


def downgrade() -> None:
    """Drop the table."""
    op.drop_table("legal_acceptances")
```

!!! tip "Chave inteira"
    Se o `id` do seu usuário é inteiro, passe `user_id_type=int` à fábrica.
    Escrevendo a classe à mão, herde de `BaseIntLegalAcceptanceModel`, ou de
    `BaseUUIDLegalAcceptanceModel` com chave UUID.

## Recap

- Um arquivo `v<N>.md` por versão; a vigente é o maior `N`.
- O aceite guarda versão, SHA-256, horário, IP e `User-Agent`, uma vez só.
- Versão nova volta o `status` a pendente sozinha.
- Mande a versão da tela no aceite, e não edite versão publicada.

Referência completa em
[`tempest_fastapi_sdk.legal`](../reference/documents-files/legal.md).

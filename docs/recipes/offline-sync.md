---
description: "Use para sincronizar app móvel ou PWA offline-first por delta, incluindo deletados; contém `OwnedSyncService` (push idempotente com dono), `make_sync_router`, pull e protocolo de watermark."
---

# Sync offline-first (delta)

Apps móveis e PWAs trabalham offline: capturam dados sem rede e sincronizam
quando a conexão volta. O backend precisa responder uma pergunta só — *"o que
mudou desde a última vez que falei com você?"* — e isso inclui **registros
deletados**, senão eles ficam órfãos para sempre no aparelho.

Este recipe monta esse fluxo bidirecional (push + pull) com `OwnedSyncService` e
`make_sync_router`. Você declara a tabela e os campos; o SDK cuida do reenvio, do
dono e da exclusão.

## O problema

O cliente guarda os dados localmente (IndexedDB, SQLite) e mantém um
**watermark**: o instante do último sync bem-sucedido. No próximo sync ele quer:

1. **Push** — enviar o que criou/editou offline. Como pode reenviar (retry,
   rede instável), a escrita precisa ser **idempotente**.
2. **Pull** — receber tudo que mudou no servidor desde o watermark, incluindo
   exclusões, para espelhar localmente.

## O exemplo inteiro

Copie para `main.py`:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID

from fastapi import FastAPI, Header
from sqlalchemy import Index, String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    BaseRepository,
    BaseResponseSchema,
    BaseSchema,
    register_exception_handlers,
)
from tempest_fastapi_sdk.db import BaseUserModel, SoftDeleteMixin, user_id_column
from tempest_fastapi_sdk.sync import OwnedSyncService, make_sync_router


class UserModel(BaseUserModel):
    __tablename__ = "users"


class AnalysisModel(BaseModel, SoftDeleteMixin):
    __tablename__ = "analyses"
    __table_args__ = (
        Index("ix_analyses_user_id_updated_at", "user_id", "updated_at"),
    )

    user_id: Mapped[UUID] = user_id_column("users", index=False)
    animal: Mapped[str] = mapped_column(String(120), nullable=False)
    notes: Mapped[str] = mapped_column(String(2000), nullable=False, default="")


class AnalysisUpsertSchema(BaseSchema):
    animal: str
    notes: str = ""


class AnalysisResponseSchema(BaseResponseSchema):
    animal: str
    notes: str
    deleted_at: datetime | None


class AnalysisRepository(BaseRepository[AnalysisModel]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, model=AnalysisModel)


class AnalysisService(
    OwnedSyncService[
        AnalysisRepository,
        AnalysisModel,
        AnalysisUpsertSchema,
        AnalysisResponseSchema,
    ]
):
    response_schema = AnalysisResponseSchema
    writable_fields = ("animal", "notes")


db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")


def build_analyses(session: AsyncSession) -> AnalysisService:
    return AnalysisService(AnalysisRepository(session))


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
    make_sync_router(
        service_factory=build_analyses,
        session_factory=get_session,
        current_user_id=current_user_id,
        upsert_schema=AnalysisUpsertSchema,
        response_schema=AnalysisResponseSchema,
        prefix="/api/analyses",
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

O que cada parte faz:

- **`SoftDeleteMixin`** traz `deleted_at`. Excluir marca a linha em vez de
  apagá-la, e o pull entrega essa marca (o **tombstone**) aos outros aparelhos.
  Sem o mixin, o serviço nem é construído.
- **`writable_fields`** são os únicos campos copiados do payload. Um `user_id` ou
  um `is_active` mandado pelo cliente não chega ao banco.
- **`deleted_at` na resposta** é como o cliente reconhece um tombstone.
- **`owner_column`** é `"user_id"` por padrão. Se a sua coluna se chama
  `owner_id`, declare `owner_column = "owner_id"` na classe.

!!! tip "Chave inteira"
    Se o `id` do seu usuário é inteiro, passe `int` como quinto argumento:
    `OwnedSyncService[Repo, Model, Upsert, Response, int]`.

## O push

Rode, crie um usuário e envie um registro com um `id` gerado no cliente:

```bash
uv run uvicorn main:app

curl -X POST "localhost:8000/demo/users?email=ana@example.com"
# {"id":"2f1b..."}

curl -X PUT localhost:8000/api/analyses/0b7c1a52-6f0e-4a55-9a43-1a2f4f0f6f11 \
  -H "X-User-Id: 2f1b..." -H "Content-Type: application/json" \
  -d '{"animal": "Mimosa"}'
```

```json
{
  "id": "0b7c1a52-6f0e-4a55-9a43-1a2f4f0f6f11",
  "is_active": true,
  "created_at": "2026-12-24T15:00:51.697083Z",
  "updated_at": "2026-12-24T15:00:51.697088Z",
  "animal": "Mimosa",
  "notes": "",
  "deleted_at": null
}
```

Repita o mesmo `PUT` quantas vezes quiser: continua sendo uma linha.

| Rota | O que faz |
| --- | --- |
| `GET /api/analyses/changes` | o que mudou desde o `since` |
| `PUT /api/analyses/{record_id}` | cria ou substitui |
| `GET /api/analyses/{record_id}` | lê um registro vivo |
| `DELETE /api/analyses/{record_id}` | deixa um tombstone |

O que acontece em cada caso:

| Situação | Resposta |
| --- | --- |
| Reenvio do mesmo registro | `200`, sem duplicar |
| `PUT` num registro excluído | `200`, e ele volta |
| `id` de outra conta, em qualquer rota | `404`, igual a um `id` que não existe |
| `DELETE` repetido | `204`, e nada muda |
| Dois `PUT` ao mesmo tempo com o mesmo `id` novo | uma linha; vale o último |
| O mesmo, de contas diferentes | uma linha, da primeira; a segunda recebe `404` |
| Texto maior que a coluna ou com `NUL`, inteiro fora da faixa | `422`, com o campo e o limite |

Os dois casos simultâneos são garantidos pelo banco: o push é um
`INSERT … ON CONFLICT (id) DO UPDATE … WHERE user_id = :dono`. A segunda escrita
espera a primeira terminar, no PostgreSQL e no SQLite
(`tests/sync/test_concurrency.py`).

!!! tip "O que o cliente faz com cada resposta"
    `5xx` e queda de rede são para tentar de novo. `401`, `408` e `429` também:
    renove o token ou respeite o `Retry-After` antes. Os outros `4xx`, como `404` e
    `422`, dão sempre a mesma resposta: tire o registro da fila e mostre o erro, ou
    ele trava os que vêm depois.

!!! note "O `PUT` substitui"
    Um campo opcional que o cliente não mandou recebe o default do schema, não o
    valor antigo. Mande sempre o registro inteiro. Ao criar um campo novo, lembre
    que um app desatualizado não vai mandá-lo.

## Regras e efeitos colaterais

O schema não sabe se o rebanho do payload é da mesma conta. O banco também não: a
chave estrangeira só prova que a linha existe. Para isso há dois hooks:

```python
from uuid import UUID

from tempest_fastapi_sdk.sync import OwnedSyncService

from src.db.models import AnalysisModel, HerdModel, OutboxModel
from src.db.repositories import AnalysisRepository
from src.schemas import AnalysisResponseSchema, AnalysisUpsertSchema


class AnalysisService(
    OwnedSyncService[
        AnalysisRepository,
        AnalysisModel,
        AnalysisUpsertSchema,
        AnalysisResponseSchema,
    ]
):
    response_schema = AnalysisResponseSchema
    writable_fields = ("animal", "notes", "herd_id")

    async def _validate(
        self, user_id: UUID, record_id: UUID, data: AnalysisUpsertSchema
    ) -> None:
        await self._require_owned(user_id, HerdModel, data.herd_id, field="herd_id")

    async def _after_save(
        self, user_id: UUID, record: AnalysisModel, data: AnalysisUpsertSchema
    ) -> None:
        self.repository.session.add(
            OutboxModel(topic="analysis.saved", payload={"id": str(record.id)})
        )
```

**`_validate`** roda depois da conferência de dono e antes da escrita. O
`_require_owned` recusa um rebanho de outra conta, excluído ou inexistente com o
mesmo `404`, dizendo qual campo está errado:

```json
{
  "detail": "Resource not found",
  "code": "NOT_FOUND",
  "details": {},
  "field": "herd_id"
}
```

**`_after_save`** roda na mesma transação do registro. Se ele falhar, o registro
também não é salvo. Por isso o exemplo grava um evento na
[outbox](outbox.md) em vez de chamar outro serviço ali dentro.

!!! warning "Os sinais do repositório não disparam no push"
    O push é um comando só, que não passa pela unidade de trabalho do SQLAlchemy.
    `POST_SAVE` e companhia não rodam; use `_after_save`.

## A migração

`tempest db revision -m "analyses"` gera a partir do seu model:

```python
import sqlalchemy as sa
from alembic import op

from tempest_fastapi_sdk.db import UtcDateTime


def upgrade() -> None:
    """Create the synced table."""
    op.create_table(
        "analyses",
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
        sa.Column("deleted_at", UtcDateTime(timezone=True), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("animal", sa.String(length=120), nullable=False),
        sa.Column("notes", sa.String(length=2000), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_analyses"),
    )
    op.create_index(
        "ix_analyses_user_id_updated_at", "analyses", ["user_id", "updated_at"]
    )


def downgrade() -> None:
    """Drop the table."""
    op.drop_table("analyses")
```

O índice por dono e `updated_at` é o que o pull usa.

## O pull por baixo

`GET /changes` chama `BaseRepository.changes_since`, que devolve só o que mudou
depois do watermark, em ordem crescente de `updated_at`, paginado por cursor,
**com os tombstones**. Você pode usá-lo direto quando a tabela não tem dono ou o
escopo é outro:

```python
from datetime import datetime
from uuid import UUID

from tempest_fastapi_sdk.db import ChangesPageDict

from src.db.models import AnalysisModel
from src.db.repositories import AnalysisRepository


async def pull_changes(
    repository: AnalysisRepository,
    *,
    user_id: UUID,
    since: datetime | None,
    cursor: str | None = None,
) -> ChangesPageDict[AnalysisModel]:
    """Return what changed since the client's watermark."""
    return await repository.changes_since(
        since,
        filters={"user_id": user_id},
        cursor=cursor,
        limit=100,
    )
```

!!! danger "Sozinho, ele não filtra por dono"
    O `OwnedSyncService` já passa o dono. Chamando `changes_since` à mão, passe
    sempre `filters={"user_id": user_id}` (ou o escopo do tenant), senão um
    cliente puxa o delta do mundo inteiro.

## O protocolo de watermark

Esta é a parte que costuma dar bug. Siga à risca:

1. **Primeiro sync:** chame com `since=None`. Drene todas as páginas via
   `next_cursor` até `has_more` ser `False`.
2. **Guarde o `server_time` da resposta** como próximo `since` — **não** use o
   maior `updated_at` dos itens, nem o relógio do dispositivo.
3. **Próximo sync:** mande aquele `server_time` como `since`. O filtro é
   `updated_at > since` (estrito).

!!! tip "Por que `server_time` e não o relógio do cliente"
    O `server_time` é capturado no servidor **antes** da query rodar, pelo
    mesmo `utcnow()` do processo da aplicação que carimba `updated_at` no
    `flush` do ORM. Os dois saem do relógio do servidor da aplicação — não do
    banco, e não do aparelho —, então o clock skew do dispositivo não entra
    na conta: uma linha carimbada depois do marco tem `updated_at` maior e
    aparece no pull seguinte.

!!! check "O marco fica 5 segundos atrás"
    O `updated_at` é carimbado no `flush`, não no `commit`. Uma escrita que
    faz `flush` antes do pull e só commita depois fica com `updated_at`
    anterior ao pull: invisível nele (ainda não commitada) e, com o marco em
    "agora", fora de todo pull seguinte. Por isso o `server_time` sai
    `watermark_lag` atrás do início da query — `DEFAULT_SYNC_WATERMARK_LAG`,
    5 segundos —, e o pull seguinte relê essa janela. Medido com duas
    sessões num SQLite em arquivo (flush na primeira, pull na segunda,
    commit, pull a partir do marco):

    | `watermark_lag` | pull durante | pull seguinte |
    | --- | --- | --- |
    | `timedelta(0)` | vazio | vazio — a linha se perdeu |
    | default (5 s) | vazio | `['straddler']` |

    O preço é que linha alterada dentro da janela chega **duas vezes**:
    aplique os itens por upsert no `id`, como a seção de push já faz.
    Transação de escrita mais longa que 5 segundos pede um
    `watermark_lag` maior.

!!! warning "O que a janela não cobre"
    - **Transação mais longa que a janela.** Ela volta a cair fora; aumente
      o `watermark_lag` ou dê ao cliente um resync periódico com
      `since=None`.
    - **Várias réplicas.** Cada processo carimba com o próprio relógio; skew
      entre os servidores da aplicação maior que a janela entra no
      `updated_at`.
    - **SQL escrito à mão** (`text(...)`, `psql`, outra linguagem). Um
      `INSERT` assim cai no `server_default=NOW()` — o relógio do banco —, e
      um `UPDATE` assim não mexe no `updated_at`.

!!! warning "Tombstones não são opcionais"
    Deixe `include_deleted=True` (padrão). Um pull que esconde os deletados
    deixa linhas excluídas presas no dispositivo para sempre, porque o cliente
    nunca fica sabendo que elas saíram.

## Filtros de comparação

`changes_since` é açúcar em cima de um recurso mais geral: o sufixo
`<coluna>__<op>` em qualquer `filters`. Disponível em `list`, `paginate`,
`cursor_paginate`, `count` etc.

```python
import asyncio
from datetime import datetime, timedelta, timezone
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.db.repositories import AnalysisRepository

# Num serviço, a sessão real vem de `db.get_session_context()`; aqui, do SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

repo = AnalysisRepository(session)

watermark = datetime.now(timezone.utc) - timedelta(hours=1)


async def main() -> None:
    """Run this example."""
    # updated_at > watermark (precisão de timestamp)
    await repo.list(filters={"updated_at__gt": watermark})

    # faixa: 1 <= value <= 10
    await repo.list(filters={"value__gte": 1, "value__lte": 10})

    # diferente de
    await repo.list(filters={"status__ne": "archived"})


asyncio.run(main())
```

Operadores: `gt`, `gte`, `lt`, `lte`, `ne`. Em `ne`, um valor `None` vira
`col IS NOT NULL`. Nos outros quatro `None` não tem leitura nenhuma, então a
condição é descartada — com um `DroppedFilterWarning` nomeando a chave, para
o filtro não sumir em silêncio e a query devolver mais linhas do que você
pediu.

!!! note "Diferente de `start_in` / `end_in`"
    `start_in` / `end_in` filtram por **dia inteiro** sobre `created_at`. Os
    operadores `__gt` etc. são por **timestamp**, em qualquer coluna — é o que o
    watermark de sync precisa.

## Recap

- Use o **id do cliente como PK**: o push vira um upsert idempotente.
- Misture **`SoftDeleteMixin`**: exclusões viram tombstones que o pull entrega.
- **`OwnedSyncService`** grava só os `writable_fields`, responde `404` para o que é
  de outra conta e traz de volta o que foi excluído.
- **`make_sync_router`** monta as quatro rotas; chame uma vez por recurso.
- Regra fica em **`_validate`**, efeito na mesma transação em **`_after_save`**.
- Persista o **`server_time`** da resposta como próximo `since`, não o relógio
  do dispositivo.
- Por baixo, os operadores **`__gt/gte/lt/lte/ne`** funcionam em qualquer
  `filters`.

Referência completa em
[`tempest_fastapi_sdk.sync`](../reference/admin-data-api/sync.md).

---
description: "Use para adotar o SDK num banco já em produção: chave inteira, timestamp UTC sem fuso, tabela sem is_active e BaseRepository com chave inteira."
---

# Adotar num schema existente

Use quando o banco já existe e as tabelas não têm a forma do `BaseModel`:
chave inteira, `TIMESTAMP WITHOUT TIME ZONE` ou `is_active` com outro
sentido.

Parte da receita [Banco de dados](../database.md).

O `BaseModel` fixa três escolhas: `id` UUID, `is_active` com default `True` e
`created_at`/`updated_at` com fuso. Num serviço novo isso é o que você quer.
Num serviço que já tem dezenas de tabelas com `id` inteiro em produção, trocar a chave
significa migrar toda FK e invalidar todo token que carrega o `id` no `sub`.

Por isso o `BaseModel` é uma composição de mixins, e você pode montar só as
colunas que a sua tabela de fato tem:

| Mixin | Colunas | Tipo no banco |
| --- | --- | --- |
| `UUIDPrimaryKeyMixin` | `id: UUID` | `UUID` (PostgreSQL), `CHAR(32)` (SQLite) |
| `IntegerPrimaryKeyMixin` | `id: int` | `SERIAL` (PostgreSQL), `INTEGER` (SQLite) |
| `ActiveFlagMixin` | `is_active: bool` | `BOOLEAN`, default `True` |
| `TimestampMixin` | `created_at`, `updated_at` | `TIMESTAMP WITH TIME ZONE` (`UtcDateTime`) |
| `NaiveTimestampMixin` | `created_at`, `updated_at` | `TIMESTAMP WITHOUT TIME ZONE` (`NaiveUtcDateTime`) |

O `BaseModel` é `UUIDPrimaryKeyMixin + ActiveFlagMixin + TimestampMixin`
sobre `AsyncAttrs` e `DeclarativeBase`. O DDL que ele gera não mudou.

## Chave inteira e timestamp sem fuso

Use quando as tabelas têm `id SERIAL` e guardam UTC em coluna sem fuso.

```python
# src/db/models/order.py

from sqlalchemy import String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tempest_fastapi_sdk.db import IntegerPrimaryKeyMixin, NaiveTimestampMixin


class Base(DeclarativeBase):
    """A base declarativa do serviço, que já existia antes do SDK."""


class OrderModel(IntegerPrimaryKeyMixin, NaiveTimestampMixin, Base):
    """Pedido numa tabela que já está em produção."""

    __tablename__ = "orders"

    code: Mapped[str] = mapped_column(String(32), nullable=False)
```

No PostgreSQL essa tabela sai assim:

```sql
CREATE TABLE orders (
	code VARCHAR(32) NOT NULL,
	id SERIAL NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT timezone('utc', now()) NOT NULL,
	updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT timezone('utc', now()) NOT NULL,
	PRIMARY KEY (id)
)
```

O que cada peça faz:

- **`IntegerPrimaryKeyMixin`** declara `id: Mapped[int]` com
  `autoincrement=True`. O type-checker vê `int` (medido com mypy `--strict` e
  pyright).
- **`NaiveTimestampMixin`** usa `NaiveUtcDateTime`. Valor com fuso UTC
  (`datetime.UTC`, `timezone.utc`) é gravado sem o fuso; valor sem fuso passa
  como está; a leitura devolve sempre `datetime` sem fuso.
- **O default de servidor é UTC mesmo fora de UTC.** `now()` numa coluna sem
  fuso grava o relógio do `TimeZone` da sessão. Por isso o PostgreSQL recebe
  `timezone('utc', now())`: com a sessão em `America/Sao_Paulo`, um
  `INSERT` cru gravou `17:37` enquanto `now()::timestamp` dava `14:37`
  (PostgreSQL 16, asyncpg). No SQLite o default é `CURRENT_TIMESTAMP`, que já
  é UTC.

!!! warning "Fuso diferente de UTC é recusado"
    `NaiveUtcDateTime` não converte `-03:00` para UTC por você: levanta
    `ValueError` (embrulhado em `StatementError` no flush), com a mensagem
    `NaiveUtcDateTime only accepts naive or UTC datetimes`. Converter em
    silêncio esconderia o bug de quem montou o valor no fuso errado.

## Tabela sem `is_active`

Use quando a tabela não tem `is_active`, ou tem com outro default. Deixe o
`ActiveFlagMixin` de fora e declare a coluna como ela é:

```python
# src/db/models/coupon.py

from sqlalchemy import Boolean
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tempest_fastapi_sdk.db import IntegerPrimaryKeyMixin, NaiveTimestampMixin


class Base(DeclarativeBase):
    """A base declarativa do serviço."""


class CouponModel(IntegerPrimaryKeyMixin, NaiveTimestampMixin, Base):
    """Cupom que nasce inativo até a campanha começar."""

    __tablename__ = "coupons"

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
```

`SoftDeleteMixin` (a coluna `deleted_at`) continua independente e compõe com
qualquer um destes.

## O schema de resposta

Use `BaseResponseSchema[int]` quando a chave é inteira. Sem subscript,
`BaseResponseSchema` continua com `id: UUID`:

```python
# src/schemas/order.py

from tempest_fastapi_sdk.schemas import (
    BaseResponseSchema,
    PrimaryKeySchemaMixin,
    TimestampSchemaMixin,
)


class CouponResponseSchema(BaseResponseSchema[int]):
    """Resposta de um cupom: id inteiro, is_active e timestamps."""

    code: str


class OrderResponseSchema(PrimaryKeySchemaMixin[int], TimestampSchemaMixin):
    """Resposta de um pedido, cuja tabela não tem is_active."""

    code: str
```

`TimestampSchemaMixin` normaliza para UTC com fuso depois da validação. Então
o valor sem fuso que sai da coluna vai para o fio com `Z`:
`OrderResponseSchema(id=1, code="A1", created_at=datetime(2024, 1, 1), ...)`
serializa `"created_at":"2024-01-01T00:00:00Z"`.

| Mixin de schema | Campo |
| --- | --- |
| `PrimaryKeySchemaMixin[IdT]` | `id: IdT` (`UUID` sem subscript) |
| `ActiveFlagSchemaMixin` | `is_active: bool` |
| `TimestampSchemaMixin` | `created_at`, `updated_at`, normalizados para UTC |

## O repository

Use `BaseRepository[Model, Response, int]` quando a chave é inteira. O
terceiro parâmetro é o tipo da chave, e o default (`UUID`) mantém
`BaseRepository[Model]` como sempre foi:

```python
# src/db/repositories/order.py

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.db import BaseRepository

from src.db.models.order import OrderModel
from src.schemas.order import OrderResponseSchema


class OrderRepository(BaseRepository[OrderModel, OrderResponseSchema, int]):
    """CRUD de pedidos sobre a tabela com chave inteira."""

    def __init__(self, session: AsyncSession) -> None:
        """Liga o repository ao model de pedidos.

        Args:
            session (AsyncSession): A sessão do request.
        """
        super().__init__(session, model=OrderModel)


async def find_order(session: AsyncSession) -> OrderModel:
    """Busca o pedido 1.

    Args:
        session (AsyncSession): A sessão do request.

    Returns:
        OrderModel: O pedido.
    """
    return await OrderRepository(session).get_by_id(1)
```

- **O model não precisa herdar do `BaseModel`.** O construtor aceita
  qualquer classe mapeada que tenha `id` e `created_at` e recusa o resto
  com `TypeError`, dizendo o que falta (`missing: created_at`).
- **A chave chega às assinaturas.** `get_by_id`, `resolve`, `delete`,
  `delete_batch`, `exists_excluding`, `soft_delete`, `restore` e
  `bulk_upsert(returning_ids=True)` usam o tipo do terceiro parâmetro.
  Com `[..., int]`, mypy `--strict` e pyright recusam `get_by_id(uuid4())`;
  sem ele, recusam `get_by_id(1)`.
- **`soft_delete`/`restore` só existem de fato com `is_active`.** Num model
  sem a coluna, os dois levantam `TypeError` explicando que o model não
  mapeia `is_active`, antes de tocar no banco.
- **Trilha de auditoria continua exigindo `BaseModel`.** `add_audited`,
  `update_audited` e `delete_audited` leem `__audit_redact__` e
  `__secret_columns__`, que só o `BaseModel` declara; num model de fora
  eles levantam `TypeError` e apontam para `record_event`, que não grava
  snapshot e funciona com qualquer model.

## Migrações

O hook `render_enum_types` do Alembic escreve `NaiveUtcDateTime` como
`sa.TIMESTAMP(timezone=False)`, do mesmo jeito que já escrevia `UtcDateTime`
como `sa.TIMESTAMP(timezone=True)`. A migração gerada não importa nada do SDK.

## Recap

- `BaseModel` não mudou: é a composição de `UUIDPrimaryKeyMixin`,
  `ActiveFlagMixin` e `TimestampMixin`.
- Banco existente compõe só o que tem: `IntegerPrimaryKeyMixin` para
  `SERIAL`, `NaiveTimestampMixin` para `TIMESTAMP WITHOUT TIME ZONE`, e
  `is_active` declarado à mão quando o sentido é outro.
- `NaiveUtcDateTime` grava UTC sem fuso, lê sem fuso e recusa outro fuso.
- `BaseResponseSchema[int]` para chave inteira; os mixins de schema para
  tabela sem `is_active`.
- `BaseRepository[Model, Response, int]` faz CRUD, paginação e upsert
  sobre model de fora do `BaseModel`, com a chave tipada.

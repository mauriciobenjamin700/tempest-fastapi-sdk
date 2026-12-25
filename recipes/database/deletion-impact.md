# Impacto de uma exclusão

Use quando a tela precisa dizer, **antes** de confirmar, "apaga 3 itens e
desvincula 1 anotação" ou "não pode ser excluído: há 1 entrega".

Parte da receita [Banco de dados](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/database.md).

Contar isso à mão pede uma query por tabela filha, e a tabela criada no mês que
vem fica de fora sem nenhum aviso. O `deletion_impact` lê as chaves
estrangeiras da `MetaData` e os `relationship()` do model: uma tabela nova com
chave para o registro entra na conta sozinha, com ou sem model mapeado.

## Um exemplo que roda

Use este bloco para ver a resposta inteira. Salve como `impact.py`, instale com
`uv add "tempest-fastapi-sdk[sqlite]"` e rode com `uv run python impact.py`.

```python
# impact.py

import asyncio
from uuid import UUID

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.db import DeletionImpact, deletion_impact


class OrderModel(BaseModel):
    """Pedido que a tela quer excluir."""

    __tablename__ = "orders"


class OrderItemModel(BaseModel):
    """Vai junto com o pedido."""

    __tablename__ = "order_items"

    order_id: Mapped[UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE")
    )


class NoteModel(BaseModel):
    """Fica, sem o pedido."""

    __tablename__ = "notes"

    order_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("orders.id", ondelete="SET NULL")
    )


class ShipmentModel(BaseModel):
    """Impede a exclusão."""

    __tablename__ = "shipments"

    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"))


async def main() -> None:
    """Cria um pedido com filhas e mostra o impacto de excluí-lo."""
    db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables(BaseModel.metadata)
    async with db.get_session_context() as session:
        order: OrderModel = OrderModel()
        session.add(order)
        await session.flush()
        session.add_all([OrderItemModel(order_id=order.id) for _ in range(3)])
        session.add_all([NoteModel(order_id=order.id), ShipmentModel(order_id=order.id)])
        await session.commit()

        impact: DeletionImpact = await deletion_impact(session, OrderModel, order.id)
        print(impact.deleted)
        print(impact.detached)
        print(impact.blocking)
        print(impact.blocked)
    await db.disconnect()


asyncio.run(main())
```

```text
{'order_items': 3}
{'notes': 1}
{'shipments': 1}
True
```

- **`deleted`**: linhas que somem junto. O próprio registro não entra.
- **`detached`**: linhas que ficam e perdem a referência.
- **`blocking`**: linhas que fazem a exclusão falhar. `blocked` é `True` quando
  há alguma, e aí nada é apagado: `deleted` e `detached` dizem o que
  aconteceria depois de tirar essas linhas do caminho.

Cada linha é contada **uma vez**. Se um caminho desvincula e outro apaga, ela
está em `deleted`; se bloqueia, está só em `blocking`. A chave é o nome da
tabela: o rótulo da tela ("itens", "anotações") é do seu serviço.

Registro que não existe levanta `NotFoundException` (404). Chave primária
composta vai como tupla: `deletion_impact(session, SeatModel, (1, 12))`.

## Diga como você exclui

Use esta seção para escolher o `orm_cascade`: as duas formas de excluir **não
alcançam as mesmas linhas**.

| Você exclui com | Passe | O que vale |
| --- | --- | --- |
| `repository.delete`, `delete_batch`, `delete_many` | nada (`orm_cascade=False`) | só o `ON DELETE` de cada chave |
| `session.delete(instancia)`, `repository.delete_audited` | `orm_cascade=True` | os `relationship()` primeiro, as chaves no que sobrar |

O `repository.delete` roda um `DELETE` direto, e o SQLAlchemy não aplica
`relationship(cascade=...)` nele. Com `cascade="all, delete-orphan"` e uma chave
sem `ondelete`, a mesma filha é bloqueio numa forma e vai junto na outra:

```python
from uuid import UUID

from sqlalchemy import ForeignKey
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.db import DeletionImpact, deletion_impact


class ShelfModel(BaseModel):
    """Estante que é dona dos livros só no mapper."""

    __tablename__ = "shelves"

    books: Mapped[list["BookModel"]] = relationship(cascade="all, delete-orphan")


class BookModel(BaseModel):
    """Livro cuja chave não declara `ondelete`."""

    __tablename__ = "books"

    shelf_id: Mapped[UUID] = mapped_column(ForeignKey("shelves.id"))


async def compare(session: AsyncSession, shelf_id: UUID) -> None:
    """Mostra as duas respostas para uma estante com 2 livros."""
    by_statement: DeletionImpact = await deletion_impact(session, ShelfModel, shelf_id)
    by_session: DeletionImpact = await deletion_impact(
        session, ShelfModel, shelf_id, orm_cascade=True
    )
    print(by_statement.blocking)  # {'books': 2}
    print(by_session.deleted)  # {'books': 2}
```

Com `orm_cascade=True`, estas combinações costumam surpreender:

| `relationship()` | Chave | Resultado |
| --- | --- | --- |
| sem `cascade` nem `passive_deletes` | `CASCADE`, coluna que aceita nulo | **desvincula**: o ORM grava `NULL` antes do `DELETE` |
| sem `cascade` nem `passive_deletes` | `CASCADE`, coluna `NOT NULL` | **bloqueia**: o `NULL` é recusado |
| `passive_deletes=True` ou `"all"` | qualquer | a chave decide |
| `viewonly=True` | qualquer | a chave decide |

## O que a contagem inclui

Use esta seção para conferir se o número da tela é o que você espera.

- **Linha com soft delete conta.** A exclusão física alcança também o que já
  tinha `deleted_at` ou `is_active=False`, então ela entra no número. Não há
  contagem separada.
- **O que está pendente na sessão não conta.** A leitura não dispara `flush` nem
  carrega entidade. Se você acabou de dar `session.add(...)`, rode
  `await session.flush()` antes.
- **Coleção já carregada não é olhada.** Com `passive_deletes=True` e `cascade`, o
  ORM apaga também as filhas que já estavam em memória; a previsão supõe a coleção
  não carregada.
- **O tenant não é conferido.** Num serviço multi-tenant, busque o registro pelo
  `TenantScopedRepository` antes: a função conta para qualquer `id` que exista.
- **Trigger seu não conta**, nem chave que existe no banco e não na `MetaData`.

!!! warning "É uma previsão, não uma trava"
    Entre a contagem e a exclusão, outra transação pode criar uma filha. Trate
    também a recusa do banco, com o `delete_conflict_exception` do
    [repository](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/database/repository.md).

## Quando a ordem do banco decide

Use esta seção se `blocking` trouxe uma linha que você esperava ver em
`deleted`.

Uma linha pode ir junto por uma chave e, por outra, impedir a exclusão: o item
que some com o pedido e aponta para um produto, quando pedido e produto somem
com a empresa. Se o item já tiver sido apagado quando o banco confere o produto,
passa; se não, a exclusão é recusada. A ordem é a de criação das chaves no
banco, e o `deletion_impact` a lê do catálogo:

| Chave que segura a linha | PostgreSQL | SQLite |
| --- | --- | --- |
| `RESTRICT` | depende da ordem | depende da ordem |
| sem `ondelete` (`NO ACTION`) | depende da ordem | confere no fim do comando: passa |
| `NO ACTION` com `DEFERRABLE INITIALLY DEFERRED` | confere no `COMMIT`: passa | confere no `COMMIT`: passa |

!!! tip "Para não depender da ordem"
    Declare `ondelete="CASCADE"` também na segunda chave, ou use
    `deferrable=True, initially="DEFERRED"` nela.

Com `orm_cascade=True`, o SQLAlchemy ordena os `DELETE` pelos `relationship()`,
não pelas chaves. Duas filhas apagadas pelo ORM e ligadas entre si só por uma
chave, sem `relationship()`, entram em `blocking` mesmo quando a ordem acabaria
dando certo. Declarar o `relationship()` resolve nos dois lugares.

## Custo

Use esta seção antes de chamar isto numa listagem.

São leituras em blocos, só de chave primária: até 5 000 parâmetros por comando.
Cada linha alcançada ocupa uma chave em memória, então um registro com centenas
de milhares de filhas custa segundos. Chame na tela de confirmação de **um**
registro, não em cada linha de uma lista.

Só PostgreSQL e SQLite são testados. O SQLite precisa das chaves ligadas, que é
o padrão do `AsyncDatabaseManager`.

## Recap

- `deletion_impact(session, Model, id)` devolve `deleted`, `detached`,
  `blocking` e `blocked`, por tabela, sem escrever nada.
- Passe `orm_cascade=True` se a exclusão é por `session.delete` ou
  `delete_audited`; o padrão é o que o `repository.delete` faz.
- Soft delete entra na conta; o que está pendente na sessão, não.
- Para exportar ou apagar os dados de um titular (LGPD), use o
  [`SubjectGraph`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/subject-data.md).

---
description: "Use para gravar muitas linhas de uma vez no repository, inserção idempotente com ON CONFLICT DO NOTHING e criar-ou-devolver por chave natural."
---

# 5. Operações em lote

Use para gravar muitas linhas de uma vez, mantendo ou contornando a unit-of-work, inclusive inserção idempotente (ON CONFLICT DO NOTHING).

Parte da receita [Banco de dados](../database.md).

Para volume, o ORM linha-a-linha é caro. O repository oferece duas
famílias: as que **mantêm** a unit-of-work (instâncias atualizadas de
volta) e as que a **contornam** (uma única instrução, sem refresh).

```python
import asyncio

from tempest_fastapi_sdk import BaseRepository

from db_setup import db
from src.db.models import UserModel


async def main() -> None:
    """Run this example."""
    m1, m2, m3 = (UserModel(name=n, email=f"{n}@x.com") for n in "abc")
    async with db.get_session_context() as session:
        repository = BaseRepository(session, model=UserModel)
        # Mantém a UoW — instâncias anexadas e atualizadas
        created = await repository.add_all([m1, m2, m3])      # vários INSERTs, 1 tx
        u1, u2 = created[0], created[1]
        updated = await repository.update_many([u1, u2])      # vários UPDATEs, 1 tx

        # Contorna a UoW — uma instrução, escala melhor (>= 50 linhas)
        n = await repository.bulk_create_values([
            {"name": "A", "email": "a@x.com", "password_hash": "..."},
            {"name": "B", "email": "b@x.com", "password_hash": "..."},
        ])  # INSERT ... VALUES (...), (...) — devolve nº de linhas

        n = await repository.bulk_update(
            filters={"is_active": False},
            values={"is_active": True},
        )  # UPDATE ... WHERE — devolve nº de linhas afetadas

        n = await repository.bulk_upsert(
            rows=[{"sku": "ABC", "price": 10}, {"sku": "DEF", "price": 20}],
            conflict_columns=["sku"],          # precisa de índice UNIQUE
            update_columns=["price"],          # None = atualiza tudo menos PK + conflito
        )  # INSERT ... ON CONFLICT DO UPDATE — Postgres e SQLite


asyncio.run(main())
```

!!! warning "`bulk_update` recusa filtro vazio"
    Passar `filters={}` levanta `ValueError` — é a trava contra um UPDATE
    acidental na tabela inteira. Para realmente atualizar todas as linhas,
    passe uma condição explícita sempre verdadeira.

!!! danger "`bulk_*` não atualiza a sessão"
    `bulk_create_values`, `bulk_update` e `bulk_upsert` emitem uma
    instrução crua e **não** refrescam nem anexam instâncias à sessão.
    Use quando você não precisa dos objetos ORM de volta. Se precisar das
    instâncias, use `add_all` / `update_many`.

!!! note "`bulk_upsert` é específico de dialeto"
    Postgres e SQLite têm upsert nativo. Outros dialetos levantam
    `NotImplementedError` — caia para um loop `SELECT FOR UPDATE` +
    `UPDATE`.

!!! tip "Atualizar só as linhas que você pode tocar"
    `conflict_where=PedidoModel.owner_id == user_id` vira o `WHERE` do
    `DO UPDATE`. Uma linha existente que não atende à condição fica intacta e
    não volta em `returning="rows"` nem `"ids"`. É assim que o
    [sync offline](../offline-sync.md) recusa um `id` de outra conta.

## Inserção idempotente (ON CONFLICT DO NOTHING)

Às vezes o conflito **é o caso esperado**. Pense numa rotina que
materializa as ocorrências de uma tarefa (`unique(task, occurs_on)`),
chamada pela rota e por uma varredura, às vezes ao mesmo tempo: cada
rodada tenta inserir as mesmas linhas, e o que você quer é criar só as
que faltam — sem duplicar, sem falhar e sem desfazer a transação de quem
chamou.

`on_conflict="nothing"` gera `INSERT ... ON CONFLICT (...) DO NOTHING`: a
linha que já existe fica intacta e a nova é descartada pelo próprio banco.

```python
import asyncio
from datetime import date
from uuid import UUID

from sqlalchemy import Date, String, UniqueConstraint
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.pool import StaticPool
from tempest_fastapi_sdk import BaseModel, BaseRepository


class OccurrenceModel(BaseModel):
    """One occurrence of a task on a given day."""

    __tablename__ = "occurrences"
    __table_args__ = (UniqueConstraint("task", "occurs_on"),)

    task: Mapped[str] = mapped_column(String(32))
    occurs_on: Mapped[date] = mapped_column(Date)


def occurrences(*days: int) -> list[dict[str, object]]:
    """Build one row per day of October 2026 for the task ``math``."""
    return [{"task": "math", "occurs_on": date(2026, 10, day)} for day in days]


async def main() -> None:
    """Materialize the same occurrences twice and see what each call created."""
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)

    async with AsyncSession(engine) as session:
        repository = BaseRepository(session, model=OccurrenceModel)

        created: int = await repository.bulk_upsert(
            occurrences(1, 2, 3),
            conflict_columns=["task", "occurs_on"],
            on_conflict="nothing",
        )
        print("first round:", created)

        again: int = await repository.bulk_upsert(
            occurrences(1, 2, 3),
            conflict_columns=["task", "occurs_on"],
            on_conflict="nothing",
        )
        print("same rows again:", again)

        new_ids: list[UUID] = await repository.bulk_upsert(
            occurrences(3, 4, 5),
            conflict_columns=["task", "occurs_on"],
            on_conflict="nothing",
            returning_ids=True,
        )
        print("ids created:", len(new_ids))
        print("rows in the table:", await repository.count())

    await engine.dispose()


asyncio.run(main())
```

Rodando, a saída é:

```text
first round: 3
same rows again: 0
ids created: 2
rows in the table: 5
```

Pedaço por pedaço:

* **O retorno é o número de linhas realmente inseridas.** Ele vem do
  `RETURNING` da chave primária, não do `rowcount` do driver, então a
  segunda rodada devolve `0` de verdade.
* **`returning_ids=True` devolve os `id`s criados** (`list[UUID]`) em vez
  da contagem. É o que você usa para publicar um evento por linha nova: só
  as linhas desta chamada aparecem, nunca as que já existiam. A ordem é a
  do banco, não a de `rows`.
* **Nenhum rollback.** O conflito é resolvido pelo banco, sem exceção, então
  um `repository.transaction()` aberto em volta continua inteiro.
* **Concorrência.** Duas sessões inserindo as mesmas chaves não duplicam nem
  falham: a segunda espera o `COMMIT` da primeira e pula as chaves que ela
  criou. Medido no PostgreSQL 16 e no SQLite 3.47
  (`tests/db/test_bulk_upsert_conflict.py`).

!!! warning "Só o conflito em `conflict_columns` é ignorado"
    Violação de **outra** constraint (outro índice único, chave
    estrangeira, `NOT NULL`) continua levantando a exceção de conflito do
    repository, como em `bulk_create_values`.

!!! note "`update_columns` não combina com `on_conflict='nothing'`"
    Passar `update_columns` não vazio com `on_conflict="nothing"` levanta
    `ValueError`: a lista seria ignorada, e quase sempre é chamada errada.
    O inverso também: `on_conflict="update"` sem coluna para atualizar
    (`update_columns=[]`) levanta `ValueError` apontando para `"nothing"`.

??? info "O que o número significa em cada modo"
    | Chamada | Retorno |
    | --- | --- |
    | `on_conflict="update"` (padrão) | `rowcount` do driver: inseridas **+** atualizadas (no PostgreSQL e no SQLite, uma linha em conflito conta uma vez) |
    | `on_conflict="nothing"` | só as inseridas, contadas pelo `RETURNING` (`0` quando todas já existiam) |
    | `returning_ids=True` com `"nothing"` | os `id`s criados |
    | `returning_ids=True` com `"update"` | os `id`s inseridos **ou** atualizados — nenhum dos dois dialetos separa os dois de forma portátil |

    `bulk_create_values` devolve o `rowcount` do driver. Um `0` real chega
    como `0`; só um driver que responde `-1` (contagem desconhecida) cai
    para `len(rows)`.

## Criar ou devolver a que já existe (`get_or_create` / `add_or_return`)

Use quando uma linha tem chave natural (favoritar uma rota, vínculo N:N, tag
por nome, contador por dia) e você quer a linha de volta nos dois casos:
criada agora ou já existente. Dizer qual dos dois aconteceu é o que deixa
você devolver `201` em vez de `200`, ou publicar o evento uma vez só.

As saídas óbvias falham de jeitos diferentes. `first()` seguido de `add()`
corre: duas requisições passam pelo `first()`, e a segunda cai no conflito
(`409`). E o `bulk_upsert` com `on_conflict="nothing"` não devolve a linha
existente:

!!! warning "O `RETURNING` do `DO NOTHING` só traz linha inserida"
    `bulk_upsert([...], on_conflict="nothing", returning="rows")` devolve
    `[]` quando a chave já existe: o banco descartou a linha nova e não tem
    o que devolver. Com `on_conflict="update"` a linha volta, mas à custa de
    um `UPDATE` na existente (trava a linha, dispara `onupdate` e trigger) e
    sem dizer se ela foi criada. Os dois métodos abaixo existem para isso.

`get_or_create` recebe os valores num `dict`, como o `bulk_upsert`;
`add_or_return` recebe a instância do model, como o `add`. Os dois devolvem
`(linha, created)`:

```python
import asyncio

from sqlalchemy import String, UniqueConstraint
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.pool import StaticPool
from tempest_fastapi_sdk import BaseModel, BaseRepository


class FavoriteModel(BaseModel):
    """A route a user marked as favorite, once per pair."""

    __tablename__ = "favorites"
    __table_args__ = (UniqueConstraint("user_id", "route_id"),)

    user_id: Mapped[str] = mapped_column(String(32))
    route_id: Mapped[str] = mapped_column(String(32))
    nickname: Mapped[str | None] = mapped_column(String(32), nullable=True)


async def main() -> None:
    """Favorite the same route twice, by dict and by instance."""
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)

    async with AsyncSession(engine) as session:
        repository = BaseRepository(session, model=FavoriteModel)

        favorite, created = await repository.get_or_create(
            {"user_id": "ana", "route_id": "r-10"},
            conflict_columns=["user_id", "route_id"],
            defaults={"nickname": "home"},
        )
        print("first call:", created, favorite.nickname)

        again, created = await repository.get_or_create(
            {"user_id": "ana", "route_id": "r-10"},
            conflict_columns=["user_id", "route_id"],
            defaults={"nickname": "work"},
        )
        print("second call:", created, again.nickname, again.id == favorite.id)

        incoming = FavoriteModel(user_id="ana", route_id="r-10", nickname="gym")
        stored, created = await repository.add_or_return(incoming)
        print("add_or_return:", created, stored.nickname, stored is incoming)
        print("incoming left in the session:", incoming in session)
        print("rows in the table:", await repository.count())

    await engine.dispose()


asyncio.run(main())
```

Rodando, a saída é:

```text
first call: True home
second call: False home True
add_or_return: False home False
incoming left in the session: False
rows in the table: 1
```

Pedaço por pedaço:

* **Uma instrução decide.** Os dois métodos rodam
  `INSERT ... ON CONFLICT (...) DO NOTHING RETURNING *`. Se a linha volta,
  ela foi criada (`created=True`). Se não volta, um `SELECT` pela chave lê a
  existente (`created=False`).
* **A linha existente não é escrita.** Nenhum `UPDATE`: o `updated_at` não
  muda, o `nickname` que chegou (`"work"`, `"gym"`) é ignorado, e `defaults`
  só entra na linha criada. Para reescrever a linha, use `bulk_upsert` com
  `on_conflict="update"`.
* **Concorrência.** Duas sessões com a mesma chave criam uma linha só, sem
  exceção: a segunda espera o `COMMIT` da primeira, pula o insert e lê a
  linha. Uma recebe `created=True`, a outra `created=False`. Coberto no
  PostgreSQL 16 e no SQLite (arquivo) por
  `tests/db/get_or_create/test_get_or_create.py` e
  `tests/db/get_or_create/test_add_or_return.py`, que rodam com
  `make test-docker`.
* **A instância de volta vem carregada.** Depois do commit, ler um atributo
  não dispara lazy load (`MissingGreenlet`), nos dois casos.
* **`commit=False` entra na sua transação**, como no `bulk_upsert`: dentro
  de `repository.transaction()`, a linha é gravada quando o bloco fecha.
* **`TenantScopedRepository` também tem os dois.** O tenant entra no insert
  e no filtro do `SELECT`, então uma linha de outro tenant com a mesma chave
  nunca é devolvida: se a constraint não inclui o tenant, o método levanta a
  exceção de conflito do repository.

!!! tip "`dict` ou instância?"
    Tem os valores soltos (vindos de um payload, de uma chave composta)?
    `get_or_create(values, conflict_columns=..., defaults=...)`. Já montou a
    instância (`map_to_model`, um schema, uma fábrica)? `add_or_return(model)`.
    No `add_or_return`, `conflict_columns` é opcional: ele usa a única
    `UniqueConstraint` (ou coluna `unique=True`) fora da chave primária.
    Sem nenhuma, ou com mais de uma, levanta `ValueError` pedindo
    `conflict_columns` explícito, em vez de escolher.

!!! danger "No `add_or_return`, use sempre a instância devolvida"
    A instância que você passou **nunca** entra na sessão. Com
    `created=False`, ela é descartada: o que vale é a linha do banco que o
    método devolveu, e os valores diferentes da sua instância não são
    aplicados. É isso que impede o próximo flush de tentar inseri-la de novo
    e cair no conflito que o método existe para evitar.

!!! warning "Só o conflito em `conflict_columns` é resolvido"
    Violação de outra constraint (outro índice único, chave estrangeira,
    `NOT NULL`) levanta a exceção de conflito do repository, como no `add`.
    `conflict_columns` precisa casar com uma constraint `UNIQUE` (ou índice
    único) completa, como o `ON CONFLICT` exige.

## Upsert com expressão, linhas de volta e dentro de transação

Use quando copiar o valor que chegou não basta: um contador que soma, um
nível que escala, a linha atualizada de volta, ou o upsert como um passo de
uma transação maior.

- `set_` substitui `update_columns` e aceita expressão SQL. Quando a
  expressão precisa do valor que chegou, passe uma função: ela recebe o
  `excluded` e devolve o mapeamento.
- `returning="rows"` devolve as instâncias do model, inseridas **ou**
  atualizadas. `"ids"` e `"count"` são os modos que já existiam
  (`returning_ids=True`/`False`).
- `commit=False` só faz flush, e o commit fica com quem chamou.
- `dialect_insert(session, Model)` é o `insert` do PostgreSQL ou do SQLite,
  escolhido pelo dialeto da sessão. Ele serve para o que o `bulk_upsert` não
  cobre, como `ON CONFLICT DO NOTHING` de uma linha só, com `RETURNING` para
  saber se ela foi inserida.

```python
import asyncio

from typing import Any

from sqlalchemy import String, case
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.pool import StaticPool
from sqlalchemy.sql.base import ReadOnlyColumnCollection
from tempest_fastapi_sdk import BaseModel, BaseRepository
from tempest_fastapi_sdk.db import dialect_insert


class ErrorCountModel(BaseModel):
    """How many times an error fingerprint was seen."""

    __tablename__ = "error_counts"

    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    occurrences: Mapped[int] = mapped_column(default=1)
    level: Mapped[str] = mapped_column(String(16), default="warning")


def bump(excluded: ReadOnlyColumnCollection[str, Any]) -> dict[str, object]:
    """Add the incoming count and escalate to ``error`` from the third hit."""
    return {
        "occurrences": ErrorCountModel.occurrences + excluded.occurrences,
        "level": case(
            (ErrorCountModel.occurrences >= 2, "error"),
            else_=ErrorCountModel.level,
        ),
    }


async def main() -> None:
    """Count the same error three times, then insert one inside a transaction."""
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)

    async with AsyncSession(engine) as session:
        repository = BaseRepository(session, model=ErrorCountModel)

        for _ in range(3):
            rows: list[ErrorCountModel] = await repository.bulk_upsert(
                [{"fingerprint": "boom", "occurrences": 1}],
                conflict_columns=["fingerprint"],
                set_=bump,
                returning="rows",
            )
        print("after three hits:", rows[0].occurrences, rows[0].level)


    async with AsyncSession(engine) as session, session.begin():
        repository = BaseRepository(session, model=ErrorCountModel)
        await repository.bulk_upsert(
            [{"fingerprint": "quiet"}],
            conflict_columns=["fingerprint"],
            on_conflict="nothing",
            commit=False,
        )
        stmt = (
            dialect_insert(session, ErrorCountModel)
            .values(fingerprint="quiet")
            .on_conflict_do_nothing(index_elements=["fingerprint"])
            .returning(ErrorCountModel.id)
        )
        inserted = (await session.execute(stmt)).scalar_one_or_none()
        print("second insert of 'quiet' created a row:", inserted is not None)
        print("rows inside the transaction:", await repository.count())

    await engine.dispose()


asyncio.run(main())
```

Rodando, a saída é:

```text
after three hits: 3 error
second insert of 'quiet' created a row: False
rows inside the transaction: 2
```

Pedaço por pedaço:

* **A função de `set_` roda uma vez, com o `excluded` do statement.**
  `ErrorCountModel.occurrences` é o valor que está na tabela, e
  `excluded.occurrences` é o que chegou. O `case` lê o valor de antes da
  atualização, então o nível vira `error` no terceiro hit.
* **`returning="rows"` devolve a linha já atualizada.** Uma instância que já
  estava na sessão recebe os valores novos (`populate_existing`). Depois do
  commit, que expira as instâncias, elas são recarregadas com um único
  `SELECT ... IN`; por isso ler `rows[0].occurrences` fora dele não dá
  `MissingGreenlet`.
* **`commit=False` entra na transação de quem chama.** O
  `session.begin()` em volta é quem faz o commit (ou o rollback). O
  comportamento é o de um repository criado com `autocommit=False`, só que
  para esta chamada.
* **`dialect_insert` não executa nada.** Você monta o statement com
  `on_conflict_do_nothing`/`on_conflict_do_update` e `.returning(...)`,
  que existem nos dois dialetos, e executa na sessão. O mesmo código foi
  medido em PostgreSQL 16 e SQLite (`tests/db/test_dialect_insert.py`).
  Outro dialeto levanta `NotImplementedError`.

!!! note "`set_` não combina com `update_columns` nem com `"nothing"`"
    Passar os dois levanta `ValueError`, e `returning` junto com
    `returning_ids=True` também.

**Recap:** `add_all`/`update_many` quando você quer as instâncias de
volta; `bulk_*` quando quer throughput. Filtro vazio em `bulk_update` é
erro proposital. Conflito esperado é `bulk_upsert(on_conflict="nothing")`,
com `returning_ids=True` quando você precisa saber quais linhas nasceram.
Contador e escalonamento são `set_` com expressão; `returning="rows"` traz
a linha atualizada; `commit=False` põe o upsert na sua transação; e
`dialect_insert` cobre o `ON CONFLICT` que o `bulk_upsert` não monta.
Linha por chave natural, criada ou já existente, é `get_or_create` (`dict`)
ou `add_or_return` (instância), que devolvem `(linha, created)` sem
`UPDATE`.

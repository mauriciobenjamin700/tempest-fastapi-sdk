---
description: "Use para testar repository em banco SQLite, usar os helpers de `tempest_fastapi_sdk.testing` (chave estrangeira, sessões sobrepostas) e `ModelFactory` + `seq`."
---

# Testes: banco, helpers e factories

Índice: [Testes](../testing.md).

## Testar um repository com banco em memória

Use quando o teste fala com o repository direto, sem HTTP e sem lifespan:
um `AsyncDatabaseManager` em memória por teste, com as tabelas criadas pelo
metadata.

```python
# tests/repositories/conftest.py
from collections.abc import AsyncGenerator

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager

import src.db.models  # noqa: F401 — side-effect: registers every model on BaseModel.metadata


@pytest_asyncio.fixture
async def db() -> AsyncGenerator[AsyncDatabaseManager, None]:
    """Fresh in-memory DB per test."""
    manager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await manager.connect()
    await manager.create_tables()
    try:
        yield manager
    finally:
        await manager.drop_tables()
        await manager.disconnect()


@pytest_asyncio.fixture
async def session(db: AsyncDatabaseManager) -> AsyncGenerator[AsyncSession, None]:
    """Managed session bound to the in-memory DB."""
    async for s in db.session_dependency():
        yield s
```

Aqui o `:memory:` serve: quem cria as tabelas é o `create_tables()` na mesma
conexão, não uma migração.

### O teste do repository

```python
# tests/repositories/test_user.py
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.exceptions import UserNotFoundError
from src.db.models import UserModel
from src.db.repositories import UserRepository


class TestUserRepository:
    async def test_get_by_email_raises_when_missing(
        self, session: AsyncSession
    ) -> None:
        repo = UserRepository(session)
        with pytest.raises(UserNotFoundError):
            await repo.get({"email": "ghost@example.com"})

    async def test_add_and_get(self, session: AsyncSession) -> None:
        repo = UserRepository(session)
        user = await repo.add(
            UserModel(
                email="ana@example.com",
                name="Ana",
                hashed_password="<bcrypt-hash>",
            )
        )
        loaded = await repo.get_by_id(user.id)
        assert loaded.email == "ana@example.com"
```

!!! warning "Campos do `BaseUserModel`"
    O modelo abstrato `BaseUserModel` declara as colunas **`email`**, **`hashed_password`**, **`is_admin`**, **`last_login_at`** e **`email_verified_at`**, além de herdar **`id`**, **`is_active`**, **`created_at`** e **`updated_at`** do `BaseModel`. A coluna **`name`** usada nos exemplos **não** faz parte do `BaseUserModel` — ela é adicionada pelo próprio `UserModel` do projeto. Os campos não-default (`email` + `hashed_password`) são `nullable=False`, então omitir qualquer um deles dispara `IntegrityError` no flush. Note também que a coluna se chama **`hashed_password`** — não `password_hash`.

## Helpers de `tempest_fastapi_sdk.testing`

`tempest_fastapi_sdk.testing` traz helpers agnósticos de framework que não exigem que o `pytest` seja importável — embrulhe-os em `@pytest.fixture` dentro do `conftest.py` do projeto consumidor. Úteis quando um teste não precisa de um `AsyncDatabaseManager` completo (sem `lifespan`, sem probes de health-check).

| Helper | Assinatura | Propósito |
| --- | --- | --- |
| `create_test_engine` | `(database_url="sqlite+aiosqlite:///:memory:", *, echo=False, foreign_keys=True) -> AsyncEngine` | Constrói um `AsyncEngine` descartável (StaticPool quando in-memory); em SQLite confere chave estrangeira e aplica o savepoint do manager. |
| `create_test_session_factory` | `(engine) -> async_sessionmaker[AsyncSession]` | Constrói um `sessionmaker` vinculado ao engine (`expire_on_commit=False`). |
| `init_test_metadata` | `async (engine, metadata=None) -> None` | Cria todas as tabelas (default `BaseModel.metadata`). |
| `drop_test_metadata` | `async (engine, metadata=None) -> None` | Apaga todas as tabelas. |
| `make_test_database` | `async (database_url=..., *, metadata=None) -> AsyncIterator[async_sessionmaker[AsyncSession]]` | Context manager — entrega uma **session factory** num DB recém-criado, apaga e descarta na saída. |
| `make_test_session` | `async (database_url=..., *, metadata=None) -> AsyncIterator[AsyncSession]` | Context manager — entrega **um `AsyncSession`** em cima de um `make_test_database` novo. |

```python
# tests/conftest.py
from collections.abc import AsyncGenerator

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tempest_fastapi_sdk.testing import make_test_database, make_test_session


@pytest_asyncio.fixture
async def session_factory() -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    """Yield a session factory backed by a fresh in-memory DB per test."""
    async with make_test_database() as factory:
        yield factory


@pytest_asyncio.fixture
async def session() -> AsyncGenerator[AsyncSession, None]:
    """Yield a single AsyncSession backed by a fresh in-memory DB."""
    async with make_test_session() as s:
        yield s
```

Use o context manager `make_test_session()` para testes ad-hoc que não precisam de fixture compartilhada:

```python
from tempest_fastapi_sdk.testing import make_test_session

from src.db.models import UserModel
from src.db.repositories import UserRepository


async def test_repo_directly() -> None:
    async with make_test_session() as session:
        repo = UserRepository(session)
        await repo.add(
            UserModel(
                email="ana@example.com",
                name="Ana",
                hashed_password="<bcrypt-hash>",
            )
        )
        assert await repo.count() == 1
```

!!! warning "`test_session` e `test_database` viraram `make_test_session` e `make_test_database`"
    O pytest coleta como teste **toda função importada** num módulo de teste
    cujo nome comece com `test`. Com os nomes antigos, um
    `from tempest_fastapi_sdk.testing import test_session` fazia a suíte
    ganhar um item fantasma, `test_x.py::test_session`, que "passava" sem
    testar nada e emitia `PytestReturnNotNoneWarning` — falha de verdade em
    quem roda com `-W error` ou `filterwarnings = ["error"]`.

    Os nomes antigos continuam importáveis como alias deprecado: cada
    chamada emite `DeprecationWarning`, e os dois carregam `__test__ = False`,
    então o pytest não os coleta mais. Troque o import pelo nome novo; o
    alias sai numa versão futura.

### O engine de teste confere chave estrangeira

`create_test_engine` — e com ele `make_test_database` e `make_test_session` — monta o
engine SQLite com a mesma configuração do `AsyncDatabaseManager`, menos o WAL:

- **chave estrangeira conferida** (`PRAGMA foreign_keys=ON` em toda
  conexão): filho órfão levanta `IntegrityError` e `ON DELETE CASCADE` apaga
  os filhos, como no PostgreSQL;
- **savepoint de verdade**: um `begin_nested()` que sai limpo não comita a
  transação de fora (antes, o `RELEASE SAVEPOINT` virava o commit final no
  SQLite).

Consequência prática: **teste que grava um filho semeia o pai antes.** Um
`user_id=uuid4()` solto, que antes passava no SQLite e falharia no
PostgreSQL, agora falha aqui também:

```python
import pytest
from sqlalchemy import ForeignKey
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tempest_fastapi_sdk.testing import make_test_session


class Base(DeclarativeBase):
    """Base declarativa só deste exemplo."""


class Org(Base):
    """Organização: a linha pai."""

    __tablename__ = "orgs"

    id: Mapped[int] = mapped_column(primary_key=True)


class Member(Base):
    """Membro de uma organização."""

    __tablename__ = "members"

    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"))


async def test_member_needs_an_existing_org() -> None:
    async with make_test_session(metadata=Base.metadata) as session:
        session.add(Member(id=1, org_id=999))
        with pytest.raises(IntegrityError, match="FOREIGN KEY"):
            await session.commit()


async def test_member_of_a_seeded_org() -> None:
    async with make_test_session(metadata=Base.metadata) as session:
        session.add(Org(id=1))
        await session.flush()
        session.add(Member(id=1, org_id=1))
        await session.commit()
        assert await session.get(Member, 1) is not None
```

O `flush()` depois do pai importa quando os dois models não têm
`relationship()`: sem ele, o unit of work do SQLAlchemy manda os INSERTs na
ordem do `add`, e o do filho pode sair primeiro.

Para desligar — fixture que reproduz de propósito um banco legado com órfão:

```python
from sqlalchemy.ext.asyncio import AsyncEngine

from tempest_fastapi_sdk.testing import create_test_engine

engine: AsyncEngine = create_test_engine(foreign_keys=False)
```

!!! note "Só vale para SQLite"
    `foreign_keys` só vale para SQLite. Com a URL de outro backend o engine
    sai sem listener nenhum — o PostgreSQL sempre confere a chave.

### Sessões que se sobrepõem pedem banco em arquivo

O `create_test_engine()` sem URL — e com ele `make_test_database` e
`make_test_session` — usa SQLite em memória com `StaticPool`: **toda sessão
recebe a mesma conexão**. É isso que deixa uma sessão ver o que a anterior
comitou. E é também por isso que duas sessões com transações abertas ao mesmo
tempo não ficam isoladas: a segunda a gravar falha com
`OperationalError: cannot start a transaction within a transaction` (com um
`create_async_engine` puro sobre `:memory:` é pior — a gravação some sem
erro). Medido em `tests/testing/test_database_sessions.py`.

Teste em que as sessões se sobrepõem — `asyncio.gather`, uma task rodando ao
lado do corpo do teste, duas requisições em voo — passa uma URL de arquivo no
`tmp_path`, que dá uma conexão por sessão:

```python
import asyncio
from pathlib import Path

from sqlalchemy import String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tempest_fastapi_sdk.testing import make_test_database


class Base(DeclarativeBase):
    """Base declarativa só deste exemplo."""


class Hit(Base):
    """Uma linha por gravação."""

    __tablename__ = "hits"

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(32))


async def test_two_writers_at_once(tmp_path: Path) -> None:
    url: str = f"sqlite+aiosqlite:///{tmp_path}/test.db"
    async with make_test_database(url, metadata=Base.metadata) as factory:

        async def write(label: str) -> None:
            async with factory() as session:
                session.add(Hit(label=label))
                await session.commit()

        await asyncio.gather(write("a"), write("b"))
        async with factory() as session:
            labels: list[str] = sorted(
                (await session.execute(select(Hit.label))).scalars()
            )
        assert labels == ["a", "b"]
```

Sem a URL (`make_test_database(metadata=Base.metadata)`), este mesmo teste
falha no `gather` com o `OperationalError` acima.

!!! tip "Teste com uma sessão por vez continua em memória"
    Só a sobreposição pede arquivo. Teste que abre uma sessão, comita e fecha
    antes de abrir a próxima fica no padrão em memória, que é mais rápido.

### Todo campo de schema documentado — `assert_schema_metadata`

`assert_schema_metadata(modulo)` falha listando cada campo exportado sem
`title`, `description` e `examples` (o campo que guarda outro schema
precisa só dos dois primeiros). O projeto do `tempest new` já traz o teste:

```python
# tests/test_schemas.py
import src.schemas
from tempest_fastapi_sdk.testing import assert_schema_metadata


def test_exported_schemas_carry_metadata() -> None:
    """Cenário: os schemas que ``src.schemas`` exporta.

    Esperado: todo campo traz ``title``, ``description`` e ``examples``.
    """
    assert_schema_metadata(src.schemas)
```

`schema_metadata_findings(modulo)` devolve os achados sem levantar, e
`tempest lint-schemas` imprime a mesma lista na linha de comando — o que
conta como campo folha, a herança e a saída real estão na
[receita do CLI](../cli/lint-schemas.md).

## Factories de modelo — `ModelFactory` + `seq`

Construir instâncias com todos os campos obrigatórios em cada teste é
repetitivo. `ModelFactory` amarra o modelo + valores default à sessão;
`build()` devolve uma instância solta, `create()` persiste (add + flush +
refresh) e `create_many(n)` cria várias. Overrides por chamada vencem os
defaults.

```python
import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from tempest_fastapi_sdk.testing import ModelFactory, seq

from src.db.models import UserModel


# Num serviço, a sessão real vem de `db.get_session_context()`; aqui, do SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

users = ModelFactory(
    session,
    UserModel,
    email=seq("user{n}@example.com"),  # único por linha
    hashed_password="x",
    is_admin=False,
)


async def main() -> None:
    """Run this example."""
    alice = await users.create(is_admin=True)  # 1 linha, um campo trocado
    team = await users.create_many(5)  # 5 linhas, e-mails únicos
    draft = users.build(email="temp@x.com")  # instância não salva


asyncio.run(main())
```

**Sem mágica**: a factory nunca adivinha valor de campo obrigatório —
você declara os defaults. Um default (ou override) **callable** recebe o
índice da linha (int incremental) e vira gerador por-linha; `seq(...)` é
o atalho pro caso `"{n}"`. Usa `flush` (não `commit`), então as linhas
ficam visíveis na transação do teste e o rollback fica com a fixture.

Passe `metadata=` quando o projeto mistura a `BaseModel.metadata` do SDK com uma segunda metadata isolada (raro — mantenha um `BaseModel` por serviço sempre que possível).

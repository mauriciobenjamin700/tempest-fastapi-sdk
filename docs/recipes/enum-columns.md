---
description: "Use ao mapear enum para coluna: o que o SDK muda no default do SQLAlchemy, `CHECK`, tipo ENUM no Postgres e como migrar, renomear e fazer downgrade."
---

# Colunas de enum (seguras nos dois bancos)

O SQLAlchemy já mapeia `Mapped[MeuEnum]` para uma coluna. Os defaults
dele, porém, custam segurança de três formas — e o SDK troca as três.

## O que muda

```python
from sqlalchemy.orm import Mapped

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.core import BaseStrEnum


class OrderStatusEnum(BaseStrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    DONE = "done"


class OrderModel(BaseModel):
    status: Mapped[OrderStatusEnum]
```

Sem nenhuma configuração, essa anotação produz:

```sql
-- PostgreSQL
CREATE TYPE order_status_enum AS ENUM ('open', 'in_progress', 'done');
status order_status_enum NOT NULL

-- SQLite
status VARCHAR(11) NOT NULL
CONSTRAINT ck_order_order_status_enum
    CHECK (status IN ('open', 'in_progress', 'done'))
```

Os três defaults trocados:

1. **Guarda o `value`, não o `name`.** O default do SQLAlchemy gravaria
   `IN_PROGRESS`. Todo consumidor que não é este processo Python — um
   relatório, um dashboard, um serviço vizinho — leria uma string que o
   domínio nunca definiu.
2. **`CHECK` no SQLite.** O default emite um `VARCHAR` **cru, sem
   constraint**: a coluna de produção rejeita valor inválido, a de teste
   aceita em silêncio. Um bug que o banco pegaria em produção passaria na
   suíte.
3. **Nome de tipo sem colisão.** O default nomearia o tipo do PostgreSQL
   como `orderstatusenum`; o SDK usa `order_status_enum`, porque tipo e
   tabela dividem o mesmo namespace.
   Um `Enum` no fim do nome da classe sai antes do sufixo:
   `OrderStatusEnum` também vira `order_status_enum`, e não
   `order_status_enum_enum`. Com ou sem o sufixo na classe, o tipo é o mesmo.

!!! tip "A convenção é o sufixo `Enum`, e o `tempest check` a aplica"
    Todo `BaseStrEnum` do projeto termina em `Enum`. O passo `lint-layers`
    do `tempest check` (e o `tempest lint-layers` sozinho) acusa a classe
    sem o sufixo como `ENUM001`, dizendo o nome esperado:

    ```text
    src/core/enums.py:12: ENUM001 `Party` inherits BaseStrEnum; rename it to `PartyEnum`. The database type name does not change (enum_type_name drops one trailing `Enum`), so no migration is needed.
    ```

    Renomear não pede migration: `Party` e `PartyEnum` dão o mesmo tipo,
    `party_enum`. Detalhes na [receita da CLI](cli/lint-layers.md).

!!! info "A ordem de declaração vira a ordem do tipo"
    O PostgreSQL ordena uma coluna `ENUM` pela ordem dos labels, não pelo
    alfabeto. Declarar `OPEN, IN_PROGRESS, DONE` faz `ORDER BY status`
    seguir o fluxo de trabalho.

## Quando a anotação não basta

`enum_column()` é a mesma coisa escrita por extenso, para quando a coluna
precisa de argumentos:

```python
from sqlalchemy.orm import Mapped

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.core import BaseStrEnum
from tempest_fastapi_sdk.db import enum_column


class OrderStatusEnum(BaseStrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    DONE = "done"


class OrderModel(BaseModel):
    status: Mapped[OrderStatusEnum] = enum_column(
        OrderStatusEnum, default=OrderStatusEnum.OPEN, index=True
    )
```

Um tipo explícito sempre vence o mapa de anotações, então
`mapped_column(sqlalchemy.Enum(...))` continua disponível para uma coluna
que precise do comportamento original.

## Lista de valores de enum

`Mapped[MeuEnum]` guarda um valor por linha. Para uma lista (os papéis de um
convite, os recursos de um plano), use `EnumList`:

```python
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.core import BaseStrEnum
from tempest_fastapi_sdk.db import EnumList


class RoleEnum(BaseStrEnum):
    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"


class InviteModel(BaseModel):
    roles: Mapped[list[RoleEnum]] = mapped_column(EnumList(RoleEnum), default=list)
    extra: Mapped[list[RoleEnum] | None] = mapped_column(EnumList(RoleEnum))


def promote(invite: InviteModel) -> None:
    """Acrescenta um papel; o commit grava, sem reatribuir a lista."""
    invite.roles.append(RoleEnum.ADMIN)
```

O type-checker vê `list[RoleEnum]`, e a leitura devolve membros do enum, na
ordem e com as repetições que foram gravadas. No banco fica um array JSON com
os `.value`: `["viewer", "admin"]`.

- **`append`, `remove`, `sort` e as outras mudanças no lugar são gravadas.** O
  tipo já traz o rastreio; não é preciso `MutableList` nem reatribuir.
- **`default=list` dá uma lista nova para cada linha.** Um default com
  conteúdo (`default=[RoleEnum.VIEWER]`) também é copiado.
- **`None` é `NULL` do SQL**, quando a coluna é `Mapped[list[RoleEnum] | None]`.
- **O valor também é aceito na escrita** e vira o membro: é o que um
  `BaseSchema` guarda (`"admin"`, não `RoleEnum.ADMIN`).

!!! info "`JSONB` no PostgreSQL, `JSON` nos outros"
    O tipo `json` do PostgreSQL não tem operador de igualdade: `WHERE roles =
    ...`, `DISTINCT` e `GROUP BY` falham com `could not identify an equality
    operator for type json`. O `jsonb` tem, aceita índice GIN e mantém a ordem
    do array.

### Valor que não está no enum

Na escrita, é recusado com `UnknownEnumValueError`, um `ValueError`: na
atribuição e no `append` de um objeto mapeado, e na execução de um statement
Core (ali embrulhado no `StatementError` do SQLAlchemy). O que não é lista nem
tupla levanta `TypeError`.

Na leitura, um valor que saiu do enum levanta o mesmo erro, com a tabela, a
coluna, o valor e o enum:

```text
invites.roles: 'owner' not in RoleEnum (accepted values: 'admin', 'editor', 'viewer')
```

Para a linha antiga não derrubar a listagem, peça para descartar:

```python
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.core import BaseStrEnum
from tempest_fastapi_sdk.db import EnumList


class RoleEnum(BaseStrEnum):
    ADMIN = "admin"


class InviteModel(BaseModel):
    roles: Mapped[list[RoleEnum]] = mapped_column(
        EnumList(RoleEnum, drop_unknown=True), default=list
    )
```

A lista vem sem o valor, e cada leitura registra um `WARNING` com a mesma
mensagem no logger `tempest_fastapi_sdk.db.enum_list`.

!!! warning "Descartar vale até a próxima escrita da lista"
    Ler não muda a linha. Mas, se você alterar a lista e gravar, o valor
    descartado some do banco: grava-se a lista que você tem na mão.

O painel admin é a exceção: ele abre a linha com o array como está no banco e um
aviso, na lista, no detalhe, na edição e nos exports, com ou sem `drop_unknown`.
O form só salva depois que você corrige a lista. As suas ações, cards e
`create_handler` continuam recebendo o erro. Já o `validate_edit` e o
`readonly_fields_for` recebem a linha que o painel abriu, com o valor cru na lista.

### Migration

O autogenerate escreve o tipo por extenso, com o import que ele pede, e o
arquivo roda como saiu nos dois bancos:

```python
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


def upgrade() -> None:
    """Coluna nova numa tabela que já tem linhas."""
    with op.batch_alter_table("invites", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "roles",
                sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
                server_default="[]",
                nullable=False,
            )
        )
```

O `server_default="[]"` do exemplo vem do model
(`mapped_column(EnumList(RoleEnum), default=list, server_default="[]")`) e é o
que uma coluna obrigatória precisa numa tabela com linhas.

!!! warning "O banco não confere os membros"
    Não há `ENUM` nem `CHECK` nesta coluna. Acrescentar um membro não pede
    migration, e remover um também não gera nenhuma: atualize as linhas antigas
    com um `UPDATE` seu, ou use `drop_unknown=True`.

!!! tip "Já tinha um `TypeDecorator` seu sobre `JSON`?"
    Se ele gravava os `.value`, os dados servem. No PostgreSQL o autogenerate
    escreve um `alter_column` de `json` para `jsonb`, que converte as linhas; no
    SQLite não há diferença.

### Filtrar

`InviteModel.roles == [RoleEnum.ADMIN]` compara a lista inteira, na ordem. Para
"contém este papel", no PostgreSQL:

```python
from sqlalchemy import Select, select, type_coerce
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.core import BaseStrEnum
from tempest_fastapi_sdk.db import EnumList


class RoleEnum(BaseStrEnum):
    ADMIN = "admin"


class InviteModel(BaseModel):
    roles: Mapped[list[RoleEnum]] = mapped_column(EnumList(RoleEnum), default=list)


def admins() -> Select[tuple[InviteModel]]:
    """Convites que dão o papel de admin (PostgreSQL)."""
    roles = type_coerce(InviteModel.roles, JSONB)
    return select(InviteModel).where(roles.contains([RoleEnum.ADMIN.value]))
```

O filtro por dicionário do repositório (`{"roles": ...}`) recusa um membro ou
uma lista com itens, com `InvalidFilterValueException`, e `[]` não casa nenhuma linha. Use o parâmetro `where=` com uma expressão como
a de cima.

## Mudou o enum? Isso é mudança de schema

E o `alembic revision --autogenerate` **não detecta sozinho**, em nenhum
dos dois bancos:

- no PostgreSQL os labels moram no `pg_enum`, que o autogenerate não
  compara;
- no SQLite moram dentro do `CHECK`, que ele também não compara — e o
  `VARCHAR(n)` só muda de tamanho quando o valor *mais longo* muda, então
  nem o `compare_type` percebe.

O SDK fecha isso com o hook `sync_enum_types`, já ligado no `env.py`
gerado pelo `tempest db init`. Acrescente um membro ao enum, rode o
autogenerate e a migration sai preenchida:

```python
from alembic import op

from tempest_fastapi_sdk.db import EnumColumnRef


def upgrade() -> None:
    """Acrescenta ``archived`` ao enum de status do pedido."""
    op.replace_enum(
        "order_status_enum",
        new_values=["open", "in_progress", "done", "archived"],
        old_values=["open", "in_progress", "done"],
        columns=[EnumColumnRef(table="order", column="status")],
    )
```

### Por que não `ALTER TYPE ... ADD VALUE`

É o comando que todo mundo tenta primeiro, e ele:

- não roda dentro de um bloco de transação em servidores mais antigos —
  o erro clássico de migration de enum;
- não remove valor nenhum;
- não reordena.

`replace_enum` renomeia o tipo antigo, cria o novo com o nome real,
converte cada coluna dependente e derruba o antigo. Tudo isso é DDL
comum, então roda dentro da transação do Alembic:

```sql
ALTER TYPE order_status_enum RENAME TO order_status_enum__old;
CREATE TYPE order_status_enum AS ENUM ('open', 'in_progress', 'done', 'archived');
ALTER TABLE "order" ALTER COLUMN status
    TYPE order_status_enum USING (status::text)::order_status_enum;
DROP TYPE order_status_enum__old;
```

No SQLite a mesma operação reconstrói a tabela para que o `CHECK`
acompanhe.

!!! tip "`DEFAULT` da coluna é preservado"
    Um `DEFAULT 'open'::order_status_enum` ainda aponta para o tipo que
    está saindo, e o PostgreSQL recusa a conversão enquanto isso for
    verdade. A operação lê o default atual do `information_schema`, remove
    antes da conversão e restaura depois — em vez de assumir que não há
    default.

### Renomear um membro

Sem ajuda, remover `wip` para introduzir `in_progress` falha na conversão
das linhas que ainda têm `wip`. Diga o mapeamento:

```python
from alembic import op

from tempest_fastapi_sdk.db import EnumColumnRef


def upgrade() -> None:
    """Renomeia ``wip`` para ``in_progress``, levando as linhas junto."""
    op.replace_enum(
        "task_status_enum",
        new_values=["open", "in_progress"],
        old_values=["open", "wip"],
        columns=[EnumColumnRef(table="task", column="status")],
        value_map={"wip": "in_progress"},
    )
```

A operação é reversível: o `downgrade` troca as listas e inverte o
`value_map` sozinho.

!!! warning "Modo offline (`--sql`) não é suportado no PostgreSQL"
    Preservar o `DEFAULT` exige lê-lo do banco, e um script offline não
    tem conexão. Em vez de gerar em silêncio um script que derruba o
    default, a operação levanta `NotImplementedError` explicando isso.
    Rode o upgrade online, ou escreva a sequência `ALTER TYPE` à mão para
    o script offline.

### Detecção é deliberadamente conservadora

Um enum que o backend não consegue reportar é **ignorado**, não comparado
com um palpite — emitir um `replace_enum` errado derrubaria valores de
linhas vivas. No SQLite isso significa que só um `CHECK` no formato que o
SDK gera é lido de volta; uma constraint escrita à mão não é interpretada.

## Migrations não importam o SDK

O Alembic renderizaria `TempestEnum` como um caminho pontilhado para
dentro deste pacote, num arquivo cujos únicos imports são `alembic.op` e
`sqlalchemy as sa` — a migration quebraria no import. O hook
`render_enum_types` renderiza um `sa.Enum` com os valores por extenso, o
que também transforma a migration num retrato de verdade, independente do
que o enum em Python virar depois.

### Um `CHECK` só por coluna

Sob SQLAlchemy 2.1, o Alembic deixa de reconhecer o `CHECK` que o tipo enum
anexa à coluna (ele procura `constraint._create_rule.target`, que o 2.1 não
define mais). Medido com SQLAlchemy 2.1.4 e Alembic 1.20.0, o `create_table`
gerado saía assim (as colunas do `BaseModel` resumidas a `id`):

```python
import sqlalchemy as sa
from alembic import op


def upgrade() -> None:
    """O que o autogenerate escrevia sob SQLAlchemy 2.1, sem o SDK."""
    op.create_table(
        "things",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                "GUARDIAN",
                "TEEN",
                name="user_role_enum",
                native_enum=True,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.CheckConstraint("role IN ('GUARDIAN', 'TEEN')", name="user_role_enum"),
        sa.CheckConstraint(
            "role IN ('GUARDIAN', 'TEEN')", name=op.f("ck_things_user_role_enum")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_things")),
    )
```

A naming convention transforma os dois nomes em `ck_things_user_role_enum`, e
o PostgreSQL 16 recusa o segundo:
`check constraint "ck_things_user_role_enum" already exists`.

O `render_enum_types` omite esse `CHECK` ligado ao tipo. O
`sa.Enum(..., create_constraint=True)` da coluna já o recria onde ele faz
sentido: no SQLite a tabela fica com exatamente um `CHECK`, chamado
`ck_things_user_role_enum` (medido sob SQLAlchemy 2.0.52 e 2.1.4), e no
PostgreSQL não há `CHECK` nenhum, só o tipo nativo. Um `CheckConstraint` que
você declara em `__table_args__` não é ligado a tipo e continua sendo
renderizado.

## Coluna enum numa tabela que já existe

No SQLite o `env.py` do SDK gera toda alteração de tabela dentro de
`batch_alter_table`, que reconstrói a tabela copiando os `CHECK` que reflete.
Duas coisas davam errado ali, medidas com SQLAlchemy 2.0.52 e 2.1.4:

- **Duas colunas do mesmo enum perdiam um `CHECK`.** O nome do `CHECK` sai do
  tipo, então as duas ganhavam `ck_things_age_range_enum`; o batch guarda as
  constraints por nome e ficava com uma. A outra coluna aceitava qualquer
  valor, sem aviso.
- **O downgrade de toda coluna enum adicionada quebrava.** O `drop_column`
  reconstruía a tabela com o `CHECK` que cita a coluna removida, e o SQLite
  recusava com `no such column: age_range`.

O hook `sqlite_enum_checks`, ligado no `env.py` gerado, reescreve a migration:

```python
import sqlalchemy as sa
from alembic import op


def upgrade() -> None:
    """Duas colunas do mesmo enum, cada uma com o seu CHECK."""
    with op.batch_alter_table("things", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "age_range",
                sa.Enum(
                    "KID",
                    "TEEN",
                    name="age_range_enum",
                    native_enum=True,
                    create_constraint=False,
                ),
                nullable=True,
            )
        )
        batch_op.create_enum_check(
            "age_range", ["KID", "TEEN"], name="ck_things_age_range_enum"
        )
        batch_op.add_column(
            sa.Column(
                "store_age_range",
                sa.Enum(
                    "KID",
                    "TEEN",
                    name="age_range_enum",
                    native_enum=True,
                    create_constraint=False,
                ),
                nullable=True,
            )
        )
        batch_op.create_enum_check(
            "store_age_range",
            ["KID", "TEEN"],
            name="ck_things_age_range_enum_store_age_range",
        )


def downgrade() -> None:
    """Derruba o CHECK de cada coluna antes da coluna."""
    with op.batch_alter_table("things", schema=None) as batch_op:
        batch_op.drop_enum_check("store_age_range")
        batch_op.drop_column("store_age_range")
        batch_op.drop_enum_check("age_range")
        batch_op.drop_column("age_range")
```

- A primeira coluna de um enum numa tabela mantém `ck_<tabela>_<enum>`; a
  segunda em diante ganha `ck_<tabela>_<enum>_<coluna>`. O `TempestEnum` dá o
  mesmo nome no model, então tabela com uma coluna por enum não muda de nome.
- `create_enum_check` e `drop_enum_check` não fazem nada fora do SQLite: no
  PostgreSQL a mesma migration roda sem `CHECK` nenhum, só com o tipo nativo.
- `drop_enum_check` acha o `CHECK` pela forma (`<coluna> IN (...)`), não pelo
  nome, então também limpa o de uma tabela criada antes desta versão.

!!! tip "Migration escrita antes desta versão"
    No `downgrade()`, acrescente `batch_op.drop_enum_check("<coluna>")` antes
    de cada `batch_op.drop_column("<coluna>")` de coluna enum.

## Downgrade derruba o tipo

O downgrade que o Alembic escreve para uma tabela nova é só `op.drop_table`,
e no PostgreSQL isso deixa o `ENUM` para trás. Medido no PostgreSQL 16: depois
de `upgrade` → `downgrade`, o `user_role_enum` continuava em `pg_type`, e o
`upgrade` seguinte falhava com `type "user_role_enum" already exists`.

O hook `drop_enum_types_on_downgrade`, ligado no `env.py` gerado, acrescenta o
drop do tipo no fim do downgrade:

```python
from alembic import op


def downgrade() -> None:
    """Downgrade gerado para duas tabelas que dividem um enum."""
    op.drop_table("things")
    op.drop_table("others")
    op.drop_enum_type("user_role_enum")
```

- `op.drop_enum_type` emite `DROP TYPE IF EXISTS` no PostgreSQL e não faz
  nada nos outros bancos — no SQLite o enum mora no `CHECK`, que sai junto
  com a tabela.
- Um tipo usado por duas tabelas só é derrubado pela revisão que remove a
  última: se outra tabela do model ainda usa o tipo, o hook não acrescenta o
  drop.
- A decisão sai só da metadata, sem conexão, então a mesma migration roda nos
  dois bancos. Com o hook, `upgrade` → `downgrade` → `upgrade` passa no
  PostgreSQL 16.

!!! tip "Migration escrita antes desta versão"
    O hook só age em revisões novas. Numa migration já gerada, acrescente
    `op.drop_enum_type("<nome>_enum")` no fim do `downgrade()`, depois dos
    `op.drop_table` que usavam o tipo.

### Coluna enum com tipo novo

O `create_table` cria o `ENUM` das colunas dele; o `add_column` não. Medido no
PostgreSQL 16: acrescentar `age_range: Mapped[AgeRange | None]` a uma tabela
que já existia gerava só o `ALTER TABLE things ADD COLUMN age_range
age_range_enum`, e o `upgrade` falhava com `type "age_range_enum" does not
exist`.

O hook `create_enum_types_on_add_column`, ligado no `env.py` gerado, põe o tipo
antes da coluna, e o `drop_enum_types_on_downgrade` o derruba depois do
`drop_column`:

```python
import sqlalchemy as sa
from alembic import op


def upgrade() -> None:
    """Coluna enum nova numa tabela que já existe."""
    op.create_enum_type("age_range_enum", ["KID", "TEEN"])
    with op.batch_alter_table("things", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "age_range",
                sa.Enum(
                    "KID",
                    "TEEN",
                    name="age_range_enum",
                    native_enum=True,
                    create_constraint=False,
                ),
                nullable=True,
            )
        )
        batch_op.create_enum_check(
            "age_range", ["KID", "TEEN"], name="ck_things_age_range_enum"
        )


def downgrade() -> None:
    """Remove a coluna e, por último, o tipo."""
    with op.batch_alter_table("things", schema=None) as batch_op:
        batch_op.drop_enum_check("age_range")
        batch_op.drop_column("age_range")
    op.drop_enum_type("age_range_enum")
```

- `op.create_enum_type` consulta o `pg_type` e só cria o tipo que falta; no
  modo offline (`--sql`) escreve o `CREATE TYPE` direto. Fora do PostgreSQL
  não faz nada.
- Tipo que outra tabela já usa não entra na migration: nem `create_enum_type`
  no upgrade, nem `drop_enum_type` no downgrade.
- Com os dois hooks, `upgrade` → `downgrade` → `upgrade` passa no PostgreSQL 16
  nos três casos (um enum, dois enums, o mesmo enum em duas colunas), sem
  nenhum `CHECK` no PostgreSQL.

## Renomear o tipo

O autogenerate não percebe um tipo renomeado: no PostgreSQL as colunas
continuam apontando para o tipo antigo, e o model escreve o nome novo em todo
statement que converte para ele. Renomear a classe do enum muda o nome do tipo,
e o mesmo aconteceu com toda classe terminada em `Enum` quando o SDK parou de
dobrar o sufixo.

O `sync_enum_types` detecta o caso e escreve `op.rename_enum_type`:

```python
from alembic import op

from tempest_fastapi_sdk.db.enum_migrations import EnumColumnRef


def upgrade() -> None:
    """Renomeia o tipo sem recriar o banco."""
    op.rename_enum_type(
        "candidate_slug_enum_enum",
        "candidate_slug_enum",
        columns=[EnumColumnRef(table="candidates", column="slug")],
    )


def downgrade() -> None:
    """Volta ao nome antigo."""
    op.rename_enum_type(
        "candidate_slug_enum",
        "candidate_slug_enum_enum",
        columns=[EnumColumnRef(table="candidates", column="slug")],
    )
```

- No PostgreSQL vira `ALTER TYPE candidate_slug_enum_enum RENAME TO
  candidate_slug_enum`. As linhas ficam onde estão; o `columns=` não é lido.
- No SQLite não existe tipo: o nome mora no `CHECK` de cada coluna
  (`ck_candidates_candidate_slug_enum_enum`). A tabela de cada coluna listada
  é reconstruída com o `CHECK` renomeado, para o `alembic check` não acusar
  a diferença.
- A detecção só age quando todas as colunas do tipo concordam sobre o nome
  antigo, e quando o nome antigo não é mais declarado por nenhum model.
  Fora disso, nada é gerado.

## Recapitulando

- `Mapped[MeuEnum]` já sai seguro: `value` no banco, `ENUM` nativo no
  PostgreSQL, `CHECK` no SQLite, nome de tipo sem colisão.
- `enum_column()` para quando a coluna precisa de `default`, `index`, etc.
- `EnumList(MeuEnum)` para uma lista: membros na leitura, mudança no lugar
  gravada, valor fora do enum recusado, sem `ENUM` nem `CHECK` no banco.
- `OrderStatus` e `OrderStatusEnum` dão o mesmo tipo, `order_status_enum`;
  um tipo renomeado vira `op.rename_enum_type` no autogenerate.
- Mudança de membro é mudança de schema, e o `sync_enum_types` a detecta
  onde o autogenerate é cego.
- `op.replace_enum(...)` adiciona, remove e reordena numa operação só,
  dentro da transação, com `value_map=` para renomes e `downgrade`
  automático.
- Coluna enum com tipo novo numa tabela existente ganha `op.create_enum_type`
  antes do `add_column`, e o downgrade derruba o tipo depois do `drop_column`.
- No SQLite cada coluna enum tem o seu `CHECK`, inclusive duas do mesmo enum,
  e o downgrade de `add_column` derruba o `CHECK` antes da coluna.
- O `CHECK` ligado ao tipo não sai duplicado na migration (o
  `render_enum_types` o omite), e o downgrade de tabela nova derruba o
  `ENUM` do PostgreSQL com `op.drop_enum_type`.

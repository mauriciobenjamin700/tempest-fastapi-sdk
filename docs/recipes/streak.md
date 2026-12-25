---
description: "Use para contar dias seguidos de atividade (streak) com perdão mensal; contém StreakState, advance_streak, replay_streak, effective_streak e a tabela que guarda o estado."
---

# Sequência de dias (streak)

Três dias seguidos de treino, sete dias seguidos de estudo: a conta parece um
`+ 1`. O que a complica é o evento repetido, o que chega atrasado, o dia que
faltou e o perdão que vira junto com o mês.

`tempest_fastapi_sdk.streak` tem essa conta em funções puras. Elas não leem o
relógio nem o banco: você guarda o `StreakState` e diz quais dias faltaram.

## Exemplo completo

```python
from datetime import date

from tempest_fastapi_sdk.streak import (
    StreakState,
    advance_streak,
    calendar_days_between,
    effective_streak,
)

state: StreakState = StreakState()
for day in (date(2026, 8, 3), date(2026, 8, 4), date(2026, 8, 5)):
    state = advance_streak(state, day)
print(state.current_days, state.longest_days)  # 3 3

state = advance_streak(state, date(2026, 8, 5))
print(state.current_days)  # 3

missed: list[date] = calendar_days_between(date(2026, 8, 5), date(2026, 8, 7))
print(missed)  # [datetime.date(2026, 8, 6)]
state = advance_streak(state, date(2026, 8, 7), missed, monthly_limit=2)
print(state.current_days, state.forgiven_by_month)  # 4 {'2026-08': 1}

today: date = date(2026, 8, 11)
missed = calendar_days_between(date(2026, 8, 7), today)
print(state.current_days)  # 4
print(effective_streak(state, today, missed, monthly_limit=2))  # 0
```

Passo a passo:

1. Três dias seguidos: a sequência e o recorde são 3.
2. O dia 5 chegou de novo e **nada mudou**. Dia igual ou anterior ao último é
   ignorado, então repetir o evento não faz mal.
3. O dia 6 faltou. Com `monthly_limit=2`, ele é perdoado: a sequência segue
   para 4 (o dia perdoado não conta) e agosto fica com um perdão gasto.
4. No dia 11, três dias faltaram e só restava um perdão. O estado guardado
   ainda diz 4, porque ninguém o atualizou; `effective_streak` diz `0`, que é
   o que a tela deve mostrar.

!!! tip "O dia é o do usuário"
    Passe o dia local, com `local_date(at, timezone)`. Veja
    [Datas no fuso local](utilities.md#datas-no-fuso-local).

## Quais dias faltaram

Quem decide é o produto. `calendar_days_between` dá os dias do intervalo, e
você tira os neutros: a folga, o domingo, a dispensa.

```python
from datetime import date

from tempest_fastapi_sdk.streak import StreakState, advance_streak, calendar_days_between

friday: date = date(2026, 8, 7)
monday: date = date(2026, 8, 10)
state: StreakState = StreakState(current_days=5, longest_days=5, last_day=friday)

missed: list[date] = [
    day for day in calendar_days_between(friday, monday) if day.weekday() < 5
]
print(missed)  # []
print(advance_streak(state, monday, missed).current_days)  # 6
```

## O perdão

`monthly_limit` é quantos dias podem ser perdoados por mês; `0`, o padrão,
desliga.

- O perdão é **tudo ou nada**: se a ausência não cabe no limite, a sequência
  recomeça em 1 e nenhum perdão é gasto.
- Cada dia é cobrado do **mês em que faltou**. Faltar em 31 de agosto e em 1º
  de setembro gasta um de cada mês.

```python
from datetime import date

from tempest_fastapi_sdk.streak import StreakState, advance_streak

state: StreakState = StreakState(
    current_days=10,
    longest_days=10,
    last_day=date(2026, 8, 30),
    forgiven_by_month={"2026-08": 1},
)
missed: list[date] = [date(2026, 8, 31), date(2026, 9, 1)]
state = advance_streak(state, date(2026, 9, 2), missed, monthly_limit=2)
print(state.current_days)  # 11
print(state.forgiven_by_month)  # {'2026-08': 2, '2026-09': 1}
```

## Atividade que chega atrasada

`advance_streak` só anda para a frente. Quando chega um registro de um dia já
passado, refaça a história com `replay_streak`. A ordem e a repetição dos dias
não mudam o resultado.

```python
from datetime import date

from tempest_fastapi_sdk.streak import StreakState, replay_streak

missed: list[date] = [date(2026, 8, 2)]
before: StreakState = replay_streak(
    [date(2026, 8, 1), date(2026, 8, 3)], missed, monthly_limit=1
)
print(before.current_days, before.forgiven_by_month)  # 2 {'2026-08': 1}

after: StreakState = replay_streak(
    [date(2026, 8, 3), date(2026, 8, 1), date(2026, 8, 2)], missed, monthly_limit=1
)
print(after.current_days, after.forgiven_by_month)  # 3 {}
```

O dia 2 deixou de ser falta, e o perdão que ele tinha gasto voltou.

!!! warning "O limite vale para a história toda"
    `replay_streak` usa um `monthly_limit` só. Se o limite do produto mudou no
    meio do caminho, refazer aplica o novo também aos meses antigos.

## Guardar o estado

O `StreakState` tem quatro campos. Numa tabela, são três colunas simples e uma
JSON:

| Campo | Coluna |
| --- | --- |
| `current_days` | inteiro |
| `longest_days` | inteiro |
| `last_day` | data, nula antes do primeiro dia |
| `forgiven_by_month` | JSON, `{"AAAA-MM": quantidade}` |

Dê às colunas o nome dos campos, e o estado entra e sai sem conversão:

```python
import asyncio
from datetime import date
from uuid import UUID, uuid4

from sqlalchemy import JSON, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.streak import (
    StreakState,
    advance_streak,
    calendar_days_between,
)

MONTHLY_LIMIT: int = 2


class StreakModel(BaseModel):
    """A sequência de um usuário."""

    __tablename__ = "streaks_demo"

    user_id: Mapped[UUID] = mapped_column(unique=True)
    current_days: Mapped[int] = mapped_column(default=0)
    longest_days: Mapped[int] = mapped_column(default=0)
    last_day: Mapped[date | None] = mapped_column(default=None)
    forgiven_by_month: Mapped[dict[str, int]] = mapped_column(JSON, default=dict)


async def register_day(session: AsyncSession, user_id: UUID, day: date) -> StreakState:
    """Conta um dia ativo do usuário e grava o estado."""
    row: StreakModel = (
        await session.scalars(
            select(StreakModel).where(StreakModel.user_id == user_id).with_for_update()
        )
    ).one()
    state: StreakState = StreakState.model_validate(row)
    missed: list[date] = []
    if state.last_day is not None and day > state.last_day:
        missed = calendar_days_between(state.last_day, day)
    state = advance_streak(state, day, missed, monthly_limit=MONTHLY_LIMIT)
    for field, value in state.model_dump().items():
        setattr(row, field, value)
    return state


async def main() -> None:
    """Run this example."""
    db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    async with db.engine.begin() as conn:
        await conn.run_sync(StreakModel.__table__.create)
    user_id: UUID = uuid4()
    async with db.get_session_context() as session:
        session.add(StreakModel(user_id=user_id))
        await session.commit()
    for day in (date(2026, 8, 3), date(2026, 8, 5), date(2026, 8, 5)):
        async with db.get_session_context() as session:
            state: StreakState = await register_day(session, user_id, day)
            await session.commit()
        print(state.current_days, state.last_day, state.forgiven_by_month)
    await db.disconnect()


asyncio.run(main())
```

```text
1 2026-08-03 {}
2 2026-08-05 {'2026-08': 1}
2 2026-08-05 {'2026-08': 1}
```

O dia 5 chegou duas vezes e contou uma. No Postgres, o `with_for_update` trava a
linha: dois eventos simultâneos do mesmo usuário entram um de cada vez.

### Migrar de outro formato

O perdão é guardado como **contador por mês**, com a chave do
[`month_key`](utilities.md#chaves-de-mes-e-de-semana). Se o seu serviço guarda de outro jeito, converta uma
vez:

```python
from collections import Counter
from datetime import date

from tempest_fastapi_sdk.streak import StreakState
from tempest_fastapi_sdk.utils import month_key

forgiven_days: list[date] = [date(2026, 8, 3), date(2026, 8, 17), date(2026, 9, 1)]
from_days: dict[str, int] = dict(Counter(month_key(day) for day in forgiven_days))
print(from_days)  # {'2026-08': 2, '2026-09': 1}

used_month: date = date(2026, 9, 1)
used_count: int = 1
from_pair: dict[str, int] = {month_key(used_month): used_count}
print(from_pair)  # {'2026-09': 1}

state: StreakState = StreakState(
    current_days=4,
    longest_days=9,
    last_day=date(2026, 9, 2),
    forgiven_by_month=from_days,
)
print(state.forgiven_by_month["2026-09"])  # 1
```

- **Lista dos dias perdoados:** conte por `month_key`.
- **Um mês e um contador** (que zera na virada): vira um mapa de uma chave. Os
  meses anteriores não estavam guardados e não fazem falta para avançar.

Se o formato antigo cobrava o perdão no mês em que a pessoa **voltou**, e não
no mês em que faltou, prefira refazer com `replay_streak` a partir dos dias.

## Recapitulando

- `advance_streak`: conta um dia; repetido ou atrasado não muda nada.
- `replay_streak`: refaz a história quando chega um dia atrasado.
- `effective_streak`: o número a mostrar hoje, sem gastar perdão.
- `forgive_missed_days`: a conta do perdão sozinha; `None` quando não cabe.
- Pontos, níveis e medalhas ficam no seu serviço.

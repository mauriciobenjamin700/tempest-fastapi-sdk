---
description: "Use to count active days in a row (a streak) with monthly forgiveness; contains StreakState, advance_streak, replay_streak, effective_streak and the table that stores the state."
---

# Streaks (days in a row)

Three training days in a row, seven study days in a row: the count looks like a
`+ 1`. What complicates it is the repeated event, the late one, the missed day
and the forgiveness that renews with the month.

`tempest_fastapi_sdk.streak` holds that count in pure functions. They read neither
the clock nor the database: you store the `StreakState` and say which days were
missed.

## Full example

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

Step by step:

1. Three days in a row: the streak and the record are 3.
2. August 5 arrived again and **nothing changed**. A day equal to or before the
   last one is ignored, so repeating the event does no harm.
3. August 6 was missed. With `monthly_limit=2` it is forgiven: the streak goes
   on to 4 (the forgiven day does not count) and August has one forgiveness
   spent.
4. On August 11, three days were missed and only one forgiveness was left. The
   stored state still says 4, because nobody updated it; `effective_streak`
   says `0`, which is what the screen should show.

!!! tip "The day is the user's"
    Pass the local day, from `local_date(at, timezone)`. See
    [Dates in the local zone](utilities.md#dates-in-the-local-zone).

## Which days were missed

The product decides. `calendar_days_between` gives the days in the interval,
and you remove the neutral ones: the day off, the Sunday, the waiver.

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

## Forgiveness

`monthly_limit` is how many days can be forgiven per month; `0`, the default,
turns it off.

- Forgiveness is **all or nothing**: when the absence does not fit the limit,
  the streak starts again at 1 and nothing is spent.
- Each day is charged to the **month it was missed in**. Missing August 31 and
  September 1 spends one from each month.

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

## Activity that arrives late

`advance_streak` only moves forward. When a record arrives for a day already
passed, rebuild the history with `replay_streak`. The order and the repetition
of the days do not change the result.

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

August 2 is no longer a missed day, and the forgiveness it had spent came back.

!!! warning "The limit applies to the whole history"
    `replay_streak` uses a single `monthly_limit`. If the product's limit
    changed along the way, rebuilding applies the new one to old months too.

## Storing the state

`StreakState` has four fields. In a table, they are three plain columns and one
JSON:

| Field | Column |
| --- | --- |
| `current_days` | integer |
| `longest_days` | integer |
| `last_day` | date, null before the first day |
| `forgiven_by_month` | JSON, `{"YYYY-MM": count}` |

Name the columns after the fields, and the state goes in and out unconverted:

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
    """One user's streak."""

    __tablename__ = "streaks_demo"

    user_id: Mapped[UUID] = mapped_column(unique=True)
    current_days: Mapped[int] = mapped_column(default=0)
    longest_days: Mapped[int] = mapped_column(default=0)
    last_day: Mapped[date | None] = mapped_column(default=None)
    forgiven_by_month: Mapped[dict[str, int]] = mapped_column(JSON, default=dict)


async def register_day(session: AsyncSession, user_id: UUID, day: date) -> StreakState:
    """Count one active day of the user and store the state."""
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

August 5 arrived twice and counted once. On Postgres, `with_for_update` locks the
row: two simultaneous events of the same user go in one at a time.

### Migrating from another format

Forgiveness is stored as a **counter per month**, keyed by
[`month_key`](utilities.md#month-and-week-keys). If your service stores it another way, convert it
once:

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

- **A list of forgiven days:** count them by `month_key`.
- **One month and one counter** (reset at the turn): becomes a map with one
  key. Earlier months were not stored and are not needed to move forward.

If the old format charged the forgiveness to the month the person **came
back** in, and not to the month they missed, rebuild with `replay_streak` from
the days instead.

## Recap

- `advance_streak`: counts a day; a repeated or late one changes nothing.
- `replay_streak`: rebuilds the history when a late day arrives.
- `effective_streak`: the number to show today, spending no forgiveness.
- `forgive_missed_days`: the forgiveness math alone; `None` when it does not
  fit.
- Points, levels and badges stay in your service.

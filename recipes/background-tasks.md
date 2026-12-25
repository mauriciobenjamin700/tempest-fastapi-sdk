# Tarefas em segundo plano

Às vezes a resposta não precisa esperar: avisar um webhook, aquecer um cache.
Às vezes algo tem de rodar de hora em hora. Para um serviço sem broker nem
worker, `tempest_fastapi_sdk.core` tem os dois, dentro do próprio processo.

!!! info "De onde vem"
    As duas funções são definidas no `tempest-common` e reexportadas aqui. Vêm
    no pacote base, sem extra, e logam com o logger `tempest_common.lifecycle`.

## Uma tarefa avulsa

`asyncio.create_task` tem duas armadilhas. O loop guarda só uma referência
**fraca** da task, então a que ninguém guardou pode ser coletada no meio. E a
exceção dela só aparece, quando aparece, como `Task exception was never
retrieved`.

`spawn_background` guarda a task até ela terminar e loga a falha com o rótulo:

```python
import asyncio
import logging

from tempest_fastapi_sdk.core import spawn_background

logging.basicConfig(format="%(levelname)s %(message)s", level="INFO")


async def warm_cache() -> int:
    return 3


async def notify() -> None:
    raise RuntimeError("webhook fora do ar")


async def main() -> None:
    warmed: asyncio.Task[int] = spawn_background(warm_cache(), label="aquecer cache")
    spawn_background(notify(), label="avisar webhook")
    print(await warmed)  # 3
    await asyncio.sleep(0)


asyncio.run(main())
```

No stderr sai a linha com o rótulo, seguida do traceback:

```text
ERROR background task avisar webhook failed
```

- A task volta para você: dá para esperar o resultado ou cancelar.
- Task cancelada não loga nada.
- O valor que uma validação do Pydantic recusou sai do traceback antes de ir
  para o log.
- O request id de quem chamou acompanha a task.

## Uma tarefa periódica

`run_periodically` repete um trabalho enquanto o contexto está aberto:

```python
import asyncio

from tempest_fastapi_sdk.core import run_periodically

rounds: list[str] = []


async def purge() -> None:
    rounds.append("limpeza")


async def main() -> None:
    async with run_periodically(purge, every=0.01, label="retenção"):
        await asyncio.sleep(0.1)
    stopped_at: int = len(rounds)
    await asyncio.sleep(0.05)
    print(stopped_at > 1)  # True
    print(len(rounds) == stopped_at)  # True


asyncio.run(main())
```

`every` aceita um `timedelta` (`timedelta(days=1)`) ou segundos.

- **A rodada que falha** é logada com o rótulo, e a próxima acontece.
- **As rodadas nunca se sobrepõem.** `every` é a pausa entre o **fim** de uma
  e o começo da seguinte.
- **Ao sair**, a rodada em andamento é cancelada, e o contexto espera ela
  terminar o `finally` dela.
- A primeira rodada é imediata. Com `run_on_start=False`, ela espera um
  intervalo.

### No lifespan do serviço

Abra a tarefa **dentro** dos recursos que ela usa. Na saída a ordem se
inverte, e ela para antes de o banco desconectar:

```python
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from tempest_fastapi_sdk.core import run_periodically

events: list[str] = []


@asynccontextmanager
async def database() -> AsyncIterator[None]:
    events.append("banco conectado")
    yield
    events.append("banco desconectado")


async def purge() -> None:
    events.append("limpeza começou")
    try:
        await asyncio.sleep(60)
    finally:
        events.append("limpeza parada")


@asynccontextmanager
async def lifespan() -> AsyncIterator[None]:
    async with (
        database(),
        run_periodically(purge, every=timedelta(days=1), label="retenção"),
    ):
        yield


async def main() -> None:
    async with lifespan():
        await asyncio.sleep(0.01)
    print(events)  # ['banco conectado', 'limpeza começou', 'limpeza parada', 'banco desconectado']


asyncio.run(main())
```

### Apagar linhas velhas todo dia

Tabela que só cresce (acesso, auditoria, notificação lida) precisa de um prazo.
[`purge_older_than`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-rollup.md#retencao-de-qualquer-tabela) apaga as
linhas vencidas, e `run_periodically` o chama uma vez por dia:

```python
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.core import run_periodically
from tempest_fastapi_sdk.db import purge_older_than
from tempest_fastapi_sdk.utils import utcnow


class AccessLogModel(BaseModel):
    """Um acesso por linha."""

    __tablename__ = "access_log"

    path: Mapped[str] = mapped_column()


db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")


async def purge_access_log() -> int:
    """Apaga os acessos com mais de 30 dias."""
    return await purge_older_than(db, AccessLogModel, "created_at", days=30)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Abre o banco e, com ele aberto, a limpeza diária."""
    async with (
        db.lifespan(),
        run_periodically(purge_access_log, every=timedelta(days=1), label="retenção"),
    ):
        yield


app: FastAPI = FastAPI(lifespan=lifespan)


async def main() -> None:
    """Grava um acesso velho e um de hoje, e sobe o serviço."""
    old: AccessLogModel = AccessLogModel(
        path="/velho", created_at=utcnow() - timedelta(days=40)
    )
    await db.create_tables()
    async with db.transaction() as session:
        session.add_all([old, AccessLogModel(path="/hoje")])

    async with lifespan(app):
        await asyncio.sleep(0.2)
        async with db.transaction() as session:
            print((await session.scalars(select(AccessLogModel.path))).all())  # ['/hoje']


asyncio.run(main())
```

No seu serviço ficam o `purge_access_log`, o `lifespan` e o `app`. O `main` está
aqui só para você ver a linha velha sumir na primeira rodada.

- A limpeza apaga em lotes de 1000 linhas, cada lote na própria transação.
- Desligar o serviço no meio de uma limpeza não perde nada: os lotes já
  confirmados ficam apagados, e a rodada seguinte apaga o resto.

!!! warning "Cada processo roda a sua"
    Com quatro workers, são quatro limpezas. Se isso importa, proteja o
    trabalho com um lock ou agende numa
    [fila de tarefas](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/queue-tasks.md). E nada daqui sobrevive a um restart: o
    que não pode se perder vai para uma fila.

## Recapitulando

- `spawn_background(coro, label=...)`: dispara, guarda a referência e loga a
  falha.
- `run_periodically(job, every=..., label=...)`: repete enquanto o contexto
  está aberto, sem sobrepor, e para limpo. Com `purge_older_than`, é a retenção
  diária de uma tabela.
- As duas valem para **este** processo.

Veja também: [Fila e tarefas](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/queue-tasks.md) e
[Jobs (trabalho longo com status)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/jobs.md).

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

!!! warning "Cada processo roda a sua"
    Com quatro workers, são quatro limpezas. Se isso importa, proteja o
    trabalho com um lock ou agende numa
    [fila de tarefas](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/queue-tasks.md). E nada daqui sobrevive a um restart: o
    que não pode se perder vai para uma fila.

## Recapitulando

- `spawn_background(coro, label=...)`: dispara, guarda a referência e loga a
  falha.
- `run_periodically(job, every=..., label=...)`: repete enquanto o contexto
  está aberto, sem sobrepor, e para limpo.
- As duas valem para **este** processo.

Veja também: [Fila e tarefas](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/queue-tasks.md) e
[Jobs (trabalho longo com status)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/jobs.md).

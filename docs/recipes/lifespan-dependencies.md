---
description: "Use para abrir banco, Redis, broker e fila uma vez por app com Depends(scope=\"lifespan\") e limitar rota pesada com max_concurrency; contém ordem, falha no startup e testes."
---

# Dependências de lifespan

Todo serviço abre recurso de processo — engine do banco, cliente Redis,
broker, fila de tarefas — no startup e fecha no shutdown. Até a FastAPI
0.165 isso era um `lifespan=` escrito à mão: um `async with` aninhado por
recurso, `connect()`/`disconnect()` na ordem certa, e um `try/finally` que
alguém esquece. A FastAPI 0.166.0 trouxe `Depends(dep, scope="lifespan")`:
a dependency roda **uma vez** no startup, toda requisição recebe o mesmo
valor e o código depois do `yield` roda no shutdown.

Esta receita mostra os managers do SDK virando dependency de lifespan com
uma propriedade, `lifespan_dependency`, e usa o `max_concurrency` (FastAPI
0.163.0) para limitar quantas requisições entram ao mesmo tempo numa rota
cara.

!!! info "Instalação"
    Pacote base, que exige `fastapi>=0.168.5` (lifespan dependencies vieram na
    0.166.0; otimizações de roteamento na 0.168.5). O
    exemplo usa o extra `[tasks]` para a fila e `[sqlite]` para o banco:
    `uv add "tempest-fastapi-sdk[tasks,sqlite]"`.

## O app inteiro

```python
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from taskiq import InMemoryBroker

from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.tasks import TaskQueue

db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
tq = TaskQueue(InMemoryBroker())

Queue = Annotated[TaskQueue, tq.lifespan_dependency]
Session = Annotated[AsyncSession, Depends(db.session_dependency)]


async def migrate_on_startup() -> None:
    """Stand-in for ``run_migrations``: runs once, before the engine opens."""
    print("startup: migrate")


app = FastAPI(
    dependencies=[
        Depends(migrate_on_startup, scope="lifespan"),
        db.lifespan_dependency,
        tq.lifespan_dependency,
    ],
)


@app.get("/status")
async def status(session: Session, queue: Queue) -> dict[str, bool | int]:
    """Read from the database and report the queue state."""
    one = (await session.execute(text("SELECT 1"))).scalar_one()
    return {"db": int(one), "queue_connected": queue.is_connected}


if __name__ == "__main__":
    print("before startup:", db.is_connected, tq.is_connected)
    with TestClient(app) as client:
        print("after startup:", db.is_connected, tq.is_connected)
        print(client.get("/status").json())
        print(client.get("/status").json())
    print("after shutdown:", db.is_connected, tq.is_connected)
```

Rodando com `uv run python app.py`:

```text
before startup: False False
startup: migrate
after startup: True True
{'db': 1, 'queue_connected': True}
{'db': 1, 'queue_connected': True}
after shutdown: False False
```

Nenhum `lifespan=`, nenhum `connect()` à mão. O mesmo fluxo está fixado em
`tests/core/test_lifespan_recipe.py`.

## Pedaço por pedaço

### `lifespan_dependency` é um `Depends` pronto

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.db import AsyncDatabaseManager

db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
app = FastAPI(dependencies=[db.lifespan_dependency])
```

A propriedade devolve `Depends(<lifespan do manager>, scope="lifespan")`. O
FastAPI entra no `lifespan()` do manager no startup e sai dele no shutdown.
Em `FastAPI(dependencies=[...])` ela só abre e fecha o recurso; dentro de um
`Annotated` ela também entrega o recurso para a rota (`queue: Queue` acima).

Você não escreve `scope="lifespan"`, e isso é de propósito: sem ele, o
mesmo gerador viraria dependency **por requisição**, abrindo e fechando a
engine a cada chamada.

### Declarar em vários lugares abre uma vez só

Cada leitura da propriedade cria um `Depends` novo, mas sobre o mesmo
método ligado, e dois métodos ligados do mesmo objeto são iguais (`==`). O
FastAPI usa o callable como chave do cache de lifespan, então declarar
`db.lifespan_dependency` no app e num `Annotated` de três rotas abre a
engine **uma** vez — fixado em `tests/core/test_lifespan.py`
(`test_two_routes_share_one_open`,
`test_app_dependency_and_route_alias_share_one_open`).

### Ordem: declaração para abrir, inversa para fechar

As dependencies de lifespan abrem na ordem em que aparecem e fecham na
ordem inversa — a mesma de `async with` aninhados. No exemplo, a migração
roda antes de a engine abrir, e a engine fecha depois da fila. O teste
`test_several_open_in_order_and_close_in_reverse` registra
`["open db", "open redis", "close redis", "close db"]`.

### O que cada manager entrega

| Manager | `lifespan()` entrega | Uso típico |
| --- | --- | --- |
| `AsyncDatabaseManager` | o próprio manager | `FastAPI(dependencies=[db.lifespan_dependency])`; a sessão continua por requisição em `db.session_dependency` |
| `AsyncRedisManager` | o cliente `Redis` vivo | `Cache = Annotated[Redis, cache.lifespan_dependency]` |
| `MessageBroker` | a própria fachada | `Annotated[MessageBroker, mq.lifespan_dependency]` |
| `AsyncQueueManager` | o broker FastStream | `Annotated[RabbitBroker, queue.lifespan_dependency]` |
| `TaskQueue` | a própria fila, **sem** scheduler | `Annotated[TaskQueue, tq.lifespan_dependency]` |
| `AsyncTaskBrokerManager` | o `AsyncBroker` do TaskIQ | `Annotated[AsyncBroker, manager.lifespan_dependency]` |
| `AsyncTaskScheduler` | o `TaskiqScheduler` | `FastAPI(dependencies=[scheduler.lifespan_dependency])` |

`AsyncDatabaseManager.lifespan()` e `AsyncRedisManager.lifespan()` são novos
nesta versão; os outros cinco já tinham `lifespan()`, e a propriedade é
construída em cima dele. `connect()`/`disconnect()`, `lifespan()` e os
`*_dependency()` por requisição continuam funcionando igual.

## Fila com o scheduler no processo

A propriedade chama `tq.lifespan()` com os defaults, que não sobem o
scheduler. Para rodar as tarefas periódicas no mesmo processo, envolva
`tq.lifespan(scheduler=True)` numa dependency de lifespan sua:

```python
from collections.abc import AsyncIterator

from fastapi import Depends, FastAPI
from taskiq import InMemoryBroker

from tempest_fastapi_sdk.tasks import TaskQueue

tq = TaskQueue(InMemoryBroker())


async def task_queue() -> AsyncIterator[TaskQueue]:
    """Open the queue and run periodic tasks in-process."""
    async with tq.lifespan(scheduler=True) as queue:
        yield queue


app = FastAPI(dependencies=[Depends(task_queue, scope="lifespan")])
```

Guarde a função num nome e reuse: duas funções diferentes são duas
dependencies, e abririam a fila duas vezes.
`tests/tasks/test_lifespan_dependency.py` confere que o scheduler sobe no
startup e para no shutdown.

## Recurso seu com `LifespanDependencyMixin`

A propriedade vem de `tempest_fastapi_sdk.core.LifespanDependencyMixin`.
Herde dela e implemente `lifespan()`:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.core import LifespanDependencyMixin


class ModelRegistry(LifespanDependencyMixin[dict[str, str]]):
    """Load the model table at startup, release it at shutdown."""

    @asynccontextmanager
    async def lifespan(self) -> AsyncIterator[dict[str, str]]:
        """Yield the loaded table.

        Yields:
            dict[str, str]: Model name to path.
        """
        table = {"default": "/models/default.onnx"}
        try:
            yield table
        finally:
            table.clear()


registry = ModelRegistry()
app = FastAPI(dependencies=[registry.lifespan_dependency])
```

Escreva o fechamento em `finally`. Quando uma dependency de lifespan
seguinte falha ao abrir, o FastAPI lança a exceção dentro do `yield` das
que já abriram; sem `finally`, o código depois do `yield` não roda.

## Quando o startup falha

Se um recurso não abre, o app não sobe, e os recursos já abertos fecham. Em
`tests/core/test_lifespan.py` (`TestStartupFailure`), com o banco abrindo e
o Redis falhando, o registro fica `["open db", "fail redis", "close db"]`.
O que você vê:

- **`TestClient`** relança a exceção original no `with TestClient(app)`.
- **uvicorn** loga o traceback e encerra. Com uma dependency que lança
  `Bad("cannot connect to postgres")` ao abrir:

```text
INFO:     Waiting for application startup.
ERROR:    Traceback (most recent call last):
...
Bad: cannot connect to postgres

ERROR:    Application startup failed. Exiting.
```

## Convivendo com `lifespan=`

Pode manter um `lifespan=` para o que não é recurso (aquecer cache, logar o
boot). Ele roda **dentro** das dependencies de lifespan: elas abrem antes
dele e fecham depois — `test_app_lifespan_runs_inside_lifespan_dependencies`
registra `open db → app lifespan enter → serving → app lifespan exit →
close db`. Então o seu `lifespan=` já encontra o banco conectado.

## Testes

Use sempre `with TestClient(app) as client:`. Sem o `with`, o lifespan não
roda, e a requisição falha com
`fastapi.exceptions.DependencyScopeError: Lifespan dependency ... was not
initialized. Register it before startup and run the application's lifespan.
In tests, use TestClient as a context manager.`

Para trocar o recurso em teste, aponte o manager para outro alvo (SQLite
em memória, `InMemoryBroker`, `fakeredis`), como faz
`tests/cache/test_redis_lifespan_dependency.py`. O manager continua o
mesmo; só o que ele abre muda.

!!! warning "Sub-app montada não roda lifespan"
    `app.mount("/sub", sub_app)` não executa o lifespan da `sub_app` — é o
    Starlette, não o SDK. Rota da sub-app que declara
    `lifespan_dependency` falha com `DependencyScopeError`, mesmo que o app
    pai declare a mesma dependency
    (`test_mounted_sub_app_route_is_not_initialized`). Use
    `app.include_router(...)`, que funciona.

!!! warning "`from __future__ import annotations` e `Annotated` local"
    Com `from __future__ import annotations`, um
    `Annotated[X, manager.lifespan_dependency]` que referencia uma variável
    **local** de função não é resolvido pelo FastAPI, e o parâmetro vira
    query param obrigatório (`422 Field required`). Defina o manager e o
    alias no nível do módulo, como no exemplo.

## Limitar rota cara com `max_concurrency`

Uma rota que chama modelo, renderiza PDF ou converte vídeo não deveria
rodar dez vezes ao mesmo tempo só porque chegaram dez requisições.
`Depends(dep, max_concurrency=N)` deixa no máximo `N` chamadas da
dependency em andamento; a próxima espera a vez.

```python
import asyncio
from collections.abc import AsyncIterator
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, FastAPI

in_flight: dict[str, int] = {"now": 0, "peak": 0}


async def inference_slot() -> AsyncIterator[None]:
    """Hold one of the inference slots until the endpoint returns."""
    yield None


InferenceSlot = Annotated[None, Depends(inference_slot, max_concurrency=2)]

router = APIRouter(prefix="/api/ai")


@router.post("/predict")
async def predict(_: InferenceSlot) -> dict[str, int]:
    """Stand-in for a model call that should not run more than twice at once."""
    in_flight["now"] += 1
    in_flight["peak"] = max(in_flight["peak"], in_flight["now"])
    await asyncio.sleep(0.05)
    in_flight["now"] -= 1
    return {"peak": in_flight["peak"]}


app = FastAPI()
app.include_router(router)


async def main() -> None:
    """Fire ten requests at once and report the peak concurrency."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        responses = await asyncio.gather(
            *(client.post("/api/ai/predict") for _ in range(10)),
        )
    print("status:", sorted({response.status_code for response in responses}))
    print("peak in flight:", in_flight["peak"])


if __name__ == "__main__":
    asyncio.run(main())
```

```text
status: [200]
peak in flight: 2
```

Três detalhes decidem se o limite vale para a rota inteira:

- **A dependency precisa de `yield`.** Uma dependency com `yield` ocupa a
  vaga até o código depois do `yield` terminar, que vem depois do corpo da
  rota. A mesma `inference_slot` com `return None` no lugar do `yield`
  libera a vaga antes do corpo rodar, e o pico vai a **10**
  (`test_plain_slot_does_not_bound_the_endpoint_body` em
  `tests/core/test_lifespan_recipe.py`).
- **O limite é do objeto `Depends`.** Dois `Depends(inference_slot,
  max_concurrency=2)` escritos em duas rotas são dois limites de 2. Para
  dividir um limite entre rotas, reuse o mesmo objeto — o alias
  `InferenceSlot` acima.
- **O limite é por processo e por event loop**, segundo a documentação do
  próprio `Depends`: com quatro workers do uvicorn, são quatro limites.

`max_concurrency=0` é recusado ao construir o `Depends`:
`ValueError: max_concurrency must be a positive integer or None`.

!!! tip "E os geradores do SDK?"
    Os motores pesados do SDK já limitam o próprio trabalho com
    `max_concurrent` no construtor (`PdfRenderer`, `SlideRenderer`,
    `ImageGenerator`, `TextToSpeech`, `SpeechToText`), e esse limite vale para qualquer chamador — rota,
    tarefa TaskIQ ou script. As dependencies que as factories do SDK
    constroem (`make_*_dependency`, o `agent_of` do `make_agent_router`)
    resolvem token, usuário ou instância, e são baratas; o trabalho pesado
    roda no corpo da rota. Por isso nenhuma factory ganhou parâmetro
    `max_concurrency`: para limitar uma rota inteira de um router do SDK,
    passe a vaga ao incluir,
    `app.include_router(router, dependencies=[Depends(inference_slot, max_concurrency=2)])`
    — com dez requisições simultâneas, o pico dentro das rotas fica em 2
    (`test_include_router_slot_bounds_every_route` em
    `tests/core/test_lifespan_recipe.py`).

## Recap

- `manager.lifespan_dependency` é `Depends(..., scope="lifespan")` sobre o
  `lifespan()` do manager; vale em `AsyncDatabaseManager`,
  `AsyncRedisManager`, `MessageBroker`, `AsyncQueueManager`, `TaskQueue`,
  `AsyncTaskBrokerManager` e `AsyncTaskScheduler`.
- Ponha em `FastAPI(dependencies=[...])` para abrir/fechar, ou num
  `Annotated` para também receber o recurso; declarar várias vezes abre uma.
- Abrem na ordem declarada, fecham na inversa; falha no startup fecha o que
  abriu e derruba o boot.
- Teste com `with TestClient(app)`; sub-app montada não roda lifespan.
- `max_concurrency` limita a rota inteira só com dependency de `yield`, e
  o limite é do objeto `Depends`, por processo.

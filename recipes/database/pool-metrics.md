# Métricas do pool de conexões

Use quando uma rota fica lenta sob carga e você precisa saber se o tempo foi
gasto **esperando uma conexão livre** do pool, e não executando a query.

Parte da receita [Banco de dados](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/database.md).

Sob carga, um request pode ficar até `pool_timeout` segundos parado dentro do
pool antes de rodar a primeira instrução. O histograma por rota mostra isso só
como "rota lenta", e o [`QueryCounter`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/database/slow-queries.md) não vê nada, porque o
tempo de espera acontece antes de qualquer `cursor.execute`. O `PoolMetrics`
mede o pool e escreve num [`MetricSink`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metric-sinks.md).

## Ligar no lifespan

Use este bloco quando o serviço já expõe `/metrics` e você quer as séries do
pool ao lado das outras.

```python
# src/api/app.py

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from prometheus_client import CollectorRegistry

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.api import make_prometheus_registry, make_prometheus_router
from tempest_fastapi_sdk.db import PoolMetrics
from tempest_fastapi_sdk.metrics import PrometheusSink

db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
registry: CollectorRegistry = make_prometheus_registry()
sink: PrometheusSink = PrometheusSink(registry, namespace="app")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Conecta, mede o pool enquanto o app serve e desliga na ordem inversa."""
    await db.connect()
    async with PoolMetrics(db.engine, sink=sink, sample_interval_s=5):
        yield
    await db.disconnect()


app: FastAPI = FastAPI(lifespan=lifespan)
app.include_router(make_prometheus_router(registry=registry))
```

O `async with` chama `attach()` (instrumenta o pool) e `start()` (amostra os
gauges a cada `sample_interval_s`); na saída, `stop()` e `detach()`. Fora de um
lifespan async, chame `attach()` sozinho: espera, timeouts e tempo emprestado
são gravados sem loop nenhum, e `sample()` escreve os gauges quando você
chamar.

## As séries

Use esta tabela para montar o painel e o alerta.

| Chave | Tipo | O que é |
| --- | --- | --- |
| `pool.size` | gauge | O `pool_size` configurado. |
| `pool.in_use` | gauge | Conexões emprestadas agora. |
| `pool.idle` | gauge | Conexões abertas paradas no pool. |
| `pool.overflow` | gauge | Conexões abertas além do `pool_size`, até `max_overflow`. |
| `pool.wait` | duração | Tempo que `Pool.connect()` levou para entregar a conexão, com `outcome` (`ok`, `timeout`, `error`, `cancelled`). |
| `pool.timeouts` | duração com `outcome="timeout"` | Uma por tentativa que estourou o `pool_timeout`. |
| `pool.hold` | duração | Tempo entre o `checkout` e o `checkin` da conexão. |

Com o `PrometheusSink(registry, namespace="app")` acima, depois de uma conexão
e de um `sample()` num `QueuePool` de 5, o `/metrics` traz (linhas de bucket
omitidas):

```text
app_pool_wait_duration_seconds_count{outcome="ok"} 1.0
app_pool_hold_duration_seconds_count{outcome="ok"} 1.0
app_pool_size 5.0
app_pool_in_use 0.0
app_pool_idle 1.0
app_pool_overflow 0.0
```

As chaves de duração não levam `_ms`: o `record` recebe sempre milissegundos,
e o `PrometheusSink` acrescenta `_duration_seconds` ao nome.

O `MetricSink` não tem contador, então `pool.timeouts` é uma duração: a
contagem é o número de registros (`app_pool_timeouts_duration_seconds_count`)
e o valor é quanto o chamador esperou antes de desistir. A série separada
existe para o alerta não precisar filtrar `pool.wait` por `outcome`; a
tentativa que estourou aparece também em `pool.wait`, com
`outcome="timeout"`.

## O que exatamente a espera mede

O SQLAlchemy não emite evento "antes de esperar". O `PoolMetrics` cronometra a
chamada que todo caminho atravessa: `Engine.raw_connection()` devolve
`self.pool.connect()`, e `Engine.connect()`, a `Session` e o
`AsyncEngine.connect()` passam por ela. O `attach()` põe um wrapper em
`connect` **na instância do pool** daquela engine (não na classe), e o
`detach()` o retira.

O tempo cobre:

- a espera por uma vaga quando o pool está cheio;
- a abertura de uma conexão DBAPI nova, quando o pool cresce (ou sempre, com
  `NullPool`);
- o `pool_pre_ping` e os listeners de `connect`/`checkout`.

`engine.dispose()` troca o pool; o `PoolMetrics` escuta o evento
`engine_disposed` e instrumenta o pool novo.

Num pool de uma conexão (`pool_size=1`, `max_overflow=0`), com uma task
segurando a conexão por 300 ms e outra pedindo a segunda, a segunda grava
`pool.wait` de ~301 ms; com `pool_timeout=0.5` e a única conexão presa, a
segunda tentativa levanta `sqlalchemy.exc.TimeoutError` e grava `pool.wait` e
`pool.timeouts` de ~500 ms com `outcome="timeout"`. Os dois cenários são os
testes `test_contention_measures_the_real_wait` e
`test_pool_timeout_is_recorded` de `tests/db/test_pool_metrics.py` (que
afirmam o limite inferior); os números vieram de um script com a mesma
montagem, `uv run python` sobre um `sqlite+aiosqlite` em arquivo.

## A espera do request atual

Use `track_pool_wait()` quando quiser pôr a espera de um request, task ou
comando na linha de log dele.

```python
from sqlalchemy import text

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.db import current_pool_wait_ms, track_pool_wait


async def nightly_report(db: AsyncDatabaseManager) -> float:
    """Roda o relatório e devolve quantos ms ele esperou por conexão."""
    with track_pool_wait():
        async with db.get_session_context() as session:
            await session.execute(text("select 1"))
        return current_pool_wait_ms()
```

`current_pool_wait_ms()` soma toda aquisição feita no escopo, timeouts
inclusive, em qualquer engine com `PoolMetrics` anexado, e devolve `0.0` fora
de um escopo. O escopo segue o mesmo padrão do `track_queries()`: um
`ContextVar` por request ou task, escopos aninhados somam para cima e uma task
filha soma para o escopo em que foi criada.

## Conexão presa durante I/O externo

`pool.hold` alto costuma ser uma sessão aberta enquanto o código espera uma
API externa. `warn_hold_above_ms` loga cada devolução acima do limite:

```python
from sqlalchemy.ext.asyncio import AsyncEngine

from tempest_fastapi_sdk.db import PoolMetrics
from tempest_fastapi_sdk.metrics import MetricSink


def instrument(engine: AsyncEngine, sink: MetricSink) -> PoolMetrics:
    """Anexa o PoolMetrics avisando conexões presas por mais de 2 s."""
    meter = PoolMetrics(engine, sink=sink, warn_hold_above_ms=2000)
    meter.attach()
    return meter
```

A linha sai no logger `tempest_fastapi_sdk.db.pool_metrics`, nível `WARNING`
(mude com `level=`), com `pool_hold_ms` e `pool_hold_limit_ms` no `extra`.

| Parâmetro | Padrão | Para quê |
| --- | --- | --- |
| `sink` | obrigatório | Destino de todas as séries. |
| `sample_interval_s` | `5.0` | Intervalo entre amostras dos gauges. Zero ou negativo levanta `ValueError`. |
| `warn_hold_above_ms` | `None` | Limite de `pool.hold` para logar; `None` nunca avisa. |
| `level` | `logging.WARNING` | Nível dessa linha. |
| `labels` | `None` | Labels em todas as séries, para separar engines (`{"db": "replica"}`). |

## SQLite e pools sem contadores

Só o `QueuePool` (e o `AsyncAdaptedQueuePool`, subclasse dele) tem os
contadores de ocupação. Com `NullPool`, `StaticPool` ou `SingletonThreadPool`,
`snapshot()` e `sample()` devolvem `None` e nenhum gauge é escrito; `pool.wait`
e `pool.hold` continuam sendo gravados, e `pool.timeouts` nunca aparece,
porque esses pools não esperam. É o caso do SQLite em memória, que o
SQLAlchemy monta com `StaticPool`. O SQLite em arquivo usa
`AsyncAdaptedQueuePool` e tem todas as séries. Teste:
`TestPoolsWithoutCounters` e `TestDatabaseManager` em
`tests/db/test_pool_metrics.py`.

!!! warning "Um `PoolMetrics` por engine"
    `attach()` é idempotente na mesma instância. Dois `PoolMetrics` na mesma
    engine gravam cada série duas vezes.

Um sink que levanta é logado no logger `tempest.metrics` e nunca chega a quem
pediu a conexão.

**Recap:** `PoolMetrics(db.engine, sink=sink)` no lifespan põe ocupação,
overflow, espera por conexão, timeouts e tempo emprestado no mesmo sink das
outras métricas; `track_pool_wait()` + `current_pool_wait_ms()` dão a espera
de um request ou task específico.

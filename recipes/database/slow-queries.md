# 9. Detectar queries lentas

Use para logar queries acima de um limite com `SlowQueryLogger` e para contar
as queries de cada request com `QueryCounter`.

Parte da receita [Banco de dados](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/database.md).

`SlowQueryLogger` registra um listener na engine e emite uma linha de log
para toda instrução acima de um limiar. Anexe uma vez no boot:

```python
# src/api/app.py — depois de db.connect()

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.db import SlowQueryLogger

from src.api.dependencies.resources import db


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Connect, instrument slow queries, then serve."""
    await db.connect()
    slow = SlowQueryLogger(db.engine, threshold_ms=200.0)
    slow.attach()
    yield
    await db.disconnect()
```

| Parâmetro | Padrão | Para quê |
| --- | --- | --- |
| `threshold_ms` | `500.0` | Instruções neste tempo ou acima são logadas. |
| `level` | `logging.WARNING` | Nível das linhas de slow-query. |
| `log_parameters` | `False` | Inclui os bind params na linha. **Só em dev** — podem carregar PII. |
| `explain` | `False` | Roda `EXPLAIN` e anexa o plano. Custa um round-trip por query lenta. |

!!! danger "`log_parameters=True` só em desenvolvimento"
    Os bind parameters podem conter segredos e PII. Mantenha `False` em
    produção — o padrão já é seguro.

## Contar queries por request (N+1)

Use quando o problema não é uma query lenta, e sim muitas queries rápidas:
o N+1. Nenhuma delas passa do `threshold_ms`, então o `SlowQueryLogger` não
vê nada. O `QueryCounter` conta toda instrução e soma o tempo dela no escopo
do request (ou da task) em que ela rodou:

```python
# src/api/app.py

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.api import AccessLogMiddleware
from tempest_fastapi_sdk.db import QueryCounter

from src.api.dependencies.resources import db


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Connect, count queries per request, then serve."""
    await db.connect()
    QueryCounter(db.engine, warn_above=50).attach()
    yield
    await db.disconnect()


app: FastAPI = FastAPI(lifespan=lifespan)
app.add_middleware(AccessLogMiddleware, include_query_count=True)
```

Com `include_query_count=True`, a linha do access log ganha dois campos:

| Campo | Tipo | O que é |
| --- | --- | --- |
| `query_count` | `int` | Instruções que o request executou, inclusive as que falharam. |
| `query_ms` | `float` | Soma do tempo de cada instrução dentro do driver, em ms (três casas). O tempo de buscar as linhas depois não entra. |

Um request que roda 20 `SELECT` numa sessão do `AsyncDatabaseManager` em
SQLite sai com `query_count=21`: o `BEGIN` que o manager emite no início da
sessão também é uma instrução. Request sem query sai com `0` e `0.0`. O
padrão continua `include_query_count=False`, e aí a linha não muda.

### Ler a contagem em qualquer camada

`current_query_stats()` devolve um `QueryStats(count, total_ms)` do escopo
ativo, de qualquer camada — service, repository, um teste:

```python
from tempest_fastapi_sdk.db import QueryStats, current_query_stats


def log_budget() -> QueryStats:
    """Return the queries the current request ran so far."""
    stats: QueryStats = current_query_stats()
    return stats
```

Fora de escopo (no boot, num script sem `track_queries`), a resposta é
`QueryStats(count=0, total_ms=0.0)` e nada é contado.

### Fora de um request: `track_queries()`

Task de background, comando de CLI e consumidor de fila não passam pelo
middleware. Abra o escopo com `track_queries()`:

```python
from tempest_fastapi_sdk.db import QueryStats, current_query_stats, track_queries


async def rebuild_report() -> QueryStats:
    """Run the job and return how many queries it issued."""
    with track_queries():
        await build_report()
        return current_query_stats()


async def build_report() -> None:
    """Placeholder for the job's real work."""
```

Cada task que abre o próprio `track_queries()` vê só as próprias instruções,
mesmo rodando em paralelo. Uma task criada **dentro** de um escopo
(`asyncio.create_task`, `asyncio.gather`) conta para esse escopo. Escopos
aninhados somam para cima: o externo vê também o que o bloco interno rodou.
O isolamento entre requests e entre tasks concorrentes é coberto por
`tests/db/test_query_counter.py` e `tests/api/test_access_log_query_count.py`.

### Aviso de orçamento

`warn_above=N` loga uma linha, uma vez por escopo, na instrução que leva a
contagem a `N + 1` — no logger `tempest_fastapi_sdk.db.query_counter`, nível
`WARNING` (troque com `level=`), com o SQL daquela instrução e os campos
`query_count` e `query_budget`:

```text
query count exceeded 10 in one scope | SELECT 1
```

O SQL é o da instrução que estourou o orçamento — num N+1, uma das que
rodam dentro do laço. Os bind parameters nunca entram.

| Parâmetro | Padrão | Para quê |
| --- | --- | --- |
| `warn_above` | `None` | Orçamento de queries por escopo; `None` nunca avisa. Negativo levanta `ValueError`. |
| `warn_repeated` | `None` | Execuções da mesma query, a partir das mesmas linhas, que disparam o aviso. Abaixo de 2 levanta `ValueError`. |
| `level` | `logging.WARNING` | Nível da linha de aviso. |

### Qual query se repete: `warn_repeated`

O orçamento diz que houve queries demais. `warn_repeated=N` diz **qual** se repetiu e de
onde ela saiu. Ligue em desenvolvimento, pelo `.env`:

```python
# src/api/app.py

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.api import install_query_warning

from src.api.dependencies.resources import db
from src.core.settings import settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Conecta o banco e serve."""
    await db.connect()
    yield
    await db.disconnect()


app: FastAPI = FastAPI(lifespan=lifespan)
install_query_warning(app, db, **settings.query_warning_kwargs())
```

```bash
# .env
QUERY_WARN_REPEATED=3
```

O `install_query_warning` abre um escopo por request (`QueryScopeMiddleware`), anexa o
contador quando o `lifespan` termina de subir e o solta no fim. Ele não depende do access
log. Sem `QUERY_WARN_REPEATED`, que é o padrão, e em produção (`is_production()`), nada é
instalado. O campo vem do `DatabaseSettings`.

Se você já anexa um `QueryCounter`, passe `warn_repeated` a ele em vez de instalar outro, e
abra o escopo com `app.add_middleware(QueryScopeMiddleware)`:

```python
from sqlalchemy.ext.asyncio import AsyncEngine

from tempest_fastapi_sdk.db import QueryCounter


def count_queries(engine: AsyncEngine, *, debug: bool) -> None:
    """Conta as queries; em desenvolvimento, aponta a que se repete."""
    QueryCounter(engine, warn_above=50, warn_repeated=5 if debug else None).attach()
```

Quando uma query chega a `N` execuções a partir das mesmas linhas, sai um aviso, uma vez
por query e por escopo:

```text
query repeated 5 times in one scope | SELECT users.id FROM users WHERE users.id = ? | at src/db/repositories/user.py:31 in get_by_id < src/services/order.py:41 in list_orders
```

- É preciso ter um escopo aberto: o `QueryScopeMiddleware` (que o `install_query_warning`
  já põe), o `AccessLogMiddleware(include_query_count=True)`, o `SlowRequestMiddleware` ou
  `track_queries()`.
- `current_repeated_queries()` devolve a lista no escopo atual, e a amostra do
  [`SlowRequestMiddleware`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/http/slow-requests.md) a traz em `repeated_queries`.
- Nenhum valor entra no aviso: parâmetros não são lidos, e literais do SQL viram `?`.
- No teste, [`assert_no_repeated_queries`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/testing/database.md#n1-no-teste-assert_no_repeated_queries)
  reprova em vez de avisar.

!!! note "Por que não em produção"
    Para achar a linha, o contador lê a pilha em cada instrução. Sem `warn_repeated`, que
    é o padrão, a pilha nunca é lida.

!!! warning "Um `QueryCounter` por engine"
    Dois contadores anexados à mesma engine contam toda instrução duas
    vezes. `attach()` é idempotente na mesma instância; o problema é criar
    outra.

**Recap:** `SlowQueryLogger(db.engine, threshold_ms=...).attach()` no
lifespan transforma queries lentas em linhas de log acionáveis, com
`EXPLAIN` opcional para investigar planos. Para o N+1,
`QueryCounter(db.engine).attach()` mais
`AccessLogMiddleware(include_query_count=True)` põe `query_count` e
`query_ms` em cada linha do access log, e `current_query_stats()` lê a
mesma contagem de qualquer camada. Para só ver a query que se repete,
`install_query_warning` e `QUERY_WARN_REPEATED=3` no `.env`.

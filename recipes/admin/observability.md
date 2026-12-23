# Observabilidade: páginas prontas

O SDK já mede latência por rota, pool de conexões, event loop e dependências
externas, e o admin já desenha páginas de indicadores
([`MetricsArea`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/admin/dashboard.md)). Esta receita liga os dois: cinco páginas
prontas, sem schema nem service para escrever.

## O que você precisa ter medindo

Cada página lê **janelas de latência** gravadas num
[`RedisLatencyStore`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-store.md). Card cuja chave ninguém grava
mostra "Sem dados".

| Chave | Quem grava |
| --- | --- |
| `http.request` | `LatencyMiddleware(sink=store)` |
| `pool.wait`, `pool.hold`, `pool.timeouts` | `PoolMetrics` |
| `loop.lag` | `LoopLagMonitor(sink=store)` |
| `dep.<nome>` | `DependencyMetrics` |
| `tasks.<task>`, `tasks.wait_ms` | `TaskMetrics(sink=store)` |

## Montando o painel

```python
from fastapi import FastAPI
from redis.asyncio import Redis

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.admin import (
    AdminSite,
    UserModelAuthBackend,
    api_performance_area,
    make_admin_router,
    runtime_area,
)
from tempest_fastapi_sdk.api import LatencyMiddleware
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.metrics import RedisLatencyStore


class OperatorModel(BaseUserModel):
    """Quem entra no painel."""

    __tablename__ = "operators"


db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
redis: Redis = Redis.from_url("redis://127.0.0.1:6379/0")
store: RedisLatencyStore = RedisLatencyStore(redis, ttl_seconds=25 * 3600)

site: AdminSite = AdminSite(
    title="Operação",
    locale="pt-BR",
    display_timezone="America/Sao_Paulo",
    metrics_areas=[
        api_performance_area(store),
        runtime_area(store, dependencies=["gateway_a"]),
    ],
)

app: FastAPI = FastAPI()
app.add_middleware(LatencyMiddleware, sink=store)
app.include_router(
    make_admin_router(
        site,
        db=db,
        auth_backend=UserModelAuthBackend(OperatorModel),
        secret_key="troque-por-um-segredo-de-32-bytes-ou-mais",
    )
)
```

Ligue o flush do store no lifespan (`store.start()` / `await store.stop()`),
como na [receita do store](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-store.md). As páginas ficam em
`/admin/metrics/api-performance` e `/admin/metrics/runtime`, na seção
**Indicadores** da barra lateral.

!!! warning "O store guarda 1 hora por padrão"
    As janelas do `RedisLatencyStore` expiram em `ttl_seconds` (3600 por
    padrão), então uma página de 24 h precisa de `ttl_seconds` maior, como
    acima. E o `LatencyRollup.flush()` **apaga do Redis** o que consolidou,
    por padrão: num serviço com rollup, passe o rollup a todas as páginas
    (`api_performance_area(rollup)`). Com `keep_windows=True` o store
    continua servindo as páginas das últimas horas, desde que o
    `ttl_seconds` cubra o período.

## Histórico por dia

As outras duas páginas têm o filtro de/até e uma barra por dia, no
`display_timezone` do site. A fonte natural é o
[`LatencyRollup`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-rollup.md), que guarda as janelas em banco:

```python
from tempest_fastapi_sdk.admin import (
    AdminSite,
    api_history_area,
    resource_history_area,
)
from tempest_fastapi_sdk.metrics import LatencyRollup


def build_history_site(rollup: LatencyRollup) -> AdminSite:
    """Monta o painel com as duas páginas de histórico.

    Args:
        rollup (LatencyRollup): O rollup do serviço.

    Returns:
        AdminSite: O painel.
    """
    return AdminSite(
        locale="pt-BR",
        display_timezone="America/Sao_Paulo",
        metrics_areas=[
            api_history_area(rollup, max_days=90),
            resource_history_area(rollup, dependencies=["gateway_a"]),
        ],
    )
```

!!! note "Granularidade do rollup"
    Uma janela conta no dia em que **começa**. Com a granularidade padrão
    (1 hora) isso fecha com o dia local em fusos de hora cheia; uma
    granularidade de 1 dia só fecha com o painel em UTC.

## Ranking de tasks

Quando você quer saber qual task de fundo está lenta, falhando ou esperando
na fila, `task_performance_area` lê o que o
[`TaskMetrics`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metric-sinks.md) grava no store: uma chave
`tasks.<task>` por task e `tasks.wait_ms` (rótulo `task`) para a espera na
fila. Os nomes saem de `source.keys("tasks.")` a cada abertura da página,
então uma task nova aparece sem você mexer na lista. Store e rollup servem
de fonte, porque os dois têm `keys` (o protocolo é
`KeyedLatencyWindowSource`).

```python
from tempest_fastapi_sdk.admin import AdminSite, task_performance_area
from tempest_fastapi_sdk.metrics import RedisLatencyStore
from tempest_fastapi_sdk.tasks import TaskMetrics


def build_task_site(store: RedisLatencyStore) -> tuple[TaskMetrics, AdminSite]:
    """Liga as métricas das tasks ao store e monta a página de ranking.

    Args:
        store (RedisLatencyStore): O store que a API e o worker usam.

    Returns:
        tuple[TaskMetrics, AdminSite]: As métricas, para
        `TaskQueue.enable_metrics`, e o painel.
    """
    metrics: TaskMetrics = TaskMetrics(
        sink=store, prometheus=False, measure_wait=True
    )
    site: AdminSite = AdminSite(
        locale="pt-BR",
        display_timezone="America/Sao_Paulo",
        metrics_areas=[task_performance_area(store)],
    )
    return metrics, site
```

A página fica em `/admin/metrics/task-performance`. Com três execuções
gravadas por esse `TaskMetrics` (`send_email` em 20 ms e, com erro, em
30 ms; `build_report` em 800 ms) e uma espera de 400 ms, os cards leram 3
execuções, taxa de erro de 33,3 %, `build_report` (800 ms) à frente de
`send_email` (29,5 ms) entre as mais lentas, `send_email` com 1 falha e
400 ms de espera (`tests/admin/test_observability_tasks.py` fixa o mesmo
caminho, do `TaskMetrics` ao card).

* `tasks.wait_ms` e `tasks.schedule_delay_ms` são da espera e do atraso do
  agendador, não tasks: ficam fora dos rankings de execução. O card
  "Maior espera na fila" precisa de `TaskMetrics(measure_wait=True)`.
* Sem falha no período, o card de falhas diz "Nenhuma falha" em vez de
  "Sem dados".
* Cada abertura lê uma chave por task: o custo cresce com o número de nomes.
* `namespace=` acompanha o `TaskMetrics(namespace=)`, se você o trocou.

## O que cada página mostra

| Fábrica | URL | Cards |
| --- | --- | --- |
| `api_performance_area` | `/metrics/api-performance` | requisições, taxa de erro, p50/p95/p99, requisições e p95 por hora, rotas mais lentas e mais usadas |
| `runtime_area` | `/metrics/runtime` | espera e retenção no pool, timeouts, atraso do event loop, latência e erro por dependência |
| `api_history_area` | `/metrics/api-history` | requisições, erro, p95/p99, três séries por dia, rotas mais lentas |
| `resource_history_area` | `/metrics/resource-history` | pool, timeouts, event loop e dependências por dia |
| `task_performance_area` | `/metrics/task-performance` | execuções, taxa de erro, execuções por hora, tasks mais lentas, mais executadas, com mais falhas e com maior espera na fila |

Os títulos seguem o `locale` do site (`"en"` ou `"pt-BR"`); a URL é a mesma
nos dois. `title=` e `locale=` sobrescrevem.

## Limites de cor

`thresholds=` troca o limite de um campo e mantém os demais; um nome que a
página não tem levanta `ValueError`.

```python
from tempest_fastapi_sdk.admin import (
    LatencyWindowSource,
    MetricsArea,
    Threshold,
    api_performance_area,
)


def strict_api_page(source: LatencyWindowSource) -> MetricsArea:
    """Página de API com p95 mais exigente.

    Args:
        source (LatencyWindowSource): Store ou rollup.

    Returns:
        MetricsArea: A página.
    """
    return api_performance_area(
        source,
        thresholds={"p95_ms": Threshold(200, 400, lower_is_better=True)},
    )
```

| Campo | Padrão (verde / amarelo) |
| --- | --- |
| `error_rate` (API e tasks), `dep_<nome>_error_rate` | 1 / 5 % |
| `p95_ms` | 500 / 1000 ms |
| `p99_ms` | 1000 / 2500 ms |
| `pool_wait_p95_ms` | 10 / 100 ms |
| `pool_timeouts` | 0 / 0 |
| `loop_lag_p95_ms` | 50 / 100 ms |
| `dep_<nome>_p95_ms` | 500 / 2000 ms |

## Montando a sua própria página

As peças são públicas e servem a qualquer `LatencyWindowSource`:

```python
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from tempest_fastapi_sdk.admin import (
    MetricPartition,
    MetricSeries,
    day_steps,
    ranking_from_windows,
    series_from_windows,
)
from tempest_fastapi_sdk.metrics import LatencyWindow, summarize_windows

zone: ZoneInfo = ZoneInfo("America/Sao_Paulo")
window: LatencyWindow = LatencyWindow(
    key="http.request",
    labels={"route": "/orders"},
    start=datetime(2026, 6, 10, 1, tzinfo=UTC),
    window_seconds=60,
    count=3,
    errors=0,
    sum_ms=1200.0,
    min_ms=400.0,
    max_ms=400.0,
    buckets={"500.0": 3},
)

series: MetricSeries = series_from_windows(
    [window],
    day_steps(date(2026, 6, 9), date(2026, 6, 10)),
    lambda summary: float(summary.count),
    zone,
)
ranking: MetricPartition = ranking_from_windows(
    [window], lambda s: s.p95_ms, lambda w: w.labels["route"]
)

print(series.points)
print(ranking.segments)
print(summarize_windows([window]).count_above(250))
```

Imprime:

```text
[(datetime.date(2026, 6, 9), 3.0), (datetime.date(2026, 6, 10), 0.0)]
[('/orders', 400.0)]
3
```

* `series_from_windows` desenha **todo** passo, zerado onde não houve
  medição, no fuso que você passar: 01:00 UTC de 10/06 é dia 09 em São Paulo.
  `LatencyRollup.series` alinha em UTC e omite os passos vazios.
* `hour_steps(agora, 24, fuso)` dá os passos por hora.
* `LatencySummary.count_above(ms)` só aceita borda de faixa (`bounds=`, por
  padrão `DEFAULT_LATENCY_BUCKETS_MS`; passe `store.bounds_for(chave)` se
  você as trocou). Um valor no meio de uma faixa levanta `ValueError`, porque
  a conta seria aproximada.

## O que não está aqui

* **Histórico de tasks por dia**: o ranking de tasks cobre as últimas
  `hours`; uma página por dia, com filtro de período, você monta com
  `keys("tasks.")` do rollup, `day_steps` e `series_from_windows`.
* **Gauges** (`pool.in_use`, `queue.backlog`): as páginas prontas não leem
  gauges. O store guarda o último valor; com `gauge_history_s` guarda também
  um histórico curto, que você lê com `gauge_history()`
  ([Histórico curto de um gauge](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-store.md#historico-curto-de-um-gauge)).

## Recap

* Cinco fábricas devolvem `MetricsArea`: passe-as em `metrics_areas=`.
* A fonte é o store (com TTL cobrindo o período) ou o rollup.
* Títulos pelo `locale`, dias e horas pelo `display_timezone`.
* Sem medição, o card diz "Sem dados".

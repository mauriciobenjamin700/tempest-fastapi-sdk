# Observabilidade: páginas prontas

O SDK já mede latência por rota, pool de conexões, event loop e dependências
externas, e o admin já desenha páginas de indicadores
([`MetricsArea`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/admin/dashboard.md)). Esta receita liga os dois: quatro páginas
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

## O que cada página mostra

| Fábrica | URL | Cards |
| --- | --- | --- |
| `api_performance_area` | `/metrics/api-performance` | requisições, taxa de erro, p50/p95/p99, requisições e p95 por hora, rotas mais lentas e mais usadas |
| `runtime_area` | `/metrics/runtime` | espera e retenção no pool, timeouts, atraso do event loop, latência e erro por dependência |
| `api_history_area` | `/metrics/api-history` | requisições, erro, p95/p99, três séries por dia, rotas mais lentas |
| `resource_history_area` | `/metrics/resource-history` | pool, timeouts, event loop e dependências por dia |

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
| `error_rate`, `dep_<nome>_error_rate` | 1 / 5 % |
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

* **Ranking de tasks**: as páginas prontas não montam esse ranking. Dá para
  montá-lo com `keys("tasks.")` do store (ou do rollup) e
  `ranking_from_windows`.
* **Gauges** (`pool.in_use`, `queue.backlog`): o store guarda só o último
  valor, sem histórico, e as páginas não os leem.

## Recap

* Quatro fábricas devolvem `MetricsArea`: passe-as em `metrics_areas=`.
* A fonte é o store (com TTL cobrindo o período) ou o rollup.
* Títulos pelo `locale`, dias e horas pelo `display_timezone`.
* Sem medição, o card diz "Sem dados".

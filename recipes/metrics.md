# Métricas

O SDK oferece **dois caminhos complementares** de métricas:

1. **Prometheus de RED/USE para HTTP** (`PrometheusMiddleware` + `make_prometheus_router`) — escuta cada request, calcula `http_requests_total` + histograma de latência + `http_requests_in_progress`, expõe tudo num `GET /metrics` no formato texto do Prometheus pronto pra ser raspado pelo seu Prometheus / Grafana / Datadog.
2. **Snapshots de sistema sob demanda** (`MetricsUtils`) — coleta CPU / memória / disco / GPU NVIDIA pra um endpoint custom (debug page interna, /oncall, etc.). Sem export Prometheus integrado — o objetivo é dar a foto instantânea.

Use o **#1** em produção sempre. Adicione o **#2** quando precisar inspecionar o host onde a app roda.

O que os **usuários** fazem (pedidos por dia, visitantes únicos, funil) fica no Redis, e é o [#4](#4-metricas-de-produto-contagem-por-dia-visitantes-unicos-e-funil).

## #1 Prometheus HTTP — extra `[prometheus]`

Instale com `[prometheus]` (puxa `prometheus-client`). O middleware mede toda request; o router serve o endpoint de scrape.

```bash
uv add "tempest-fastapi-sdk[prometheus]>=0.151.1"
```

```python
# src/api/app.py
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import (
    PrometheusMiddleware,
    make_prometheus_registry,
    make_prometheus_router,
    make_token_dependency,
)


def create_app(metrics_token: str) -> FastAPI:
    app = FastAPI(title="my-service")
    register_exception_handlers(app)

    registry = make_prometheus_registry()

    app.add_middleware(PrometheusMiddleware, registry=registry)
    app.include_router(
        make_prometheus_router(
            registry=registry,
            dependencies=[make_token_dependency(metrics_token)],
        )
    )
    return app
```

O `make_prometheus_registry()` cria um registry isolado por app, o que evita
colisão com outros usuários globais do `prometheus-client`. O
`make_token_dependency(metrics_token)` protege o scrape por header: sem
`X-Token`, ou com o valor errado, o `GET /metrics` responde `401`; com
`X-Token: <metrics_token>`, responde `200`. O segredo viaja no header, nunca
na URL, então não cai no log de acesso. Leia o `metrics_token` do seu
`Settings`, não escreva no código.

O `200` do scrape protegido sai com `Cache-Control: no-store`, o header que o
`make_token_dependency` escreve para nenhum cache na frente da app guardar a
resposta. Até a versão anterior ele se perdia, porque a rota devolve uma
`Response` própria. O `401` sai sem ele, a menos que o app tenha o
[`DependencyHeadersMiddleware`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/http/body-cache.md#header-de-dependency-em-rota-que-devolve-response).

!!! warning "Sem `dependencies=`, o `/metrics` é público"
    O default do `make_prometheus_router` é **sem autenticação nenhuma**:
    `make_prometheus_router(registry=registry)` responde `200` a qualquer um
    que alcance a porta, e os labels expõem o mapa de rotas do serviço.
    Monte sem `dependencies=` só quando a porta já está numa rede privada que
    só o Prometheus alcança.

!!! info "Segredo vazio derruba o boot"
    Desde a 0.342.0, `make_token_dependency("")` levanta `ValueError` ao
    montar a dependência, em vez de deixar o `GET /metrics` responder `200`
    sem header:

    ```text
    ValueError: make_token_dependency() got an empty secret, which would let every request through. Set TOKEN_SECRET (e.g. with `tempest secrets init`), or pass allow_unauthenticated=True for a local run nothing else reaches.
    ```

    Um `METRICS_TOKEN` esquecido no ambiente aparece no boot, não depois. Para
    rodar local sem gate, passe `allow_unauthenticated=True`.

!!! info "Cada item de `dependencies=` é a função, ou um `Depends(...)` pronto"
    Passe a dependency **crua** (`[make_token_dependency(token)]`) — o router
    envolve em `Depends` sozinho. Um `Depends(...)` / `Security(...)` já
    montado também é aceito e anexado como está, sem ser envolvido de novo.
    O que **não** serve é o `require_x_token`: ele é a variante imperativa
    (`require_x_token(secret, token)`), e o FastAPI leria `secret` e `token`
    da **query string** — todo scrape viraria `422`, e o único jeito de
    passar seria colocar o segredo na URL. Por isso o router recusa na
    construção:

    ```text
    TypeError: require_x_token is not a FastAPI dependency: its 'secret' and 'token' parameters would be read from the query string. Pass make_token_dependency(secret) instead, which reads the X-Token header.
    ```

Pronto. Depois de duas requests a uma rota `GET /api/users/{user_id}`, o `GET /metrics` com o header devolve (trecho da saída real; as linhas `..._created` e os demais buckets foram cortados, e o `in_progress` conta o próprio scrape):

```text
# HELP http_requests_total HTTP requests by method, route template, and response status.
# TYPE http_requests_total counter
http_requests_total{method="GET",path="/api/users/{user_id}",status="200"} 2.0
...
# HELP http_request_duration_seconds HTTP request latency by method and route template (seconds).
# TYPE http_request_duration_seconds histogram
http_request_duration_seconds_bucket{le="0.005",method="GET",path="/api/users/{user_id}"} 2.0
...
http_request_duration_seconds_count{method="GET",path="/api/users/{user_id}"} 2.0
...
# HELP http_requests_in_progress HTTP requests currently being handled.
# TYPE http_requests_in_progress gauge
http_requests_in_progress{method="GET"} 1.0
```

Buckets padrão (`DEFAULT_LATENCY_BUCKETS`) cobrem 5ms → 10s — adequado pra APIs típicas. Sobrescreva com `PrometheusMiddleware(registry=..., latency_buckets=(0.001, 0.005, 0.025, 0.1, 0.5, 2, 10))` quando seu workload é mais granular.

!!! tip "Path normalization"
    O `path` label usa o template da rota (`/api/users/{user_id}`), não o path concreto, pra não explodir a cardinalidade com UUIDs únicos. Isso vem do FastAPI/Starlette — você não precisa configurar nada.

    Request que não casa com rota nenhuma (todo `404`) entra com `path="<unmatched>"`, e método fora dos padrões (`GET`, `HEAD`, `POST`, `PUT`, `PATCH`, `DELETE`, `OPTIONS`, `CONNECT`, `TRACE`) entra com `method="OTHER"`. Nenhum label recebe valor escolhido pelo cliente, então o número de séries fica limitado por rotas × métodos × status — um cliente anônimo inventando paths não cria série nova.

### Scrape config

`prometheus.yml` — o `http_headers` manda o `X-Token` em todo scrape, lido de
um arquivo para o segredo não ficar no YAML:

```yaml
scrape_configs:
  - job_name: my-service
    metrics_path: /metrics
    http_headers:
      X-Token:
        files: ["/etc/prometheus/metrics_token"]
    static_configs:
      - targets: ["my-service:8000"]
```

Medido no Prometheus `v3.1.0`, raspando o app acima: o job com `http_headers`
fica `up == 1`; um job igual sem o bloco fica `up == 0`, com
`server returned HTTP status 401 Unauthorized` na página de targets.

Ou em compose (o arquivo `metrics_token` tem o mesmo valor do `METRICS_TOKEN`):

```yaml
services:
  my-service:
    image: ...
    environment:
      METRICS_TOKEN: ${METRICS_TOKEN}
    ports: ["8000:8000"]
  prometheus:
    image: prom/prometheus:v3.1.0
    volumes:
      - ./prometheus.yml:/etc/prometheus/prometheus.yml:ro
      - ./metrics_token:/etc/prometheus/metrics_token:ro
    ports: ["9090:9090"]
```

### Métricas de negócio — `BusinessMetrics`

O middleware cobre HTTP (RED). Pras métricas do **seu domínio** — pedidos,
profundidade de fila, duração de job — use `BusinessMetrics`: uma fábrica
tipada de `Counter` / `Gauge` / `Histogram` ligada ao **mesmo** registry,
então tudo sai no mesmo `GET /metrics`.

```python
import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.api import BusinessMetrics, make_prometheus_registry

from src.db.models import UserModel

# Num serviço, a sessão real vem de `db.get_session_context()`; aqui, do SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

elapsed = 0.42

repo = BaseRepository(session, model=UserModel)


registry = make_prometheus_registry()
metrics = BusinessMetrics(registry, namespace="shop")

orders = metrics.counter("orders_total", "Pedidos criados", labelnames=["status"])
queue = metrics.gauge("queue_depth", "Itens na fila")
job = metrics.histogram("job_seconds", "Duração do job", buckets=[0.1, 1, 10])

orders.labels(status="paid").inc()


async def main() -> None:
    """Run this example."""
    queue.set(await repo.count({"status": "pending"}))
    job.observe(elapsed)


asyncio.run(main())
```

Sai no `/metrics` como `shop_orders_total{status="paid"}`, `shop_queue_depth`,
`shop_job_seconds_bucket`. Criar duas vezes com o mesmo nome devolve a
**mesma** métrica (sem `Duplicated timeseries` em reload/testes). Pedir um
nome já usado por **outro** tipo (`gauge("x")` depois de `counter("x")`)
levanta `ValueError` nomeando os dois tipos, em vez de devolver o `Counter` em
cache, que quebrava depois no `.set()` com `AttributeError`.

!!! note "Sem mágica"
    Os objetos retornados são os `Counter`/`Gauge`/`Histogram` de verdade do
    `prometheus_client` — `.inc()` / `.set()` / `.observe()` / `.labels(...)`
    funcionam como na doc oficial. O `BusinessMetrics` só amarra ao registry
    e ao namespace, sem esconder nada.

## #2 Snapshot de sistema — extra `[metrics]`

`MetricsUtils` coleta uso de CPU, memória, disco e GPU NVIDIA via `psutil` + `pynvml`. Todo método tem variante sync e async (o wrapper async roda o mesmo código via `asyncio.to_thread`). A amostragem de GPU degrada graciosamente para `[]` quando `pynvml` ou os drivers da NVIDIA estão ausentes.

Instale com `[metrics]`.

```python
# src/api/routers/system.py
from fastapi import APIRouter

from tempest_fastapi_sdk.utils import MetricsUtils, SystemMetricsDict

router = APIRouter()


@router.get("/system-metrics")
async def system_metrics() -> SystemMetricsDict:
    """JSON snapshot. NOT the Prometheus endpoint — that one is /metrics."""
    snapshot = await MetricsUtils.snapshot_async(disk_paths=["/", "/data"])
    return snapshot.to_dict()
```

!!! warning "Não monte no path `/metrics`"
    Esse endpoint **não** é o do Prometheus — montar no mesmo path conflita com o `make_prometheus_router` quando os dois estão ativos. Use `/system-metrics`, `/admin/sysinfo`, ou algum prefixo restrito de oncall.

!!! warning "`MetricsUtils.cpu(interval=...)` bloqueia o event loop"
    A chamada sync gasta `interval` segundos amostrando — o wrapper `cpu_async` evita o bloqueio rodando em thread. Sempre prefira `MetricsUtils.snapshot_async()` em handlers.

### Coletores individuais

```python
import asyncio

from tempest_fastapi_sdk.utils import MetricsUtils


async def main() -> None:
    """Run this example."""
    snapshot = await MetricsUtils.snapshot_async(disk_paths=["/"])

    print(snapshot.cpu.percent, snapshot.memory.percent)
    for disk in snapshot.disks:
        print(disk.path, disk.percent)
    for gpu in snapshot.gpus:
        print(gpu.name, gpu.utilization_percent, gpu.memory_used_bytes)


asyncio.run(main())
```

Os coletores individuais também estão disponíveis: `MetricsUtils.cpu(interval=...)`, `MetricsUtils.memory()`, `MetricsUtils.disk(path)`, `MetricsUtils.disks(paths)`, `MetricsUtils.gpus()` — e suas variantes `*_async`. Cada um retorna uma dataclass tipada (`CPUMetrics`, `MemoryMetrics`, `DiskMetrics`, `GPUMetrics`, `SystemMetrics`) com um helper `to_dict()` para serialização JSON.

!!! warning "Um disco: use `disk_async`, não `disks_async([path])`"
    As duas variantes tratam erro de caminho de formas opostas, e a diferença
    aparece justamente num endpoint de métrica:

    ```python
    import asyncio

    from tempest_fastapi_sdk.utils import DiskMetrics, MetricsUtils


    async def main() -> None:
        """Compare as duas leituras do mesmo caminho inexistente."""
        vazio = await MetricsUtils.disks_async(["/mnt/sumiu"])
        print(vazio)  # [] — o erro virou linha de log, e o payload sai sem o bloco

        try:
            disco: DiskMetrics = await MetricsUtils.disk_async("/mnt/sumiu")
        except FileNotFoundError as exc:
            print(f"propagou: {exc}")


    asyncio.run(main())
    ```

    `disks_async` loga e pula porque a lista é plural — um caminho ruim não
    deveria derrubar os outros quatro. Para um caminho só isso vira ausência
    silenciosa: o dashboard mostra "sem disco" onde havia falha de permissão ou
    mount que sumiu. Quem passa vários caminhos **e** quer falhar pede
    `disks(paths, strict=True)` (ou `disks_async(paths, strict=True)`).

## #3 Sondas periódicas — CPU, memória, disco e Redis ao longo do tempo

O `MetricsUtils` responde o valor de agora. Para um painel com a série, três
sondas leem num intervalo e publicam gauges num
[`MetricSink`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metric-sinks.md), com o mesmo `start()`/`stop()` idempotente
da `QueueBacklogProbe`:

| Sonda | Gauges | Intervalo padrão | Extra |
| --- | --- | --- | --- |
| `HostResourceProbe` | `host.cpu_percent`, `host.memory_percent`, `host.disk_percent` | 60 s | `[metrics]` |
| `ProcessResourceProbe` | `process.cpu_percent`, `process.rss_bytes` (rótulo `pid`) | 30 s | `[metrics]` |
| `RedisInfoProbe` | `redis.used_memory_bytes`, `redis.connected_clients` | 30 s | cliente Redis (`[cache]`) |

```python
# src/api/app.py
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis

from tempest_fastapi_sdk.metrics import (
    HostResourceProbe,
    ProcessResourceProbe,
    RedisInfoProbe,
    RedisLatencyStore,
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Liga as sondas com a aplicação."""
    redis = Redis.from_url("redis://localhost:6379/0")
    store = RedisLatencyStore(redis)
    probes = [
        HostResourceProbe(sink=store, disk_path="/", history=True),
        ProcessResourceProbe(sink=store, labels={"role": "api"}, history=True),
        RedisInfoProbe(redis, sink=store, history=True),
    ]
    store.start()
    for probe in probes:
        probe.start()
    yield
    for probe in probes:
        await probe.stop()
    await store.stop()
    await redis.aclose()


app = FastAPI(lifespan=lifespan)
```

A `RedisInfoProbe` aceita outros campos por
`fields=(RedisInfoFieldEnum.MAXMEMORY, ...)`: `MAXMEMORY` (`0` é sem limite),
`BLOCKED_CLIENTS` e `EVICTED_KEYS` (total desde o boot do servidor). Ela lê só
as seções do `INFO` que os campos pedem. Cliente de cluster não é suportado.

### Histórico: `history=True`

Gauge guarda só o valor atual. Com `history=True` a sonda também passa cada
leitura para `sink.record()`, então o `RedisLatencyStore` agrega por janela e
o [`LatencyRollup`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-rollup.md) guarda média e máximo por hora na tabela.
Para guardar cada leitura (não média e máximo por janela) nas últimas horas,
ligue `gauge_history_s` no store
([Histórico curto de um gauge](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-store.md#historico-curto-de-um-gauge)).

O valor entra sem conversão: em `summarize("host.cpu_percent", ...)`, os
campos `mean_ms` e `max_ms` estão na unidade do gauge (percentual, bytes,
clientes), apesar do sufixo. Os percentis saem das faixas do store; antes de
usar p95 de uma dessas chaves, defina `buckets_ms` para ela.

!!! warning "Não use `history=True` com `PrometheusSink`"
    O `PrometheusSink` divide por 1000 o que o `record` recebe, porque trata o
    valor como milissegundos. O histórico do gauge já fica no servidor
    Prometheus.

### Um processo ou a máquina

`MetricsUtils.process(pid=None)` lê um processo (o próprio, por padrão) sem
bloquear e devolve `ProcessMetrics` (`cpu_percent`, `rss_bytes`, `vms_bytes`,
`num_threads`, `num_fds`, `pid`):

```python
from tempest_fastapi_sdk.utils import MetricsUtils, ProcessMetrics

MetricsUtils.process()
later: ProcessMetrics = MetricsUtils.process()
print(later.pid, later.cpu_percent, later.rss_bytes)
```

- `cpu_percent` é o uso desde a leitura anterior do mesmo PID, então a
  primeira chamada devolve `0.0`. É por núcleo, como no `top`: quatro threads
  ocupadas passam de 100.
- Pelo mesmo motivo, a `HostResourceProbe` e a `ProcessResourceProbe` esperam
  um intervalo antes da primeira leitura. A `RedisInfoProbe` lê ao ligar.
- `num_fds` é `None` onde o sistema não informa (Windows).

!!! warning "Em container, `host.*` é a máquina inteira"
    O `psutil` lê o `/proc`, que não conhece o limite do cgroup: num container
    com `--memory 256m --cpus 1` numa máquina de 24 CPUs, ele reportou as 24
    CPUs e a memória total da máquina. Para o consumo do seu serviço, use a
    `ProcessResourceProbe`.

!!! info "Vários workers"
    Ligue a `ProcessResourceProbe` em cada worker: o rótulo `pid` separa as
    séries. `HostResourceProbe` e `RedisInfoProbe` medem a mesma coisa em todos
    eles; no gauge o último vence, sem soma, e no histórico a contagem de
    amostras cresce com o número de workers.

Uma leitura que falha vira uma linha de log e a próxima rodada segue. A
`RedisInfoProbe` registra só o nome da classe do erro, sem a URL nem a senha.

## #4 Métricas de produto — contagem por dia, visitantes únicos e funil

Quantos pedidos por dia? Quantas pessoas diferentes visitaram na semana? Quantas
que começaram o cadastro terminaram? O `ProductMetrics` guarda essas respostas no
Redis que você já usa, uma chave por dia, e cada dia some sozinho quando a
retenção acaba.

O store recebe um cliente pronto (`redis.asyncio.Redis`). O exemplo roda com
`fakeredis`:

```python
import asyncio
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk.metrics import DailySeries, ProductMetrics

ANA: str = "8c1f0e6b"
BIA: str = "d42a97c3"


async def main() -> None:
    """Grava dois dias e lê o intervalo."""
    metrics: ProductMetrics = ProductMetrics(
        FakeAsyncRedis(), retention_days=90, tz=ZoneInfo("America/Sao_Paulo")
    )
    today: date = metrics.today()
    yesterday: date = today - timedelta(days=1)

    await metrics.count("order.paid")
    await metrics.count("order.paid")
    orders: DailySeries = await metrics.counts("order.paid", yesterday, today)
    print([item.value for item in orders.days], orders.total)

    await metrics.unique("visit", ANA, yesterday)
    await metrics.unique("visit", ANA)
    await metrics.unique("visit", BIA)
    visits: DailySeries = await metrics.uniques("visit", yesterday, today)
    print([item.value for item in visits.days], visits.total)

    await metrics.journey("signup.started", ANA)
    await metrics.journey("signup.started", BIA)
    await metrics.journey("signup.finished", ANA)
    steps: list[str] = ["signup.started", "signup.finished"]
    for step in await metrics.funnel(steps, today, today):
        print(step.step, step.sessions, step.conversion)


asyncio.run(main())
```

```text
[0, 2] 2
[1, 2] 2
signup.started 2 1.0
signup.finished 1 0.5
```

- **`count`** soma um no dia. Sem `day`, é hoje no fuso de `tz` (UTC por padrão).
- **`count(nome, amount=7)`** soma 7 numa chamada só *(v1.15.0+)*. Serve para
  média: quando a sessão compra, some quantas buscas ela fez, conte a compra em
  outro nome e divida os dois totais do dia. Abaixo de 1, levanta `ValueError`.
- **`unique`** conta pessoas diferentes. Ana veio nos dois dias e conta uma vez:
  o `total` é 2, não 3.
- **`journey`** marca que uma sessão chegou a uma etapa, e `conversion` é a parte
  da primeira etapa.
- As leituras incluem o primeiro e o último dia. Dia sem dado vem como `0`.

### O identificador vai anonimizado

`member` e `session` chegam ao Redis como você passou. Nunca mande IP, e-mail ou
id do usuário: mande um hash com chave. Para o IP, ele é o
[`hash_client_ip`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/utilities.md#contar-sem-guardar-o-ip-hash_client_ip):

```python
from fastapi import FastAPI, Request
from redis.asyncio import Redis

from tempest_fastapi_sdk.metrics import ProductMetrics
from tempest_fastapi_sdk.utils import get_client_ip, hash_client_ip

SECRET: str = "troque-por-uma-chave-do-ambiente"
app: FastAPI = FastAPI()
metrics: ProductMetrics = ProductMetrics(Redis.from_url("redis://localhost:6379/0"))


@app.get("/landing")
async def landing(request: Request) -> dict[str, str]:
    """Conta o visitante do dia sem guardar o IP."""
    ip: str = get_client_ip(request, trusted_header="x-real-ip")
    visitor: str | None = hash_client_ip(ip, SECRET, "visits")
    if visitor is not None:
        await metrics.unique("visit", visitor)
    return {"page": "landing"}
```

!!! warning "Aqui a finalidade não leva a data"
    Com `"visits:2026-12-24"`, a mesma pessoa tem um hash por dia. Cada dia
    continua certo, mas o `total` do intervalo vira a soma dos dias.

### No painel do admin

A série já sai pronta para os cards: `series.points` é o que o `MetricSeries`
recebe, e dois intervalos dão um `MetricTrend`. Esta área mostra o período que a
pessoa escolher, comparado com o anterior:

```python
from datetime import date, timedelta

from pydantic import BaseModel, Field
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.admin import (
    AdminSite,
    DateRangeFilter,
    MetricsArea,
    MetricSeries,
    MetricTrend,
)
from tempest_fastapi_sdk.metrics import DailySeries, ProductMetrics

metrics: ProductMetrics = ProductMetrics(Redis.from_url("redis://localhost:6379/0"))


class OrdersSchema(BaseModel):
    per_day: MetricSeries = Field(title="Pedidos pagos por dia")
    trend: MetricTrend = Field(title="Pedidos pagos no período")


class OrdersService:
    def __init__(self, session: AsyncSession) -> None:
        self.session: AsyncSession = session

    async def collect(self, start: date, end: date) -> OrdersSchema:
        """Lê o período pedido e o anterior, do mesmo tamanho."""
        length: timedelta = end - start + timedelta(days=1)
        current: DailySeries = await metrics.counts("order.paid", start, end)
        previous: DailySeries = await metrics.counts(
            "order.paid", start - length, end - length
        )
        return OrdersSchema(
            per_day=MetricSeries(current.points, kind="bar", show_total=True),
            trend=MetricTrend(value=current.total, previous=previous.total),
        )


site: AdminSite = AdminSite(
    title="Loja",
    metrics_areas=[
        MetricsArea(
            "Pedidos",
            OrdersSchema,
            provider=OrdersService,
            method="collect",
            date_range=DateRangeFilter(default_days=7, max_days=30),
        )
    ],
)
```

O card de tendência mostra o total com a seta e a variação (`↑ +50.0%`). O filtro
de período e os outros cards estão em
[Dashboard: cards, indicadores e mapa](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/admin/dashboard.md#periodo-deate-na-pagina-date_range).

### Retenção e falha

- Cada dia some no fim do dia, em UTC, mais `retention_days`: 90 por padrão, até
  3650. Escrever de novo não estende o prazo.
- O dia que já passou da retenção vem como `0`, e um intervalo maior que ela
  levanta `ValueError`. No painel, deixe `max_days` até a metade de
  `retention_days`: o card lê também o período anterior.
- Escrita que o Redis recusa vira um aviso no logger `tempest.metrics`, sem o
  identificador, e a requisição segue. Leitura que falha levanta a exceção.
- Os únicos são uma **estimativa**: o Redis guarda um HyperLogLog, não quem veio.
  A margem de erro está na
  [página do `tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/product-metrics/),
  onde o código mora. `count` é exato.

### Testando sem Redis

Nos testes de unidade, `FakeProductMetricsRedis` substitui o cliente Redis sem
precisar de `fakeredis[lua]` nem de `lupa`. Ele executa os seis scripts Lua do
`ProductMetrics` (incluindo o de `batch()`) em memória, guarda visitantes únicos
e etapas de funil em `set[str]` (contagem exata, não aproximada) e expõe
leitores para conferir o que foi gravado sem montar a chave à mão:

```python
import asyncio
from datetime import date

from tempest_fastapi_sdk.metrics import ProductMetrics
from tempest_fastapi_sdk.testing.fakes import FakeProductMetricsRedis


async def main() -> None:
    """Grava e inspeciona métricas sem subir Redis."""
    redis: FakeProductMetricsRedis = FakeProductMetricsRedis()
    metrics: ProductMetrics = ProductMetrics(redis, prefix="app:metrics")
    today: date = metrics.today()

    await metrics.count("signup", amount=2)
    await metrics.unique("visitor", "hash-a")
    await metrics.journey("onboarding", "sess-1")

    assert redis.count("app:metrics", "signup", today) == 2
    assert redis.members("app:metrics", "visitor", today) == {"hash-a"}
    assert redis.members("app:metrics", "onboarding", today, kind="step") == {
        "sess-1"
    }
    assert redis.expires_at("app:metrics", "count", "signup", today) is not None


asyncio.run(main())
```

- `count(prefix, name, day)` devolve o total do dia (ou `0`).
- `members(prefix, name, day, *, kind="unique")` devolve uma cópia do `set` de
  membros (`kind="step"` para etapas de `journey`).
- `expires_at(prefix, kind, name, day)` devolve o timestamp Unix enviado ao
  `EXPIREAT` (ou `None` se nada foi gravado para aquele dia).

### Backfills estritos e escrita em lote

No caminho de requisição, uma falha de Redis é apenas logada em
`tempest.metrics` para não derrubar a chamada. Em um backfill que apaga a chave
legada depois de copiar, passe `strict=True` (no construtor ou na chamada) para
a falha propagar. Para gravar várias métricas num único round trip atômico, use
`async with metrics.batch()`:

```python
import asyncio
from datetime import date

from tempest_fastapi_sdk.metrics import ProductMetrics
from tempest_fastapi_sdk.testing.fakes import FakeProductMetricsRedis


async def backfill_day(metrics: ProductMetrics, day: date, total: int) -> None:
    """Copia contadores legados garantindo que a escrita no Redis passou."""
    async with metrics.batch(strict=True) as batch:
        batch.count("visits", day, amount=total)
        batch.unique("visitor", "hash-legacy-1", day)


async def main() -> None:
    """Executa um backfill estrito em lote."""
    redis: FakeProductMetricsRedis = FakeProductMetricsRedis()
    metrics: ProductMetrics = ProductMetrics(redis, prefix="app:metrics", strict=True)
    today: date = metrics.today()
    await backfill_day(metrics, today, 42)
    print(redis.count("app:metrics", "visits", today))  # 42


asyncio.run(main())
```

## Recap

- **Caminho #1 (`[prometheus]`)** — `PrometheusMiddleware` + `make_prometheus_router` expõem séries RED/USE (`http_requests_total`, `http_request_duration_seconds`, `http_requests_in_progress`) num `GET /metrics` pronto pra scrape. É o que você liga em produção — com `dependencies=[make_token_dependency(token)]`, porque sem isso o endpoint é público.
- **Caminho #2 (`[metrics]`)** — `MetricsUtils` entrega um snapshot instantâneo de CPU / memória / disco / GPU num endpoint custom. Sem exporter Prometheus — é a foto sob demanda do host.
- **Caminho #3** — `HostResourceProbe`, `ProcessResourceProbe` e `RedisInfoProbe` publicam gauges num `MetricSink`; com `history=True`, o valor também vai para o histórico.
- **Caminho #4** — `ProductMetrics` conta por dia, estima visitantes únicos e mede funil no Redis, com retenção. `series.points` vai direto para o `MetricSeries` do admin, e o identificador vai sempre anonimizado.

## Próximos passos

- [Observabilidade](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/observability.md) — como combinar métricas com request-id, logging estruturado e o `HTTPClient` tipado.
- [Logging](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/logging.md) — logging estruturado, arquivos por nível e o endpoint `/logs`.

# Latência por rota no Redis (multi-worker)

Você quer saber, no painel admin, quanto cada rota demora: volume, erros,
mínimo, p50, p95, p99 e máximo por janela de tempo, e qual foi o pior request
da janela (quando aconteceu, que status respondeu, quem fez). A API roda com
vários workers do uvicorn, e você não tem um Prometheus com PromQL para
consultar.

O `PrometheusMiddleware` resolve o template da rota, mas o registry dele é
por processo: cada worker tem o próprio histograma. O `RedisLatencyStore`
junta todos os workers num histograma por janela, no Redis que você
provavelmente já tem, e o `LatencyMiddleware` alimenta esse store com cada
request.

!!! info "Instalação"
    O store só precisa de um cliente Redis assíncrono:
    `uv add "tempest-fastapi-sdk[cache]"` traz o `redis`. Nos testes, o
    `fakeredis` (com `lupa`, que roda os scripts Lua) serve igual.

## Gravar e ler

Use `record` para gravar uma duração e `summarize` para ler o resumo de um
intervalo. O `RedisLatencyStore` é um
[`MetricSink`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metric-sinks.md): `record` só acumula em memória, sem I/O, e
`flush` manda o acumulado para o Redis.

```python
import asyncio
from datetime import UTC, datetime, timedelta

from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk.metrics import LatencySummary, RedisLatencyStore


async def main() -> None:
    """Dois "workers" gravam no mesmo Redis; um terceiro lê o resumo."""
    redis: FakeAsyncRedis = FakeAsyncRedis()
    worker_a: RedisLatencyStore = RedisLatencyStore(redis)
    worker_b: RedisLatencyStore = RedisLatencyStore(redis)
    for ms in range(1, 101):
        worker_a.record("http.request", float(ms), labels={"route": "/items"})
        worker_b.record(
            "http.request",
            float(ms + 100),
            outcome="error",
            labels={"route": "/items"},
            exemplar={"user_id": f"u-{ms}"},
        )
    await worker_a.flush()
    await worker_b.flush()

    now: datetime = datetime.now(UTC)
    summary: LatencySummary = await worker_a.summarize(
        "http.request",
        start=now - timedelta(minutes=5),
        end=now + timedelta(minutes=1),
        labels={"route": "/items"},
    )
    print(summary.count, summary.errors, summary.min_ms, summary.max_ms)
    print(summary.p50_ms, summary.p95_ms, summary.p99_ms)
    print(summary.max_exemplar)


asyncio.run(main())
```

Imprime (rodado com `fakeredis` 2.37.1):

```text
200 100 1.0 200.0
100.0 190.0 198.0
{'user_id': 'u-100'}
```

Pedaço por pedaço:

* Os dois stores têm buffers separados, como dois workers. O `flush` de cada
  um soma no **mesmo** hash do Redis: `count` 200, `errors` 100.
* `outcome` diferente de `"ok"` conta em `errors`.
* `min_ms` e `max_ms` são exatos. O exemplar acompanha o máximo: o request de
  200 ms foi o `u-100`.
* `p50_ms`, `p95_ms` e `p99_ms` são estimados pelo histograma (veja
  [Precisão dos percentis](#precisao-dos-percentis)). Os valores reais aqui
  seriam 100,5, 190,5 e 198,5.
* `labels` filtra as séries: toda série que tem **todos** os pares passados
  entra no resumo. Sem `labels`, entram todas as séries da chave.

!!! tip "Só o que foi descarregado aparece"
    `summarize` lê o Redis. O que ainda está no buffer de um worker aparece
    depois do próximo `flush` dele (a cada `flush_interval_s` segundos).

## A aplicação completa

Use o `LatencyMiddleware` para medir toda rota HTTP e o lifespan para ligar e
desligar o flush periódico. A rota de admin lê o resumo de uma rota.

```python
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI, Request
from pydantic import JsonValue
from redis.asyncio import Redis

from tempest_fastapi_sdk.api import LatencyMiddleware
from tempest_fastapi_sdk.metrics import LatencyPoint, LatencySummary, RedisLatencyStore

redis: Redis = Redis.from_url("redis://localhost:6379/0")
store: RedisLatencyStore = RedisLatencyStore(
    redis,
    prefix="latency",
    window_seconds=60,
    flush_interval_s=5,
    buckets_ms={
        "http": (25, 50, 100, 250, 500, 1000, 2500, 5000, 10000),
        "dependency": (50, 100, 250, 500, 1000, 2500, 5000, 15000, 30000, 60000),
    },
    ttl_seconds=3600,
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Liga o flush periódico e descarrega o buffer no shutdown."""
    store.start()
    try:
        yield
    finally:
        await store.stop()
        await redis.aclose()


def principal(request: Request) -> Mapping[str, JsonValue]:
    """Atributos do exemplar: quem fez o request."""
    return {"principal_id": getattr(request.state, "user_id", None)}


app: FastAPI = FastAPI(lifespan=lifespan)
app.add_middleware(
    LatencyMiddleware,
    sink=store,
    attributes=principal,
    exempt_paths=("/health",),
)


@app.get("/items/{item_id}")
async def get_item(item_id: int, request: Request) -> dict[str, int]:
    """Uma rota qualquer; o middleware a mede pelo template."""
    request.state.user_id = "u-42"
    return {"id": item_id}


@app.get("/admin/latency")
async def route_latency(route: str, method: str = "GET", minutes: int = 15) -> LatencySummary:
    """Resumo de uma rota nos últimos ``minutes`` minutos."""
    now: datetime = datetime.now(UTC)
    return await store.summarize(
        "http.request",
        start=now - timedelta(minutes=minutes),
        end=now,
        labels={"route": route, "method": method},
    )


@app.get("/admin/latency/series")
async def route_latency_series(route: str, minutes: int = 60) -> list[LatencyPoint]:
    """Uma linha por janela, para o gráfico."""
    now: datetime = datetime.now(UTC)
    return await store.series(
        "http.request",
        start=now - timedelta(minutes=minutes),
        end=now,
        labels={"route": route},
    )
```

O que cada parte faz:

* `store.start()` cria a task que chama `flush()` a cada `flush_interval_s`
  segundos. `await store.stop()` cancela a task e descarrega o buffer uma
  última vez, para o shutdown não perder o último intervalo. As duas
  chamadas podem se repetir sem efeito.
* O middleware grava cada request na chave `"http.request"`, com os labels
  `method` e `route`. A rota é o **template** (`/items/{item_id}`), nunca a
  URL, então a cardinalidade fica limitada às rotas que existem. Request que
  não casou com rota nenhuma usa `route="<unmatched>"`.
* Resposta `5xx` grava `outcome="error"`. Exceção que propaga é
  classificada por `outcome_for_exception` (`error`, `timeout` ou
  `cancelled`).
* O exemplar de cada request leva `status`, `at` (fim do request, ISO-8601
  UTC), `path` (o path do request; *(v1.7.0+)* com o token de
  `/auth/password-reset/{token}` e irmãos trocado por `[REDACTED]`, porque o
  store guarda o exemplar e o `LatencyRollup` o copia para a tabela —
  `redact_capability_urls=False` desliga), `request_id` quando a resposta traz
  `X-Request-ID`, e o que `attributes` devolver. `attributes` roda depois da
  resposta, então enxerga o `request.state` que a dependência de autenticação
  preencheu.
* `exempt_paths` (igualdade) e `exempt_prefixes` (prefixo) ficam fora da
  medição.
* `LatencySummary` e `LatencyPoint` são dataclasses: o FastAPI as serializa
  como resposta da rota sem schema extra.

Com três requests em `/items/{id}`, `GET /admin/latency?route=/items/{item_id}`
respondeu assim (rodado com o `TestClient` e `fakeredis`):

```json
{"count": 3, "errors": 0, "sum_ms": 2.59, "mean_ms": 0.86, "min_ms": 0.52,
 "p50_ms": 0.92, "p95_ms": 1.28, "p99_ms": 1.32, "max_ms": 1.33,
 "max_exemplar": {"status": 200, "at": "2026-12-21T19:36:24.118478+00:00",
                  "path": "/items/0", "principal_id": "u-42"},
 "buckets": {"25.0": 3}}
```

!!! warning "Proteja a rota de admin"
    O resumo expõe a estrutura das rotas e o principal do pior request.
    Monte a rota atrás da autenticação do admin (por exemplo, uma
    dependência de `make_token_dependency`).

O middleware aceita qualquer `MetricSink`: com um `PrometheusSink` ou um
`FanOutSink(store, prometheus_sink)`, o mesmo request vai para os dois.

## Faixas por família

Use `buckets_ms` para dar a cada tipo de medição as próprias faixas. Faixas de
HTTP (milissegundos a poucos segundos) não servem para uma chamada externa
lenta nem para uma task de minutos.

A família é a parte da chave antes do primeiro ponto: `"http.request"` usa
`buckets_ms["http"]`, `"task.send_email"` usa `buckets_ms["task"]`. Uma chave
inteira em `buckets_ms` vence a família dela. Chave que não casa com nenhuma
usa `default_buckets_ms` (5 ms a 10 s).

```python
from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk.metrics import RedisLatencyStore

store: RedisLatencyStore = RedisLatencyStore(
    FakeAsyncRedis(),
    buckets_ms={
        "http": (25, 50, 100, 250, 500, 1000, 2500, 5000, 10000),
        "task": (100, 500, 1000, 5000, 15000, 60000, 300000, 900000),
        "http.export": (1000, 5000, 30000, 120000),
    },
)
print(store.bounds_for("http.request")[-1])
print(store.bounds_for("http.export")[-1])
print(store.bounds_for("llm.chat")[-1])
```

Imprime `10000.0`, `120000.0` e `10000.0`.

Toda faixa ganha uma faixa aberta `+Inf` acima do maior limite. Ponha o maior
limite **acima do timeout** da operação: assim o p99 não cai na faixa aberta,
onde a estimativa só é limitada pelo máximo.

!!! tip "Outras medições no mesmo store"
    `timed(..., sink=store)` e `TaskMetrics(sink=store)` gravam no mesmo
    store, com chaves `"<layer>.<op>"` e `"<namespace>.<task>"`. Veja
    [Métricas: destinos plugáveis](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metric-sinks.md).

## Precisão dos percentis

Os percentis são estimados por interpolação linear dentro da faixa: o rank
`q * count` cai numa faixa, e o valor é interpolado entre o limite inferior e
o superior dela, como se as observações estivessem espalhadas por igual. Os
limites da faixa são presos ao `min_ms` e ao `max_ms` observados.

O erro, então, é no máximo a largura da faixa onde o percentil caiu. No
primeiro exemplo, faixas de 100 a 250 ms deram p95 de 190,0 para um valor
real de 190,5. Faixas estreitas em volta das latências que importam dão
respostas boas; um percentil na faixa `+Inf` só é limitado pelo máximo.

A função é pura e você pode chamá-la direto:

```python
from tempest_fastapi_sdk.metrics import estimate_percentile

buckets: list[tuple[float, int]] = [(10.0, 50), (20.0, 50)]
print(estimate_percentile(buckets, 0.5, min_ms=1.0, max_ms=20.0))
print(estimate_percentile(buckets, 0.99, min_ms=1.0, max_ms=20.0))
```

Imprime `10.0` e `19.8`.

## Listar chaves e séries de gauge

Use `keys(prefix)` e `gauges(key)` quando a página não sabe de antemão o que
existe: toda dependência `dep.*`, toda task `tasks.<nome>`, todo `pid` que
grava `process.rss_bytes`.

```python
import asyncio

from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk.metrics import GaugeReading, RedisLatencyStore


class Clock:
    """Um relógio que o exemplo avança à mão."""

    def __init__(self) -> None:
        """Começa em 2026-01-01T12:00:00Z."""
        self.now: float = 1_767_268_800.0

    def __call__(self) -> float:
        """Devolve o instante atual em segundos da época."""
        return self.now


async def main() -> None:
    """Lista chaves por prefixo e lê um gauge sem conhecer os rótulos."""
    clock: Clock = Clock()
    store: RedisLatencyStore = RedisLatencyStore(
        FakeAsyncRedis(), clock=clock, gauge_stale_after_s=60
    )
    store.record("dep.redis", 2.0)
    store.record("dep.openai", 900.0)
    store.record("tasks.send_email", 120.0)
    store.set_gauge("process.rss_bytes", 150e6, labels={"pid": "101"})
    await store.flush()

    clock.now += 120
    store.set_gauge("process.rss_bytes", 90e6, labels={"pid": "202"})
    await store.flush()

    print(await store.keys("dep."))
    print(await store.keys("tasks."))
    print(await store.gauge_keys())
    readings: list[GaugeReading] = await store.gauges("process.rss_bytes")
    for reading in readings:
        print(reading.labels, reading.value, reading.updated_at)


asyncio.run(main())
```

Imprime:

```text
['dep.openai', 'dep.redis']
['tasks.send_email']
['process.rss_bytes']
{'pid': '202'} 90000000.0 2026-01-01 12:02:00+00:00
```

* `keys(prefix="")` devolve, em ordem, as chaves com janela descarregada que
  começam com `prefix` (texto puro, sem curinga). A chave sai da lista quando
  o `delete_windows` remove a última janela dela, ou quando as janelas
  expiram pelo TTL.
* `gauges(key)` lê todas as séries do gauge e devolve `GaugeReading` com
  `labels`, `value` e `updated_at`, o horário em que o worker chamou
  `set_gauge`. `gauge_keys(prefix)` lista os gauges, como `keys` lista as
  chaves de janela.
* `gauge_stale_after_s=60` diz que série sem valor novo há mais de 60 s está
  parada: `gauge` e `gauges` a deixam de fora, e todo `flush` de gauge apaga
  as séries paradas dos gauges que escreve. Foi o que aconteceu com o
  `pid` 101 acima.
* `gauges(key, stale_after_s=...)` aplica outro limite só na leitura, sem
  apagar nada. `purge_stale_gauges(stale_after_s=...)` varre os gauges que
  nenhum worker escreve mais e devolve quantas séries removeu.

!!! warning "Rótulo de alta rotação"
    O `EXPIRE` vale para o hash inteiro do gauge, e os workers vivos o
    renovam a cada envio. Sem `gauge_stale_after_s`, cada reinício deixa o
    `pid` antigo no hash para sempre. Rótulo que muda a cada processo (`pid`,
    hostname de pod) pede o `gauge_stale_after_s`.

Série gravada por uma versão do SDK que ainda não guardava o horário volta
com `updated_at=None` e nunca conta como parada.

## Histórico curto de um gauge

Use `gauge_history_s` quando a página precisa ver um gauge **mudando**, não só
o valor de agora: a fila de tasks crescendo nos últimos 30 minutos, o RSS de
um processo subindo. O gauge continua guardando só o último valor; o
histórico é uma série à parte, com o horário de cada envio.

```python
import asyncio

from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk.metrics import GaugeSample, RedisLatencyStore


class Clock:
    """Um relógio que o exemplo avança à mão."""

    def __init__(self) -> None:
        """Começa em 2026-01-01T12:00:00Z."""
        self.now: float = 1_767_268_800.0

    def __call__(self) -> float:
        """Devolve o instante atual em segundos da época."""
        return self.now


async def main() -> None:
    """Guarda 30 minutos do backlog e lê a fila crescendo."""
    clock: Clock = Clock()
    store: RedisLatencyStore = RedisLatencyStore(
        FakeAsyncRedis(), clock=clock, gauge_history_s=1800
    )
    for backlog in [0.0, 3.0, 12.0, 40.0]:
        store.set_gauge("queue.backlog", backlog, labels={"queue": "taskiq"})
        await store.flush()
        clock.now += 15

    history: list[GaugeSample] = await store.gauge_history(
        "queue.backlog", labels={"queue": "taskiq"}
    )
    for sample in history:
        print(sample.at.time(), sample.value)


asyncio.run(main())
```

Imprime:

```text
12:00:00 0.0
12:00:15 3.0
12:00:30 12.0
12:00:45 40.0
```

* `gauge_history_s=1800` liga o histórico: cada `flush` grava, além do
  valor atual, uma amostra `(horário do set_gauge, valor)` por série, e apaga
  as amostras com mais de 1800 s. Sem o parâmetro (o padrão), nada muda: só o
  último valor fica no Redis.
* `gauge_history_max_samples` (padrão `DEFAULT_GAUGE_HISTORY_MAX_SAMPLES`,
  720) limita as amostras por série, as mais novas ficam. A chave tem o mesmo
  `ttl_seconds` das outras, renovado a cada envio.
* `gauge_history(key, labels=..., since=...)` devolve `GaugeSample` (`at`,
  `value`) da mais antiga para a mais nova; lista vazia quando não há nada.
  Os rótulos são exatos, como em `gauge`; descubra-os com `gauges(key)`.
  Quem só lê (a página do admin) pode construir o store sem
  `gauge_history_s`: as amostras gravadas pelo worker aparecem igual.
* Uma série ganha no máximo **uma amostra por `flush`**, o último valor
  setado antes dele. Com o `QueueBacklogProbe` a cada 15 s e o flush padrão de
  5 s, cada leitura do broker vira uma amostra.

!!! info "Por que não `sink.record()`"
    Gravar o backlog como latência (o `history=True` das sondas de recurso)
    entrega média e máximo por janela de `window_seconds`, não cada leitura,
    e paga o hash da janela com as faixas. Rodando 120 leituras de três
    séries (360 amostras, 30 min a 15 s, com o relógio real de
    `time.time()`) contra um Redis 7.4, o caminho de latência fez cerca de 14
    comandos Redis por amostra e ocupou 24 944 bytes; o histórico de gauge fez
    4 (`ZADD`, `ZREMRANGEBYSCORE`, `ZREMRANGEBYRANK`, `EXPIRE`) dentro do mesmo
    script Lua do gauge, sem ida e volta a mais, e ocupou 18 752 bytes
    (`MEMORY USAGE`), cerca de 52 bytes por amostra. O
    `LatencyRollup` continua sendo o caminho para o histórico de dias.

O comportamento acima é o de `tests/metrics/test_redis_latency_gauge_history.py`.

## Como o Redis guarda as janelas

Esta seção explica o que acontece no `flush`, para você dimensionar o Redis e
entender o que sobrevive a uma falha.

Cada `(chave, labels, janela)` vira um hash
`<prefix>:w:<chave>:<início>|<labels>`, escrito por **um** script Lua
atômico por `flush`:

* `HINCRBY` em `count`, `errors` e em cada faixa (`le:25.0`, `le:+Inf`);
  `HINCRBYFLOAT` em `sum_ms`;
* `min_ms` e `max_ms` com compare-and-set; o `max_exemplar` só é trocado
  junto com o máximo;
* TTL (`ttl_seconds`) renovado em toda chave tocada.

Por isso dois workers que descarregam ao mesmo tempo somam certo: cada
script roda inteiro antes do outro. `tests/metrics/test_redis_latency.py`
prova isso com dois subprocessos gravando num `fakeredis.TcpFakeServer` por
TCP (400 observações, mínimo e máximo de workers diferentes) e com dez
stores descarregando em paralelo.

As janelas são alinhadas à época (`início = floor(t / window_seconds) *
window_seconds`) pelo relógio do processo que gravou. Workers em máquinas com
relógios diferentes podem pôr o mesmo instante em janelas vizinhas.

!!! warning "Falha do Redis"
    `record` nunca fala com o Redis, então um Redis lento ou fora do ar não
    afeta a resposta. Um `flush` que falha é logado no logger
    `tempest.metrics`, e as janelas não enviadas voltam para o buffer. O
    buffer guarda no máximo `max_buffered_series` janelas (padrão 10 000);
    passando disso, a mais antiga é descartada e contada em
    `store.dropped_series`. Uma falha **depois** que o script rodou (timeout
    na resposta) pode contar aquela janela duas vezes no reenvio.

As leituras tocam várias chaves, então o store mira um Redis standalone (ou
um slot só de cluster, com uma `{hash tag}` no `prefix`).

## Consolidar janelas fechadas

Use `closed_windows` e `delete_windows` quando um job copia as janelas para
outro lugar (uma tabela de histórico) e depois as remove do Redis.

```python
import asyncio
from datetime import UTC, datetime

from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk.metrics import LatencyWindow, RedisLatencyStore, summarize_windows


async def consolidate(store: RedisLatencyStore, before: datetime | None = None) -> int:
    """Copia as janelas fechadas para outro lugar e só então as apaga."""
    moved: int = 0
    while windows := await store.closed_windows(before=before, limit=500):
        for window in windows:
            print(window.key, window.labels, window.start.isoformat(), window.count)
        await store.delete_windows(windows)
        moved += len(windows)
    return moved


async def main() -> None:
    """Grava numa janela antiga e consolida."""
    clock_now: float = datetime(2026, 1, 1, 12, 0, 5, tzinfo=UTC).timestamp()
    store: RedisLatencyStore = RedisLatencyStore(FakeAsyncRedis(), clock=lambda: clock_now)
    store.record("http.request", 12.0, labels={"route": "/items"})
    store.record("task.send_email", 850.0)
    await store.flush()
    before: datetime = datetime(2026, 1, 1, 13, tzinfo=UTC)
    windows: list[LatencyWindow] = await store.closed_windows(before=before)
    print(summarize_windows(windows).count)
    print(await consolidate(store, before))


asyncio.run(main())
```

Imprime:

```text
2
http.request {'route': '/items'} 2026-01-01T12:00:00+00:00 1
task.send_email {} 2026-01-01T12:00:00+00:00 1
2
```

* `closed_windows(before=None, limit=1000)` lista as janelas de **todas** as
  chaves que terminaram até `before`. Sem `before`, o corte é agora menos
  duas vezes `flush_interval_s`, para todo worker já ter descarregado aquela
  janela.
* Cada `LatencyWindow` traz `key`, `labels`, `start`, `window_seconds`,
  `count`, `errors`, `sum_ms`, `min_ms`, `max_ms`, `max_exemplar` e
  `buckets` (contagem por faixa, chave = limite superior em texto, `"+Inf"`
  incluído), tudo serializável em JSON.
* `delete_windows(windows)` remove **exatamente o que foi lido**. Se um flush
  atrasado somou observações depois da leitura, só o lido é subtraído e a
  sobra fica para a próxima leitura: nada se perde nem é contado duas vezes.
  Chame uma vez por leitura, e só depois que a cópia foi confirmada.
* `summarize_windows(windows)` faz a mesma fusão que o `summarize` sobre
  janelas que você guardou noutro lugar, e `summarize_steps(windows, 3600)`
  devolve um `LatencyPoint` por hora, como o `series`.

Para consolidar **sem** esvaziar o store que as páginas recentes leem, use
`unrolled_windows` e `mark_rolled` no lugar de `closed_windows` e
`delete_windows`. A janela consolidada ganha campos `rolled:*` (o quanto
dela já foi consolidado), continua legível por `windows`/`summarize` e sai
pelo TTL. A próxima leitura devolve só o que chegou depois da marca. A marca
vale só se a janela ainda tem o `rolled_count` com que foi lida, então
repetir `mark_rolled` com a mesma leitura não muda nada. O `LatencyRollup`
faz isso com `keep_windows=True`
([Latência histórica no banco](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-rollup.md)).

## Coleta pronta: lifespan, borda e relatório JSON

Use esta seção quando quiser ligar tudo de uma vez — store, monitor do event
loop, espera na fila do proxy — e ler o resultado por uma rota JSON, sem
escrever service nem schema.

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from redis.asyncio import Redis

from tempest_fastapi_sdk.api import (
    EdgeQueueMiddleware,
    LatencyMiddleware,
    RequestIDMiddleware,
    make_latency_router,
    principal_attributes,
)
from tempest_fastapi_sdk.core import LoopLagMonitor
from tempest_fastapi_sdk.metrics import PerformanceMetrics, RedisLatencyStore

redis: Redis = Redis.from_url("redis://localhost:6379/0")
store: RedisLatencyStore = RedisLatencyStore(redis, ttl_seconds=3600)
performance: PerformanceMetrics = PerformanceMetrics(
    store=store,
    monitors=[LoopLagMonitor(sink=store, block_threshold_ms=None)],
    enabled=True,
)


async def require_admin(x_admin_token: str = Header(default="")) -> None:
    """Deixa passar só quem manda o token de admin."""
    if x_admin_token != "troque-me":
        raise HTTPException(status_code=403)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Liga a coleta inteira e a desliga na ordem certa."""
    async with performance.lifespan():
        yield
    await redis.aclose()


orders: APIRouter = APIRouter()


@orders.get("/{order_id}")
async def get_order(order_id: int, request: Request) -> dict[str, int]:
    """Uma rota qualquer, montada sob ``/api/orders``."""
    request.state.auth_user = {"id": 42}
    return {"id": order_id}


app: FastAPI = FastAPI(lifespan=lifespan)
app.include_router(orders, prefix="/api/orders")
app.include_router(
    make_latency_router(store, dependencies=[Depends(require_admin)]),
    prefix="/api/metrics",
)
app.add_middleware(RequestIDMiddleware)
app.add_middleware(
    LatencyMiddleware,
    sink=store,
    attributes=principal_attributes("auth_user"),
    exempt_prefixes=("/api/metrics",),
)
app.add_middleware(EdgeQueueMiddleware, sink=store)
```

O que cada peça faz:

* `PerformanceMetrics` agrupa a coleta. `start()` anexa os `counters`
  (`QueryCounter`, `PoolMetrics`), liga o flush do `store` e os `monitors`
  (`LoopLagMonitor`); `stop()` desliga na ordem inversa — monitores, depois o
  `store.stop()` (que descarrega o buffer no Redis), e os counters por último.
  As duas chamadas são idempotentes, `lifespan()` (ou `async with
  performance:`) as compõe no lifespan do FastAPI ou do worker, e
  `enabled=False` transforma as duas em no-op, para medir o custo da própria
  instrumentação num teste de carga.
* `EdgeQueueMiddleware` lê `X-Request-Start` (o `$msec` do nginx, com ou sem
  `t=`) e grava a espera entre o proxy e o processo em `http.edge_queue`.
  Header ausente, malformado, no futuro ou acima de `max_ms` (60 s por
  padrão) não é medida e fica de fora. No nginx:
  `proxy_set_header X-Request-Start "t=${msec}";`. Adicione-o por último,
  para ser o mais externo. O parser puro é `edge_queue_ms(header, now)`.
* `principal_attributes("auth_user")` é o extrator `attributes` pronto: lê
  `request.state.auth_user.id` (ou `["id"]`, se for um dict) depois da
  resposta e devolve `{"user_id": <id ou None>}`, sem quebrar em rota
  pública. `id_field=` e `key=` trocam os nomes. O SDK não grava o principal
  em `request.state` sozinho, então `state_attr` é o nome que a sua
  dependência de auth usa.
* `make_latency_router(store, dependencies=[...])` monta
  `GET /latency?minutes=N`: as rotas do maior p95 para o menor, as
  dependências (lidas de `dep.<nome>`) — sem `dependency_names=`, cada
  `dep.<nome>` que o store ainda guarda, em ordem de nome, achada por
  `store.keys("dep.")` a cada requisição; com a lista, só aquelas, na ordem
  dada e mesmo sem medição (`count=0`) —, `pool_wait`, `pool_hold` e
  `loop_lag`. Cada série traz `count`, `errors`, média, p50, p95, p99, máximo e o `worst_request_id`
  (o `request_id` do pior caso, que leva às linhas dele no log). Série sem
  medição vem `null`. `minutes` tem teto em `store.ttl_seconds // 60`
  (`max_minutes=` baixa o teto; acima do TTL a fábrica recusa).

Rodando o exemplo com `fakeredis` no lugar do Redis, três `GET
/api/orders/{id}` e um flush, a rota sem o header de admin respondeu `403`,
e com ele, `?minutes=15` respondeu (números arredondados aqui):

```json
{"minutes": 15, "start": "2026-12-23T15:55:44.830221Z", "end": "2026-12-23T16:10:44.830221Z",
 "routes": [{"count": 3, "errors": 0, "mean_ms": 0.774, "p50_ms": 1.044, "p95_ms": 1.809,
             "p99_ms": 1.877, "max_ms": 1.894,
             "worst_request_id": "201ea2ff-1544-440f-987b-1e37c8e92e3d",
             "method": "GET", "route": "/api/orders/{order_id}"}],
 "dependencies": [], "pool_wait": null, "pool_hold": null, "loop_lag": null}
```

!!! warning "A rota expõe o mapa de rotas"
    Sem `dependencies=`, `make_latency_router` levanta `ValueError` na
    construção. `allow_unauthenticated=True` é a saída nomeada para um
    ambiente local que mais ninguém alcança.

!!! note "O template da rota leva o prefixo do `include_router`"
    O `route` gravado é o template completo (`/api/orders/{order_id}`), com
    os prefixos de `APIRouter(prefix=...)` e de `include_router(prefix=...)`.
    No FastAPI que o SDK exige, `scope["route"].path` não traz esses
    prefixos; o SDK lê o contexto efetivo da rota com
    `tempest_fastapi_sdk.api.route_template(scope)`, que você também pode usar
    no seu código. Séries gravadas antes da correção ficam com o nome sem o
    prefixo.

## Recap

* `RedisLatencyStore` é um `MetricSink`: `record` acumula em memória e
  `flush` soma no Redis por Lua atômico, por `(chave, labels, janela)`.
* `start()`/`await stop()` no lifespan ligam o flush periódico e descarregam
  no shutdown.
* `LatencyMiddleware(sink=...)` grava `http.request` com `method` e `route`
  (template), erro para `5xx` e um exemplar com status, horário e o que
  `attributes` devolver.
* `summarize` devolve count, errors, min, p50, p95, p99, max e o exemplar do
  máximo; `series` faz o mesmo passo a passo.
* `buckets_ms` dá faixas por família; o erro de um percentil é no máximo a
  largura da faixa onde ele cai.
* `closed_windows` + `delete_windows` são a porta para consolidar o histórico;
  `unrolled_windows` + `mark_rolled` consolidam mantendo as janelas no Redis.
* `keys(prefix)` lista as chaves; `gauges(key)` lista as séries de um gauge
  com o horário do envio, e `gauge_stale_after_s` expira a série parada.
* `gauge_history_s` guarda o histórico curto de cada gauge, lido por
  `gauge_history(key, labels=...)`.
* `PerformanceMetrics` liga e desliga a coleta na ordem certa;
  `EdgeQueueMiddleware` mede a fila do proxy; `make_latency_router` serve o
  relatório em JSON, atrás de `dependencies=`.

Veja também: [Métricas: destinos plugáveis](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metric-sinks.md),
[Métricas](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metrics.md) e
[Observabilidade por camada](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/layer-observability.md).

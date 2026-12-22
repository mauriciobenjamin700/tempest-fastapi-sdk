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
  janelas que você guardou noutro lugar.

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
* `closed_windows` + `delete_windows` são a porta para consolidar o histórico.

Veja também: [Métricas: destinos plugáveis](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metric-sinks.md),
[Métricas](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metrics.md) e
[Observabilidade por camada](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/layer-observability.md).

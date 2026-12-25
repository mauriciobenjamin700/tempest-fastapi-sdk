# Latência histórica no banco (rollup)

O [`RedisLatencyStore`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-store.md) guarda janelas curtas (um minuto)
por uma hora ou pouco mais. Para responder "como estava o p95 desta rota no
mês passado?" você precisa copiar essas janelas para uma tabela, agregadas
numa granularidade maior (uma hora), e apagar o que passou da retenção.

O `LatencyRollup` faz as três coisas:

* `flush()` lê as janelas fechadas do Redis, soma na linha da hora (contagem,
  erros, soma, faixas do histograma, mínimo dos mínimos, máximo dos máximos
  com o exemplar do máximo) e só depois do commit apaga do Redis;
* `purge()` apaga os resumos mais velhos que `retention_days` e, se você
  quiser, as amostras individuais (os requests lentos) por `created_at`;
* `summarize()` e `series()` respondem a partir da tabela, no mesmo formato
  do store.

!!! info "Instalação"
    Nada além do que o store já pede: um cliente Redis assíncrono
    (`[cache]`) e o driver do seu banco (`[postgres]` ou `[sqlite]`).

## A tabela

Componha o `LatencySummaryMixin` com o `BaseModel` do SDK, que traz `id`,
`created_at` e `updated_at`:

```python
from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.metrics import LatencySummaryMixin


class RouteLatencyModel(BaseModel, LatencySummaryMixin):
    """Uma linha por rota e por hora."""

    __tablename__ = "route_latency"
```

O mixin declara `key`, `labels` (JSON), `labels_hash`, `window_start`,
`window_seconds`, `count`, `errors`, `sum_ms`, `min_ms`, `max_ms`,
`max_exemplar` (JSON), `buckets` (JSON) e as duas colunas do diário de
confirmação, `pending_windows` (JSON) e `ack_pending`.

* A identidade da linha é `(key, labels_hash, window_start)`, com unique.
  O `labels_hash` é o SHA-256 do JSON canônico dos labels
  (`canonical_labels_hash`, chaves ordenadas, sem espaço). Um unique direto
  na coluna JSON não serve: o tipo `json` do PostgreSQL não tem operador de
  igualdade, e o texto do JSON muda com a ordem das chaves. Um texto de 64
  caracteres compara igual no SQLite e no PostgreSQL.
* Há índice em `(key, window_start)` para as leituras, em `window_start` para
  a retenção e em `ack_pending` para o diário.
* Gere a migration com o Alembic como de costume
  (`tempest db revision -m "route latency"`).

## Consolidar e ler

Use `flush` para mover as janelas fechadas e `summarize`/`series` para ler.
O exemplo abaixo roda com `fakeredis` e SQLite em memória; o relógio
injetado no store simula três horas de tráfego.

```python
import asyncio
from datetime import UTC, datetime, timedelta

from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.metrics import (
    LatencyPoint,
    LatencyRollup,
    LatencySummary,
    LatencySummaryMixin,
    RedisLatencyStore,
)


class RouteLatencyModel(BaseModel, LatencySummaryMixin):
    """Uma linha por rota e por hora."""

    __tablename__ = "route_latency"


class Clock:
    """Relógio ajustável, para simular a passagem do tempo."""

    def __init__(self, now: datetime) -> None:
        """Começa em ``now``."""
        self.now: datetime = now

    def __call__(self) -> float:
        """Devolve o instante atual em segundos epoch."""
        return self.now.timestamp()


async def main() -> None:
    """Grava três horas de latência, consolida e lê de volta da tabela."""
    db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    begin: datetime = datetime(2026, 3, 2, 9, tzinfo=UTC)
    clock: Clock = Clock(begin)
    store: RedisLatencyStore = RedisLatencyStore(
        FakeAsyncRedis(), clock=clock, ttl_seconds=6 * 3600
    )
    for minute in range(0, 180, 5):
        clock.now = begin + timedelta(minutes=minute)
        for ms in (12.0, 40.0, 95.0, 180.0 + minute):
            store.record(
                "http.request",
                ms,
                outcome="error" if ms > 300 else "ok",
                labels={"route": "/items"},
                exemplar={"minute": minute},
            )
    await store.flush()
    from_redis: LatencySummary = await store.summarize(
        "http.request", start=begin, end=begin + timedelta(hours=3)
    )

    clock.now = begin + timedelta(hours=3, minutes=1)
    rollup: LatencyRollup = LatencyRollup(
        store=store,
        model=RouteLatencyModel,
        db=db,
        granularity=timedelta(hours=1),
        retention_days=365,
    )
    print("consolidadas:", await rollup.flush())
    print("de novo:", await rollup.flush())

    from_table: LatencySummary = await rollup.summarize(
        "http.request", start=begin, end=begin + timedelta(hours=3)
    )
    print("igual ao Redis:", from_table == from_redis)
    print(
        from_table.count,
        from_table.errors,
        round(from_table.p95_ms or 0.0, 1),
        from_table.max_exemplar,
    )
    points: list[LatencyPoint] = await rollup.series(
        "http.request", start=begin, end=begin + timedelta(hours=3)
    )
    for point in points:
        print(
            point.start.isoformat(),
            point.summary.count,
            round(point.summary.p99_ms or 0.0, 1),
        )
    await db.disconnect()


asyncio.run(main())
```

Imprime (rodado com `fakeredis` 2.37.1):

```text
consolidadas: 36
de novo: 0
igual ao Redis: True
144 11 319.0 {'minute': 175}
2026-03-02T09:00:00+00:00 48 229.6
2026-03-02T10:00:00+00:00 48 292.6
2026-03-02T11:00:00+00:00 48 344.8
```

Pedaço por pedaço:

* `granularity=timedelta(hours=1)` agrupa as janelas de um minuto em linhas de
  uma hora, alinhadas ao epoch em UTC. Tem de ser múltiplo do
  `window_seconds` do store, para nenhuma janela cair em duas linhas; senão o
  construtor levanta `ValueError`.
* O segundo `flush` devolve `0`: o Redis já não tem janela fechada, então
  rodar de novo não soma nada.
* `summarize` lê da tabela e devolve um `LatencySummary` **igual** ao que o
  store devolvia para os mesmos dados: cada linha vira um `LatencyWindow` e
  passa pelo mesmo `summarize_windows`, então os percentis saem da mesma
  conta sobre o histograma somado (veja
  [Precisão dos percentis](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-store.md#precisao-dos-percentis)).
* `series` agrupa por passo; sem `step_seconds`, o passo é a granularidade.
  Com `step_seconds=86400` você tem um ponto por dia.
* `labels` filtra como no store: entram as séries que têm todos os pares
  pedidos.

!!! warning "O TTL do store limita o atraso do flush"
    O store guarda cada janela por `ttl_seconds` (3600 por padrão). Agende o
    `flush` com folga dentro disso (a cada 5 minutos, por exemplo): janela
    que expira antes do `flush` não chega à tabela.

!!! tip "Período longo não trava o loop"
    `windows` seleciona só as colunas que a `LatencyWindow` usa e lê em lotes
    de 500 linhas (`READ_PARTITION_ROWS`), devolvendo o controle ao event loop
    entre um lote e outro; `summarize` e `series` fundem as janelas em
    `asyncio.to_thread` a partir de 2000 (`THREAD_MERGE_MIN_WINDOWS`). Com
    43 200 linhas (20 rotas, 90 dias, por hora) num SQLite em memória, o maior
    intervalo sem o loop rodar caiu de 0,65–0,73 s para cerca de 0,04 s, na
    mesma máquina, três leituras de cada; o que sobra é a coleta de lixo da
    geração mais velha do Python. `TestLongReads` em
    `tests/metrics/test_rollup_keep.py` lê esse volume e falha se o loop
    passar mais de 0,5 s de CPU sem ceder.

## O que acontece se o processo cair no meio

O `flush` tem três passos por lote: o commit na tabela, o `delete_windows` no
Redis e a limpeza do diário. No mesmo commit em que soma as janelas, ele grava
em `pending_windows` de cada linha as janelas que ela recebeu, e marca
`ack_pending`. Todo `flush` começa refazendo o `delete_windows` das linhas
marcadas.

* **Caiu antes do commit:** nada foi gravado nem apagado; o próximo `flush`
  lê as mesmas janelas.
* **Caiu depois do commit e antes do delete:** o próximo `flush` refaz o
  delete a partir do diário e só então lê o Redis. As janelas não são somadas
  de novo. `TestCrash.test_crash_before_delete_does_not_double_count` em
  `tests/metrics/test_rollup.py` derruba o `delete_windows` e confere que a
  linha continua com 8 observações depois do segundo `flush`; com a releitura
  do diário desligada, o mesmo teste falha porque o segundo `flush` consolida
  as 4 janelas outra vez.
* **Caiu depois do delete e antes de limpar o diário:** o próximo `flush`
  refaz um delete de janelas que já não existem, o que não muda nada
  (`test_crash_after_delete_replays_harmlessly`). A exceção é um worker ter
  descarregado observações novas **na mesma janela do Redis** nesse
  intervalo: o delete repetido as remove sem consolidar. Isso exige a queda
  exatamente ali e uma escrita numa janela que já estava fechada.

O `delete_windows` apaga exatamente o que foi lido, então observações que um
worker atrasado somou numa janela depois da leitura ficam para o próximo
`flush` (`test_late_flush_between_read_and_delete`).

!!! warning "Um flush por vez"
    Dois `flush` simultâneos leem as mesmas janelas e os dois as somam.
    Chamadas na mesma instância já são serializadas por um `asyncio.Lock`;
    entre processos, agende pelo scheduler do SDK com lease
    (`tq.lifespan(scheduler=True)`), que dispara cada agendamento uma vez só
    mesmo com várias réplicas.

## Manter as janelas no Redis

Use `keep_windows=True` quando o mesmo store serve a página das últimas
horas (lida do Redis) e o histórico de meses (lido da tabela). Sem ele, o
`flush` apaga do Redis cada janela que consolida, e a página recente fica
vazia.

O exemplo também usa a engine e o `async_sessionmaker` que o serviço já tem,
e lista as chaves da tabela:

```python
import asyncio
from datetime import UTC, datetime

from fakeredis import FakeAsyncRedis
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.metrics import (
    LatencyRollup,
    LatencySummary,
    LatencySummaryMixin,
    RedisLatencyStore,
)


class RouteLatencyModel(BaseModel, LatencySummaryMixin):
    """Uma linha por rota e por hora."""

    __tablename__ = "route_latency"


class Clock:
    """Um relógio que o exemplo avança à mão."""

    def __init__(self) -> None:
        """Começa em 2026-01-01T12:00:05Z."""
        self.now: float = 1_767_268_805.0

    def __call__(self) -> float:
        """Devolve o instante atual em segundos da época."""
        return self.now


async def main() -> None:
    """Consolida mantendo as janelas no Redis, com a engine do serviço."""
    engine: AsyncEngine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    session_maker: async_sessionmaker[AsyncSession] = async_sessionmaker(
        engine, expire_on_commit=False
    )

    clock: Clock = Clock()
    store: RedisLatencyStore = RedisLatencyStore(FakeAsyncRedis(), clock=clock)
    rollup: LatencyRollup = LatencyRollup(
        store=store, model=RouteLatencyModel, db=session_maker, keep_windows=True
    )
    for ms in (10.0, 20.0, 30.0):
        store.record("http.request", ms, labels={"route": "/items"})
    store.record("tasks.send_email", 850.0)
    await store.flush()

    clock.now += 3600
    print(await rollup.flush(), await rollup.flush())

    start: datetime = datetime(2026, 1, 1, 12, tzinfo=UTC)
    end: datetime = datetime(2026, 1, 1, 13, tzinfo=UTC)
    recent: LatencySummary = await store.summarize("http.request", start=start, end=end)
    history: LatencySummary = await rollup.summarize("http.request", start=start, end=end)
    print(recent.count, history.count)
    print(await rollup.keys("tasks."))
    await engine.dispose()


asyncio.run(main())
```

Imprime:

```text
2 0
3 3
['tasks.send_email']
```

* Com `keep_windows=True`, o `flush` lê `unrolled_windows` e chama
  `mark_rolled` no lugar do `delete_windows`: a janela consolidada fica
  marcada no Redis, continua legível pelo store e sai pelo TTL. O segundo
  `flush` devolve `0`, e o store e a tabela respondem as mesmas 3
  observações.
* Observação que chega numa janela já marcada é consolidada pelo próximo
  `flush`, na mesma linha da tabela, uma vez só
  (`test_late_observation_lands_in_the_same_row`).
* A marca é gravada no diário junto com o commit. Caiu entre o commit e a
  marca: o próximo `flush` refaz a marca e não soma de novo
  (`test_crash_between_commit_and_mark_does_not_duplicate`). Caiu depois da
  marca: refazê-la não muda nada, porque ela só vale enquanto a janela tem o
  `rolled_count` com que foi lida (`test_crash_after_mark_replays_harmlessly`).
  Os dois estão em `tests/metrics/test_rollup_keep.py`.
* Cada `flush` lê toda janela fechada que ainda está no Redis, marcada ou
  não, então o custo acompanha o `ttl_seconds` do store.
* `db=` aceita o `AsyncDatabaseManager` do SDK ou o `async_sessionmaker` do
  serviço, adotado por `AsyncDatabaseManager.from_session_maker`: mesma
  engine, mesmo pool, e o SQLite em memória dos testes é o mesmo banco. Para
  adotar só a engine, use `AsyncDatabaseManager.from_engine(engine)`. O
  manager adotado não cria engine no `connect()` nem a fecha no
  `disconnect()`, porque ela é do serviço.
* `keys(prefix, start=..., end=...)` faz um `SELECT DISTINCT key` na tabela,
  filtrado pelo prefixo (texto puro: `%` e `_` valem eles mesmos) e pelo
  período.

## A aplicação completa

Use o `TaskQueue` para agendar `flush` a cada 5 minutos e `purge` uma vez
por dia, uma rota de admin que lê `series`, e uma área de métricas do painel
admin (`MetricsArea`) alimentada pela mesma série.

```python
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta

from fastapi import Depends, FastAPI
from pydantic import BaseModel as Schema
from pydantic import Field
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.admin import (
    AdminSite,
    DateRangeFilter,
    MetricSeries,
    MetricsArea,
)
from tempest_fastapi_sdk.metrics import (
    LatencyPoint,
    LatencyRollup,
    LatencySummaryMixin,
    RedisLatencyStore,
)
from tempest_fastapi_sdk.tasks import TaskQueue


class RouteLatencyModel(BaseModel, LatencySummaryMixin):
    """Resumo de latência: uma linha por rota e por hora."""

    __tablename__ = "route_latency"


class SlowRequestModel(BaseModel):
    """Amostra individual de request lento, guardada por 30 dias."""

    __tablename__ = "slow_requests"


db: AsyncDatabaseManager = AsyncDatabaseManager("postgresql+asyncpg://app@db/app")
redis: Redis = Redis.from_url("redis://localhost:6379/0")
store: RedisLatencyStore = RedisLatencyStore(redis, window_seconds=60, ttl_seconds=3600)
rollup: LatencyRollup = LatencyRollup(
    store=store,
    model=RouteLatencyModel,
    db=db,
    granularity=timedelta(hours=1),
    retention_days=365,
    sample_model=SlowRequestModel,
    sample_retention_days=30,
)

tq: TaskQueue = TaskQueue.redis("redis://localhost:6379/1", resources=[db])


tq.schedule_rollup(rollup)


async def task_queue() -> AsyncIterator[TaskQueue]:
    """Abre a fila e roda o agendador no processo web, com lease."""
    async with tq.lifespan(scheduler=True) as queue:
        yield queue


app: FastAPI = FastAPI(dependencies=[Depends(task_queue, scope="lifespan")])


class LatencyPointSchema(Schema):
    start: datetime
    count: int
    errors: int
    p50_ms: float | None
    p95_ms: float | None
    p99_ms: float | None
    max_ms: float | None


@app.get("/admin/latency/series")
async def latency_series(
    route: str, days: int = 7
) -> list[LatencyPointSchema]:
    """Série horária de uma rota nos últimos ``days`` dias."""
    end: datetime = datetime.now(UTC)
    points: list[LatencyPoint] = await rollup.series(
        "http.request",
        start=end - timedelta(days=days),
        end=end,
        labels={"route": route},
    )
    return [
        LatencyPointSchema(
            start=point.start,
            count=point.summary.count,
            errors=point.summary.errors,
            p50_ms=point.summary.p50_ms,
            p95_ms=point.summary.p95_ms,
            p99_ms=point.summary.p99_ms,
            max_ms=point.summary.max_ms,
        )
        for point in points
    ]


class LatencyMetricsSchema(Schema):
    p95: MetricSeries = Field(title="p95 por dia (ms)")
    volume: MetricSeries = Field(title="Requests por dia")


class LatencyMetricsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def collect(self, start: date, end: date) -> LatencyMetricsSchema:
        points: list[LatencyPoint] = await rollup.series(
            "http.request",
            start=datetime.combine(start, time.min, UTC),
            end=datetime.combine(end + timedelta(days=1), time.min, UTC),
            step_seconds=86400,
        )
        return LatencyMetricsSchema(
            p95=MetricSeries(
                [(p.start.date(), p.summary.p95_ms or 0.0) for p in points],
                unit="ms",
            ),
            volume=MetricSeries(
                [(p.start.date(), float(p.summary.count)) for p in points],
                kind="bar",
                show_total=True,
            ),
        )


site: AdminSite = AdminSite(
    title="Operação",
    metrics_areas=[
        MetricsArea(
            "Latência",
            LatencyMetricsSchema,
            provider=LatencyMetricsService,
            method="collect",
            date_range=DateRangeFilter(default_days=7, max_days=90),
        )
    ],
)
```

* `tq.schedule_rollup(rollup)` registra as tasks `latency_rollup:flush`
  (a cada 5 min) e `latency_rollup:purge` (à meia-noite UTC); ajuste com
  `flush_cron=`, `purge_cron=` (`None` não registra o purge),
  `cron_offset=` e `name=`, um por rollup na mesma fila. O
  `tq.lifespan(scheduler=True)` roda o agendador no processo web atrás de
  um lease no Redis, então só uma réplica agenda.
* `purge()` apaga as linhas de `route_latency` cujo `window_start` passou de
  `retention_days` (o período que a linha descreve, então consolidar tarde um
  período antigo não estica a vida dele) e as de `slow_requests` cujo
  `created_at` passou de `sample_retention_days`.
* A rota `/admin/latency/series` devolve um ponto por hora, com p50, p95,
  p99 e máximo.
* No painel admin, `LatencyMetricsService.collect` recebe o período do
  `DateRangeFilter` e monta dois `MetricSeries` com `step_seconds=86400`:
  o p95 por dia em linha e o volume por dia em barras.

## Retenção de qualquer tabela

Use `purge_older_than` para aplicar retenção em qualquer tabela com uma
coluna de data UTC, não só nas do rollup:

```python
import asyncio
from datetime import UTC, datetime, timedelta

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.db import purge_older_than


class AuditTrailModel(BaseModel):
    """Trilha de auditoria guardada por 90 dias."""

    __tablename__ = "audit_trail"


async def main() -> None:
    """Grava dez linhas, uma por dia, e apaga as de mais de três dias."""
    db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    now: datetime = datetime(2026, 6, 1, tzinfo=UTC)
    async with db.transaction() as session:
        for days in range(10):
            session.add(AuditTrailModel(created_at=now - timedelta(days=days, hours=1)))
    deleted: int = await purge_older_than(
        db, AuditTrailModel, "created_at", days=3, batch_size=2, now=now
    )
    print(deleted)
    await db.disconnect()


asyncio.run(main())
```

Imprime:

```text
7
```

* Apaga por chave primária em lotes de `batch_size`, cada lote na própria
  transação; nenhum lote segura a tabela por muito tempo.
* Se cair no meio, os lotes já confirmados ficam apagados e o resto continua
  lá; rodar de novo termina o trabalho.
* A coluna pode ser `UtcDateTime` ou `NaiveUtcDateTime` (o `created_at` do
  `BaseModel` é) ou `DateTime(timezone=True)`, que recebem o corte em UTC com
  fuso. Coluna `DateTime` sem fuso (`TIMESTAMP WITHOUT TIME ZONE`) recebe o
  mesmo instante sem fuso, em UTC, porque o asyncpg recusa valor com fuso
  nela; os valores dela precisam estar em UTC
  (`test_naive_column_gets_a_naive_cutoff` em `tests/db/test_retention.py`).
* `db=` aceita também o `async_sessionmaker` do serviço.
* Sem broker para agendar, o
  [`run_periodically`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/background-tasks.md#apagar-linhas-velhas-todo-dia)
  chama a limpeza todo dia dentro do próprio serviço.

## Recap

* `LatencySummaryMixin` dá as colunas, o unique em
  `(key, labels_hash, window_start)` e os índices.
* `LatencyRollup.flush()` consolida na granularidade escolhida, grava o
  diário no mesmo commit e só então apaga do Redis; uma queda entre o commit e
  o delete não conta nada duas vezes.
* `summarize()` e `series()` leem da tabela com a mesma matemática do store,
  em lotes, sem travar o loop num período longo.
* `keep_windows=True` marca em vez de apagar, e as páginas recentes continuam
  lendo o store; `keys()` lista as chaves da tabela; `db=` aceita o
  `async_sessionmaker` do serviço.
* `purge()` aplica `retention_days` aos resumos e `sample_retention_days` às
  amostras; `purge_older_than` faz o mesmo para qualquer tabela.
* Agende `flush` e `purge` com `tq.schedule_rollup` e o lease do scheduler.

Veja também: [Latência por rota no Redis](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-store.md),
[Filas e tarefas](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/queue-tasks.md) e
[Painel admin: dashboard](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/admin/dashboard.md).

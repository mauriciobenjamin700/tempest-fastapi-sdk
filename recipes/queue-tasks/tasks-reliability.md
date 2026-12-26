# Confiabilidade e observabilidade das tarefas

Use para ligar retry tipado, dead-letter, métricas Prometheus por tarefa e o painel de dead-letter no admin.

Parte da receita [Fila e Tarefas](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/queue-tasks.md).

Tarefa que só roda no worker precisa de três coisas que o TaskIQ tem, mas espalhadas: **retry**, **dead-letter** e **métricas**. O `TaskQueue` expõe as três como middleware opt-in — chame **antes do `connect()`**, e nada toca a API de middleware do broker.

## Retry tipado

`RetryPolicy` carrega a config de retry como labels; `enable_retries()` instala o middleware do TaskIQ que as lê:

```python
from tempest_fastapi_sdk.tasks import RetryPolicy, TaskQueue

tq: TaskQueue = TaskQueue.rabbitmq("amqp://guest:guest@localhost:5672/")
tq.enable_retries(default_max_retries=3)


@tq.task(name="reports:nightly", retry=RetryPolicy(max_retries=5))
async def nightly() -> None:
    ...   # re-executada até 5x em caso de erro
```

## Dead-letter — pra onde vão as falhas terminais

Quando uma tarefa falha **sem retry configurado**, ou depois de esgotar os retries, a chamada vai pro seu `DeadLetterSink` exatamente uma vez. O destino é seu — um canal do `MessageBroker`, uma linha no banco, um alerta. O SDK não assume backend:

```python
from tempest_fastapi_sdk.tasks import DeadLetter, TaskQueue

from src.queue import mq


tq: TaskQueue = TaskQueue.rabbitmq("amqp://guest:guest@localhost:5672/")


async def to_dlq(dead_letter: DeadLetter) -> None:
    await mq.publish("tasks.dead", {
        "task": dead_letter.task_name,
        "args": dead_letter.args,
        "error": str(dead_letter.exception),
        "retries": dead_letter.retries,
    })


tq.dead_letter(to_dlq, default_max_retries=3)
```

Qualquer função `async` que receba um `DeadLetter` serve de sink, com o nome de parâmetro que você quiser — `async def to_dlq(letter: DeadLetter)` passa no mypy e no basedpyright do mesmo jeito.

!!! tip "Combine com o retry"
    Passe o **mesmo** `default_max_retries` pro `enable_retries` e pro `dead_letter`: assim o ponto de "retries esgotados" bate pras tarefas que não definem `max_retries` próprio. A ordem de instalação não importa — o dead-letter decide sozinho, lendo as labels da mensagem e procurando o middleware de retry no broker.

!!! warning "Sem `enable_retries()`, a primeira falha é a última"
    Uma tarefa com `RetryPolicy` só é repetida com `tq.enable_retries()`. Sem ele, desde a 1.14.0, o sink recebe a primeira falha; antes ela não era registrada. Uma exceção fora dos tipos da política também chega na hora, e `Context.requeue()` não chega.

!!! warning "Mensagem que o worker não consegue rodar também vira dead-letter"
    O `Receiver` do TaskIQ volta **sem ack** quando o corpo não decodifica
    ou quando a mensagem nomeia uma tarefa que o worker não registrou
    (tarefa renomeada num deploy, produtor numa versão mais nova). O
    `TaskQueue` trata essas duas antes do receiver: cada sink do
    `dead_letter` recebe um `DeadLetter` com `retries=0` (`exception` é o
    erro do formatter, com `task_name` vazio, ou um `UnknownTaskError`
    nomeando a tarefa) e a mensagem recebe ack.

    Medido com o receiver real contra containers, uma mensagem com corpo
    inválido, uma com tarefa desconhecida e uma válida: antes da correção o
    `RedisStreamBroker` deixava **2** no `XPENDING` com o worker vivo, e o
    `AioPikaBroker` deixava 2 sem ack, que voltavam como `messages_ready`
    para o próximo worker depois que o processo saía. Com a correção os dois
    brokers terminam com zero pendente e os dois `DeadLetter` chegam ao sink.

    Sem sink, as duas se separam. Corpo que não decodifica não roda em
    worker nenhum, então recebe ack mesmo assim. Tarefa desconhecida pode
    ser uma que um worker mais novo conhece (deploy gradual), então fica
    **sem ack**, como o receiver a deixa, e o SDK loga um warning uma vez
    por nome de tarefa no processo. Medido do mesmo jeito sem sink: o
    `RedisStreamBroker` ficou com 1 no `XPENDING` (a tarefa desconhecida) e
    o `AioPikaBroker` com 1 sem ack, que voltou como `messages_ready` depois
    que o worker saiu; o corpo inválido recebeu ack nos dois. Registre um
    sink (o `DbDeadLetterSink` abaixo, com a ação **requeue**) para a
    tarefa desconhecida sair da fila e poder ser reenfileirada depois.

## Métricas Prometheus por tarefa

`TaskMetrics` conta execuções (por status) e histograma de duração, rotulados por tarefa, no **mesmo** `/metrics` do SDK. Passe o `registry` que o `make_prometheus_router` raspa: sem ele, as séries vão para o registry global do `prometheus-client`, que esse router não lê.

```python
from prometheus_client import CollectorRegistry

from tempest_fastapi_sdk.api import make_prometheus_registry
from tempest_fastapi_sdk.tasks import TaskMetrics, TaskQueue

registry: CollectorRegistry = make_prometheus_registry()
tq: TaskQueue = TaskQueue.rabbitmq("amqp://guest:guest@localhost:5672/")
tq.enable_metrics(TaskMetrics(registry=registry))   # tasks_runs_total{task,status} + tasks_duration_seconds{task}
```

Para a duração das tasks ir também para o destino dos outros medidores (um `MetricSink`), passe `sink=`; com `prometheus=False` vai só para o sink. Veja [Métricas: destinos plugáveis](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metric-sinks.md).

## Medidas do worker que sobrevivem ao restart

Use quando o sink precisa ser ligado e desligado junto com o worker, como o
[`RedisLatencyStore`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-store.md). O worker não roda o lifespan do
FastAPI; com `manage_sink=True` o `enable_metrics` faz isso por ele:

```python
from redis.asyncio import Redis

from tempest_fastapi_sdk.cache import AsyncRedisManager
from tempest_fastapi_sdk.metrics import RedisLatencyStore
from tempest_fastapi_sdk.tasks import TaskMetrics, TaskQueue

redis: Redis = Redis.from_url("redis://localhost:6379/0")
cache: AsyncRedisManager = AsyncRedisManager("redis://localhost:6379/0")
store: RedisLatencyStore = RedisLatencyStore(redis)

tq: TaskQueue = TaskQueue.redis("redis://localhost:6379/1")
tq.enable_metrics(
    TaskMetrics(sink=store, prometheus=False),
    resources=[cache],
    manage_sink=True,
)
```

- Sink com `start` e `stop` (inclusive dentro de um `FanOutSink`): o worker
  chama `start` ao subir e `stop` ao sair. O `stop` roda **antes** dos outros
  hooks de saída já registrados, então o último envio acontece com os recursos
  ainda conectados, venham eles de `resources=` do construtor, de `use()` ou do
  próprio `enable_metrics`. Verificado com Redis real e um worker `taskiq`
  derrubado com `SIGTERM` logo depois da task
  (`tests/tasks/test_worker_lifecycle_live.py`).
- `resources=` são conectados na subida e desconectados na saída. Não repita
  em `use()`, senão conectam duas vezes.
- Com o broker em memória, o "worker" é o processo que enfileira, normalmente
  a aplicação web, que já é dona dos recursos dela: nem `resources` nem o sink
  são tocados.
- Sem `manage_sink=True` (padrão), o `start`/`stop` continua por sua conta.
  Quem já liga o sink à mão não precisa mudar nada.

## Espera na fila, atraso do scheduler e backlog

Use quando a pergunta é "faltam workers?" ou "o scheduler está atrasando?". A duração sozinha não responde: uma task de 200 ms que esperou quatro minutos na fila parece saudável no painel.

```python
from prometheus_client import CollectorRegistry

from tempest_fastapi_sdk.api import make_prometheus_registry
from tempest_fastapi_sdk.metrics import RecordingSink
from tempest_fastapi_sdk.tasks import QueueBacklogProbe, TaskMetrics, TaskQueue

registry: CollectorRegistry = make_prometheus_registry()
sink: RecordingSink = RecordingSink()
tq: TaskQueue = TaskQueue.redis("redis://localhost:6379/0")
tq.enable_metrics(
    TaskMetrics(
        registry=registry,
        sink=sink,
        measure_wait=True,
        measure_schedule_delay=True,
    )
)
probe: QueueBacklogProbe = QueueBacklogProbe(tq, sink=sink, interval_s=15)
```

- **`measure_wait=True`** — o middleware grava o label `tempest_enqueued_at` (`ENQUEUED_AT_LABEL`) em todo envio: `Task.enqueue`, `enqueue_by_name`, `.kiq` cru, retry e envio do scheduler. O worker registra `agora - enqueued_at` antes de rodar a task, em `tasks_wait_seconds{task}` e na chave de sink `tasks.wait_ms` com label `task`. Retry é carimbado de novo: a espera conta a partir do retry.
- **`measure_schedule_delay=True`** — o scheduler do SDK grava `tempest_scheduled_for` (`SCHEDULED_FOR_LABEL`) com o horário em que o schedule vencia; depois que o envio chega ao broker, o middleware registra o atraso em `tasks_schedule_delay_seconds{task}` e `tasks.schedule_delay_ms`. Fica no processo que roda o scheduler, uma vez por disparo (retry não conta). Para `cron`, o vencimento é o início do minuto casado (o TaskIQ pula um minuto que o loop perdeu inteiro, em vez de enviá-lo atrasado); para `time`, o datetime configurado; para `interval`, o disparo anterior mais o intervalo, então o primeiro disparo depois do start sai sem carimbo.
- **`QueueBacklogProbe`** — lê o broker a cada `interval_s` e publica gauges no sink: `queue.backlog{queue}` (ainda não entregue a nenhum worker), `queue.pending{queue,group}` (entregue, sem ack) e `queue.oldest_age_s{queue}`. Chame `probe.start()` com a fila conectada e `await probe.stop()` antes de desconectar; os dois são idempotentes, e leitura que falha é logada sem derrubar o loop.

!!! tip "A fila crescendo nos últimos 30 minutos"
    O gauge guarda só o tamanho de agora. Para ver a curva, use como sink um `RedisLatencyStore(redis, gauge_history_s=1800)`: cada flush guarda também a leitura com o horário, e `await store.gauge_history("queue.backlog", labels={"queue": "taskiq"})` devolve as amostras da mais antiga para a mais nova. Veja [Histórico curto de um gauge](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-store.md#historico-curto-de-um-gauge).

!!! tip "Média e pico da fila por hora, durante meses"
    Com `QueueBacklogProbe(tq, sink=store, history=True)`, cada leitura vai também para o `sink.record()`, como nas [sondas de recurso](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metrics.md). O `LatencyRollup` guarda então a média e o máximo de cada janela no banco. No histograma o valor é a leitura, não milissegundos: `queue.backlog` conta mensagens e `queue.oldest_age_s` conta segundos.

!!! warning "Os dois lados precisam do `enable_metrics`"
    O carimbo é gravado por quem envia. Se a API enfileira sem o mesmo `enable_metrics(TaskMetrics(measure_wait=True))` do worker, a mensagem chega sem label e o worker não registra espera para ela. Faça a chamada no módulo que a API, o worker e o scheduler importam.

!!! note "Relógio de parede e skew"
    Envio e execução rodam em processos (e normalmente máquinas) diferentes, então os dois lados leem o relógio de parede (`time.time()`). O skew entre as máquinas entra direto no número; diferença negativa é registrada como `0`. O mesmo vale para `queue.oldest_age_s`, que compara o horário do id do stream (relógio do Redis) com o relógio deste processo.

O probe aceita também um broker TaskIQ cru
(`QueueBacklogProbe(broker, sink=sink)`), para o serviço que não usa
`TaskQueue`. Ele só lê o broker: nenhum middleware é instalado.

O que cada broker responde:

| Broker | `queue.backlog` | `queue.pending` | `queue.oldest_age_s` |
| --- | --- | --- | --- |
| Redis Streams (`TaskQueue.redis`) | `lag` do grupo no `XINFO GROUPS` (Redis 7.0+) | `pending` do grupo | o mais antigo entre o pendente (`XPENDING`) e o primeiro não entregue (`XRANGE`) |
| RabbitMQ (`TaskQueue.rabbitmq`) | `message_count` de um `queue.declare` passivo por fila de task | não publicado | não publicado |
| Em memória | recusado no construtor (`TypeError`): a task roda no envio, não há fila | — | — |

O `XLEN` **não** é o backlog: o TaskIQ dá ack sem apagar a entrada, então o tamanho do stream guarda toda task já processada até alguém aparar. Quando o Redis não consegue calcular o `lag` (entradas apagadas no meio do stream), o gauge de backlog fica de fora naquela rodada. No RabbitMQ, o protocolo AMQP não informa ao cliente as mensagens sem ack nem a idade da mais antiga, então esses dois gauges não são inventados.

**Recap:** `measure_wait` mostra se falta worker, `measure_schedule_delay` mostra se o scheduler atrasa, e o `QueueBacklogProbe` mostra o que está parado agora, antes de alguém pegar.

## Painel de dead-letter no admin

O `DeadLetterSink` diz *o que* fazer com a falha; pra **ver e reprocessar** as falhas, persista-as numa tabela e mostre no admin. `DbDeadLetterSink` grava cada falha terminal; `make_dead_letter_admin_model` monta um `AdminModel` read-mostly (filtra por task, busca no erro, exporta) com uma ação em massa **requeue** opcional.

```python
from tempest_fastapi_sdk.admin import AdminSite
from tempest_fastapi_sdk.tasks import (
    DbDeadLetterSink,
    TaskQueue,
    make_dead_letter_admin_model,
    make_dead_letter_model,
)

from src.core.resources import db   # AsyncDatabaseManager


DeadLetterModel = make_dead_letter_model()   # ou herde BaseDeadLetterModel na mão

tq: TaskQueue = TaskQueue.rabbitmq("amqp://guest:guest@localhost:5672/")
tq.dead_letter(DbDeadLetterSink(db, DeadLetterModel))   # persiste falhas terminais

site: AdminSite = AdminSite(title="Ops")
site.register(make_dead_letter_admin_model(DeadLetterModel, tq=tq))   # painel + requeue
```

O `tq=` liga a ação **requeue**: o operador seleciona linhas, reenfileira cada chamada com os `args`/`kwargs` guardados e as linhas reprocessadas são apagadas.

### O que a linha guarda — e o serviço com LGPD

Por padrão, cada linha do `DbDeadLetterSink` guarda:

| Coluna | Conteúdo |
| --- | --- |
| `error` | A mensagem da exceção depois do `redact_rejected_values` (o `DETAIL` do Postgres, com o valor da linha, e o `input_value` da validação saem) e da `RedactionPolicy` padrão (e-mail, `Bearer`, JWT, `token=`/`password=`…). |
| `traceback` | Os frames em `arquivo:linha in função`, o mais interno por último — nunca linha de código nem variável local. Aparece no detalhe do painel. |
| `args` / `kwargs` | A chamada inteira, para o **requeue** poder rodá-la de novo. |
| `requeueable` | `True` quando `args`/`kwargs` são a chamada inteira. |

Task que recebe conteúdo do usuário leva esse conteúdo para a tabela e para
a tela do admin. `store_arguments` decide o que fica: `False` grava `[]`/`{}`,
e uma função recebe o `DeadLetter` e devolve o `(args, kwargs)` a guardar —
só os ids, por exemplo:

```python
from typing import Any

from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.tasks import (
    DbDeadLetterSink,
    DeadLetter,
    TaskQueue,
    make_dead_letter_model,
)

DeadLetterModel = make_dead_letter_model()


def only_ids(dead_letter: DeadLetter) -> tuple[list[Any], dict[str, Any]]:
    return [], {"essay_id": dead_letter.kwargs.get("essay_id")}


def wire_dead_letters(tq: TaskQueue, db: AsyncDatabaseManager) -> None:
    tq.dead_letter(DbDeadLetterSink(db, DeadLetterModel, store_arguments=only_ids))
```

Uma `essays:grade(essay_id="e-42", text="minha redação")` que levanta
`RuntimeError("falhou para ana@example.com token=abc")` vira a linha
`error="falhou para [REDACTED] token=[REDACTED]"`, `args=[]`,
`kwargs={"essay_id": "e-42"}`, `requeueable=False`, e o `traceback` termina
em `...:16 in grade`. O texto da redação não chega ao banco.

Linha com `requeueable=False` não é reenfileirada: rodar a task com
argumentos que não são os da chamada é outra chamada. O **requeue** pula a
linha, mantém-na na tabela e diz `Skipped 1 (arguments not stored).`

O mesmo sink serve no `MessageBroker.dead_letter`, onde o corpo da mensagem
vem em `kwargs["body"]` — `store_arguments=False` deixa o corpo fora.

`policy=None` grava a mensagem sem a `RedactionPolicy`, e
`redact_exception=None` lê a exceção como foi levantada; os dois juntos
reproduzem a gravação crua de antes.

!!! note "Migração"
    `BaseDeadLetterModel` ganhou duas colunas: `traceback` (`Text`,
    nullable) e `requeueable` (`Boolean`, `server_default` verdadeiro). Gere
    a migração com o Alembic; as linhas que já existem ficam com
    `traceback` nulo e `requeueable` verdadeiro, que é o que elas eram.

!!! info "Sem clonar o Flower"
    O TaskIQ não expõe estado vivo da fila (o Flower é específico do Celery), então este painel **não** tenta mostrar jobs pendentes/em execução. Ele mostra o que é real e persistido: as falhas terminais.

Pra um inventário "quais tasks existem", `task_inventory(tq)` devolve `list[TaskInfo]` (nome / schedule / retry) lido direto do broker — sirva como JSON, log, ou sua própria página:

```python
from tempest_fastapi_sdk.tasks import task_inventory

from src.tasks import tq


for info in task_inventory(tq):
    print(info.name, info.schedule, info.retry_on_error, info.max_retries)
```

## Limite de jobs por dono

Use quando um job caro (transcrição, exportação) não pode deixar um usuário encher a fila. `OwnerSlotLimiter` conta no Redis quantos jobs cada dono tem, e a vaga que ninguém devolve expira sozinha em `ttl_seconds`:

```python
from redis.asyncio import Redis

from tempest_fastapi_sdk.exceptions import TooManyRequestsException
from tempest_fastapi_sdk.tasks import OwnerSlotLimiter

slots: OwnerSlotLimiter = OwnerSlotLimiter(
    Redis.from_url("redis://localhost:6379/0"),
    limit=3,
    ttl_seconds=600,
)


async def reserve(user_id: str) -> str:
    """Reserva uma vaga antes de enfileirar.

    Args:
        user_id (str): O dono do job.

    Returns:
        str: O token da vaga, para enviar junto com o job.

    Raises:
        TooManyRequestsException: Quando o dono já tem 3 jobs.
    """
    token: str | None = await slots.acquire(f"user:{user_id}")
    if token is None:
        raise TooManyRequestsException()
    return token


async def run(token: str) -> None:
    """Roda o job, renovando a vaga, e a devolve no fim.

    Args:
        token (str): O que o reserve() devolveu.
    """
    async with slots.hold(token):
        ...
```

Numa tarefa que será repetida, use `renew` e libere só na última falha, porque o `hold` devolve a vaga já na primeira. Mais no site do [`tempest-workers`](https://mauriciobenjamin700.github.io/tempest-workers/recipes/slots/).

### Com o `JobStore`: a vaga volta sozinha

Use quando o trabalho já é um [job com status](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/jobs.md): o `JobStore` reserva a vaga no `enqueue` e a devolve quando o job termina. É opcional e pede duas coisas: o `JobSlotMixin` no model, que cria a coluna `slot_token` (gere a migração; ela aceita nulo), e o limitador em `slots=`:

```python
from fastapi import APIRouter
from redis.asyncio import Redis

from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.tasks import (
    BaseJobModel,
    JobSlotMixin,
    JobStore,
    OwnerSlotLimiter,
)


class JobModel(JobSlotMixin, BaseJobModel):
    """A tabela de jobs, com a coluna `slot_token`."""

    __tablename__ = "jobs"


db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
store: JobStore[JobModel] = JobStore(
    db,
    model=JobModel,
    stale_after=300.0,
    slots=OwnerSlotLimiter(
        Redis.from_url("redis://localhost:6379/0"),
        limit=3,
        ttl_seconds=600,
    ),
)
router: APIRouter = APIRouter(prefix="/api/exports")


@router.post("/{user_id}")
async def start_export(user_id: str) -> dict[str, str]:
    """Aceita a exportação, ou responde 429.

    Args:
        user_id (str): O dono do job.

    Returns:
        dict[str, str]: O id do job.
    """
    job: JobModel = await store.enqueue("export", owner=f"user:{user_id}")
    return {"job_id": str(job.id)}
```

Com `slots=`, o `owner` é obrigatório no `enqueue`. O quarto job do mesmo dono levanta `JobOwnerLimitException` (`429`, `JOB_OWNER_LIMIT_REACHED`) e nenhuma linha é gravada. Sem o mixin no model, o `JobStore` recusa na construção, com `TypeError`. Sem `slots=`, nada muda, e a tabela não precisa da coluna.

| O que acontece com o job | A vaga |
| --- | --- |
| `enqueue` | reservada antes de gravar a linha; volta se a gravação falhar |
| `claim`, `report_progress`, `is_cancelled` com o job rodando | renovada |
| volta para `queued` no `reclaim_stale`, ou é reenviado pelo `redispatch_queued` | mantida e renovada |
| `succeed`, `fail`, `cancel`, `reclaim_stale` que desiste | devolvida, depois do commit do status novo |

!!! tip "Escolha o `ttl_seconds` pelo maior intervalo sem renovação"
    O `ProgressTracker` e o `cancellation_watch` renovam a cada verificação, então um job mais longo que o TTL mantém a vaga. Sem nenhum dos dois, o TTL precisa cobrir a execução inteira. A espera na fila também conta, até o `claim` ou o próximo `redispatch_queued`. Se a vaga expirar antes do `claim`, o job roda mesmo assim, fora da conta, e um `WARNING` avisa.

!!! warning "Redis fora do ar"
    No `enqueue`, o erro do cliente Redis sobe e o job **não** é aceito: aceitar sem contar desligaria o limite justamente quando ninguém está olhando. Para aceitar assim mesmo, capture `redis.exceptions.RedisError` e enfileire por um segundo `JobStore` sem `slots=`. Em todo o resto, a falha só vira um `WARNING`: o job muda de status normalmente e a vaga expira pelo TTL. Renovar e devolver esperam no máximo 5 segundos por chamada. A reserva do `enqueue` não tem esse teto: configure `socket_timeout` no cliente Redis.

Três cuidados:

- **Todo `JobStore` que fecha jobs dessa tabela precisa do mesmo `slots=`**, inclusive o do painel admin. Um store sem ele cancela o job, mas a vaga só volta pelo TTL. Apagar a linha também não devolve a vaga.
- **O `cancel` devolve a vaga na hora**, e o worker ainda leva até a próxima verificação para parar. Nesse intervalo o dono pode ter um job a mais rodando.
- **O token traz o dono em texto claro** e fica na linha depois que o job termina. A coluna está em `__secret_columns__`, então o painel não a mostra; não a devolva na sua API. Se o dono é um IP, trate a tabela como dado pessoal.

As transições, a disputa pelo limite e o Redis fora do ar estão em `tests/tasks/test_jobs_slots.py`.

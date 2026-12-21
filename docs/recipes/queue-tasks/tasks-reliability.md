---
description: "Use para ligar confiabilidade nas tarefas em background; contém `RetryPolicy` tipado, dead-letter de falha terminal, métricas Prometheus por tarefa e painel no admin."
---

# Confiabilidade e observabilidade das tarefas

Use para ligar retry tipado, dead-letter, métricas Prometheus por tarefa e o painel de dead-letter no admin.

Parte da receita [Fila e Tarefas](../queue-tasks.md).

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
    Passe o **mesmo** `default_max_retries` pro `enable_retries` e pro `dead_letter`: assim o ponto de "retries esgotados" bate pras tarefas que não definem `max_retries` próprio. A ordem de instalação não importa — o dead-letter decide sozinho lendo as labels da mensagem.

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

Para a duração das tasks ir também para o destino dos outros medidores (um `MetricSink`), passe `sink=`; com `prometheus=False` vai só para o sink. Veja [Métricas: destinos plugáveis](../metric-sinks.md).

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
| `error` | A mensagem da exceção depois do `redact_database_errors` (o `DETAIL` do Postgres, com o valor da linha, sai) e da `RedactionPolicy` padrão (e-mail, `Bearer`, JWT, `token=`/`password=`…). |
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

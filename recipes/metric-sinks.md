# Métricas: destinos plugáveis (sinks)

Você quer ver no mesmo painel a latência de uma rota, a duração de uma task e
o tempo de uma chamada a um provedor externo de LLM. Sem um destino comum,
cada medidor fala com o seu: `@timed` só loga, `TaskMetrics` só fala
Prometheus, e o trecho no meio de uma função vira um `time.perf_counter()`
escrito à mão.

Esta receita mostra o `MetricSink`, o destino que todos os medidores do SDK
aceitam, e como apontar `timed` (agora também como context manager) e
`TaskMetrics` para ele.

!!! info "Instalação"
    `timed`, `MetricSink`, `FanOutSink` e `RecordingSink` funcionam só com o
    pacote base. O `PrometheusSink` precisa do extra `[prometheus]`
    (`uv add "tempest-fastapi-sdk[prometheus]"`), importado só quando você o
    constrói.

## Medir um trecho com `timed`

Use `with timed(...)` ou `async with timed(...)` quando o que você quer medir
é um trecho, não uma função inteira. O bloco ganha o mesmo tratamento do
decorator: span OpenTelemetry (com `[otel]`), acúmulo em `layer_timings_ctx`
e linha de log estruturada. Com `sink=`, cada medição vai também para o
destino.

```python
import asyncio

from tempest_fastapi_sdk.core import timed
from tempest_fastapi_sdk.metrics import RecordingSink

sink: RecordingSink = RecordingSink()


async def ask_llm(model: str, prompt: str) -> str:
    """Simula a chamada a um provedor externo de LLM."""
    async with timed("llm", op="chat", sink=sink, labels={"model": model}):
        await asyncio.sleep(0.05)
        return f"resposta para {prompt!r}"


def render_report(rows: int) -> str:
    """Trecho síncrono medido no meio de uma função maior."""
    with timed("report", op="render", sink=sink):
        body: str = "\n".join(f"linha {i}" for i in range(rows))
    return body


async def main() -> None:
    """Mede um trecho async e um sync e mostra o que o sink recebeu."""
    await ask_llm("gpt-x", "oi")
    render_report(3)
    for record in sink.records:
        print(record.key, record.outcome, record.labels)


asyncio.run(main())
```

A saída:

```text
llm.chat ok {'model': 'gpt-x'}
report.render ok {}
```

O que acontece aqui:

* A chave do sink é `"<layer>.<op>"`, o mesmo nome do span. Na forma de
  bloco, `op` é obrigatório: sem ele, entrar no bloco levanta `ValueError`.
* `labels` vai para o sink como está. Use só valores de baixa cardinalidade
  (modelo, provedor), nunca um id por requisição.
* O sink recebe **toda** medição. O `threshold_ms` continua filtrando só o
  log.
* `RecordingSink` guarda tudo em memória. Ele existe para teste; em produção
  você usa um sink de verdade, como o `PrometheusSink` abaixo.

O decorator continua igual e aceita os mesmos `sink=` e `labels=`:
`@timed("service", sink=sink)`. O `@instrument_layer` também aceita os dois e
repassa a cada método.

!!! tip "O exemplar"
    `exemplar=` leva atributos livres desta medição (id da requisição, id do
    principal) para um sink que guarda uma amostra da pior chamada. Valor
    que só existe dentro do bloco entra pelo `as`:
    `timer.exemplar["response_id"] = resp.id`.

!!! warning "Uma instância por bloco"
    Entrar de novo numa instância que ainda está medindo levanta
    `RuntimeError`. `with timed(...):` já cria uma por bloco; o problema só
    aparece se você guardar a instância e reusá-la em paralelo.

## Como o bloco terminou: o `outcome`

Use o `outcome` para separar no painel erro de timeout. O sink recebe um dos
quatro valores de `MetricOutcomeEnum`:

| `outcome` | Quando |
| --- | --- |
| `ok` | O bloco terminou sem exceção. |
| `error` | Qualquer outra exceção. |
| `timeout` | Exceção cuja classe, ou uma base, tem `Timeout` no nome: `TimeoutError`, `httpx.ReadTimeout`, `APITimeoutError` de clientes no estilo OpenAI. |
| `cancelled` | `asyncio.CancelledError`. |

```python
import asyncio

from tempest_fastapi_sdk.core import timed
from tempest_fastapi_sdk.metrics import RecordingSink

sink: RecordingSink = RecordingSink()


async def slow_call() -> None:
    """Uma chamada que estoura o próprio prazo."""
    async with asyncio.timeout(0.01):
        await asyncio.sleep(1)


async def main() -> None:
    """Mostra o outcome de cada forma de terminar."""
    async with timed("ext", op="ok", sink=sink):
        pass
    try:
        async with timed("ext", op="error", sink=sink):
            raise ValueError("payload inválido")
    except ValueError:
        pass
    try:
        async with timed("ext", op="timeout", sink=sink):
            await slow_call()
    except TimeoutError:
        pass
    try:
        async with asyncio.timeout(0.01):
            async with timed("ext", op="cancelled", sink=sink):
                await asyncio.sleep(1)
    except TimeoutError:
        pass
    print([(record.key, record.outcome) for record in sink.records])


asyncio.run(main())
```

A saída:

```text
[('ext.ok', 'ok'), ('ext.error', 'error'), ('ext.timeout', 'timeout'), ('ext.cancelled', 'cancelled')]
```

Repare no último caso: o prazo está **fora** do bloco do `timed`, então o que
chega ao bloco é o cancelamento, e o `TimeoutError` só aparece do lado de
fora. Para o timeout ser contado como `timeout`, ponha o `timed` por fora do
prazo.

A linha de log do `timed` não muda: continua com `outcome` `"ok"` ou
`"error"`, e o nome da exceção em `error`. Os quatro valores são do sink.

## Mandar para o Prometheus com `PrometheusSink`

Use o `PrometheusSink` quando o destino é o `/metrics` que o SDK já serve.
Cada chave vira um histograma em segundos,
`<namespace>_<chave>_duration_seconds`, com o rótulo `outcome` mais os
`labels` da chamada.

```python
import asyncio

from fastapi import FastAPI
from prometheus_client import CollectorRegistry

from tempest_fastapi_sdk.api import make_prometheus_registry, make_prometheus_router
from tempest_fastapi_sdk.core import timed
from tempest_fastapi_sdk.metrics import PrometheusSink

registry: CollectorRegistry = make_prometheus_registry()
sink: PrometheusSink = PrometheusSink(
    registry,
    namespace="app",
    key_buckets={"llm.chat": (1.0, 5.0, 15.0, 30.0, 60.0, 120.0)},
)

app: FastAPI = FastAPI()
app.include_router(make_prometheus_router(registry=registry))


async def ask_llm(model: str) -> str:
    """Simula a chamada a um provedor externo de LLM."""
    async with timed("llm", op="chat", sink=sink, labels={"model": model}):
        await asyncio.sleep(0.05)
        return "ok"
```

Depois de uma chamada a `ask_llm("gpt-x")`, o `GET /metrics` traz:

```text
# TYPE app_llm_chat_duration_seconds histogram
app_llm_chat_duration_seconds_count{model="gpt-x",outcome="ok"} 1.0
```

Os detalhes:

* **`registry` é obrigatório.** Passe o mesmo que o `make_prometheus_router`
  lê; assim a série nunca cai num registry que ninguém raspa.
* **A chave vira nome.** Todo trecho fora de `[a-zA-Z0-9_]` vira um `_`
  (`metric_name_for`). Duas chaves que dão o mesmo nome (`llm.chat` e
  `llm-chat`) levantam `ValueError` na segunda.
* **Faixas por chave.** `buckets=` vale para toda chave e o padrão é o do
  `prometheus-client` (5 ms a 10 s). Chamada a LLM passa disso: use
  `key_buckets` para dar a ela faixas acima do timeout dela.
* **Rótulos fixos por chave.** O Prometheus exige o mesmo conjunto de
  rótulos em toda série de um histograma. Uma chamada com outros nomes de
  rótulo levanta `ValueError`; o `timed` e o `TaskMetrics` pegam esse erro,
  logam no logger `tempest.metrics` e seguem, e o seu código não vê nada.
* **`outcome` é reservado** como nome de rótulo.
* **Exemplar** entra como exemplar do Prometheus (valores via `str`),
  visível só no formato OpenMetrics. Nome de chave que não é rótulo válido
  fica de fora, e um exemplar acima de 128 caracteres é descartado inteiro.

`set_gauge("pool.in_use", 3.0)` define o gauge `app_pool_in_use`.

## Tasks no mesmo destino: `TaskMetrics(sink=)`

Use `sink=` no `TaskMetrics` para a duração de cada task chegar ao mesmo
destino dos trechos. A chave é `"<namespace>.<task>"` (`tasks.send_email`
por padrão), a duração vai em milissegundos e o `outcome` segue a tabela
acima.

```python
import asyncio

from prometheus_client import CollectorRegistry
from taskiq import InMemoryBroker

from tempest_fastapi_sdk.api import make_prometheus_registry
from tempest_fastapi_sdk.metrics import FanOutSink, PrometheusSink, RecordingSink
from tempest_fastapi_sdk.tasks import TaskMetrics, TaskQueue

registry: CollectorRegistry = make_prometheus_registry()
store: RecordingSink = RecordingSink()
sink: FanOutSink = FanOutSink(PrometheusSink(registry, namespace="app"), store)

tq: TaskQueue = TaskQueue(InMemoryBroker())
tq.enable_metrics(TaskMetrics(registry=registry, sink=sink))


@tq.task(name="send_email")
async def send_email(to: str) -> None:
    """Simula o envio de um e-mail."""
    await asyncio.sleep(0.01)


async def main() -> None:
    """Roda uma task e mostra o que cada destino recebeu."""
    await tq.connect()
    await (await send_email.enqueue("ana@example.com")).wait_result()
    await tq.disconnect()
    print([(record.key, record.outcome) for record in store.records])


asyncio.run(main())
```

A saída é `[('tasks.send_email', 'ok')]`, e o mesmo registry passa a ter as
duas formas: `tasks_runs_total{task="send_email",status="success"}` (as
séries de sempre do `TaskMetrics`) e
`app_tasks_send_email_duration_seconds{outcome="ok"}` (do `PrometheusSink`).

* **Além ou no lugar.** Com `sink=` o `TaskMetrics` continua registrando as
  séries Prometheus dele. `TaskMetrics(sink=store, prometheus=False)` grava
  só no sink e não exige o extra `[prometheus]`; `prometheus=False` sem
  `sink` levanta `ValueError`.
* `FanOutSink` repassa cada chamada para vários sinks em ordem. Um sink que
  levanta é logado, e os seguintes recebem a chamada mesmo assim.

!!! warning "Passe o `registry`"
    `TaskMetrics()` sem `registry` registra no registry **global** do
    `prometheus-client`, e o `make_prometheus_router(registry=...)` raspa só
    o registry que recebeu. Construído assim, o `tasks_runs_total` não
    aparece no `/metrics` montado com `make_prometheus_registry()`. Passe o
    mesmo registry nos dois. O default continua o global para não sumir a
    série de quem raspa esse registry hoje.

## Dependências externas: `DependencyMetrics`

Quando o gateway de pagamento degrada, a rota que o chama fica lenta, e o
painel só mostra a rota. Use o `DependencyMetrics` para ter latência,
status e timeouts **por dependência**, no mesmo sink das outras medições.

* `deps.transport("payments")` é um transport do `httpx`. Passe-o para o
  `httpx.AsyncClient` ou para o `HTTPClient` do SDK. Por ser transport, e não
  event hook, ele conta também o timeout e a conexão recusada, que não têm
  resposta.
* `deps.track("smtp", op="send")` mede um bloco (`with` ou `async with`)
  para o que não é `httpx`: um cliente síncrono rodado com
  `asyncio.to_thread`, `smtplib`, `boto3`.

```python
import asyncio
import time

import httpx

from tempest_fastapi_sdk.metrics import DependencyMetrics, RecordingSink

sink: RecordingSink = RecordingSink()
deps: DependencyMetrics = DependencyMetrics(sink)


def fake_gateway(request: httpx.Request) -> httpx.Response:
    """Simula o gateway: 200 para cobrança, timeout para estorno."""
    if request.url.path.startswith("/refunds"):
        raise httpx.ReadTimeout("sem resposta", request=request)
    return httpx.Response(200, json={"id": "ch_1"}, request=request)


def send_email_blocking(to: str) -> None:
    """Simula um cliente SMTP síncrono."""
    time.sleep(0.01)


async def main() -> None:
    """Chama o gateway duas vezes e envia um e-mail, tudo medido."""
    transport: httpx.AsyncBaseTransport = deps.transport(
        "payments",
        inner=httpx.MockTransport(fake_gateway),
    )
    async with httpx.AsyncClient(
        base_url="https://api.gateway.test",
        transport=transport,
    ) as client:
        await client.post("/charges/123?token=segredo")
        try:
            await client.post("/refunds/123")
        except httpx.ReadTimeout:
            pass
    async with deps.track("smtp", op="send"):
        await asyncio.to_thread(send_email_blocking, "ana@example.com")
    for record in sink.records:
        print(record.key, record.outcome, record.labels)


asyncio.run(main())
```

A saída:

```text
dep.payments ok {'host': 'api.gateway.test', 'method': 'POST', 'status_class': '2xx'}
dep.payments timeout {'host': 'api.gateway.test', 'method': 'POST', 'status_class': 'none'}
dep.smtp ok {'op': 'send'}
```

O que acontece aqui:

* **A chave é `"dep.<nome>"`**, com o nome lógico que você deu. Path e query
  (`/charges/123?token=segredo`) não entram em lugar nenhum: o host é só um
  rótulo. O nome aceita letras, dígitos, `_` e `-`; uma URL levanta
  `ValueError` na construção.
* **Os rótulos do transport** são `host`, `method` e `status_class` (`2xx`,
  `4xx`, `5xx`, ou `none` quando não houve resposta). Os do `track` são só
  `op`, então use valores de um conjunto fixo.
* **O `outcome`** é `timeout` para timeout (`httpx.TimeoutException`
  incluído), `error` para outra exceção (conexão recusada, por exemplo) e
  para resposta `5xx`, e `ok` para o resto. Um `4xx` é a dependência
  respondendo, então sai `ok` com `status_class="4xx"`.
* **Um nome, um tipo.** O mesmo nome em `transport` e em `track` levanta
  `ValueError`, porque os rótulos diferem e o Prometheus fixa os rótulos de
  uma chave na primeira chamada.
* **A duração vai até os headers da resposta** (ou até a exceção). Ler um
  corpo em streaming depois não entra.
* **O tempo entra no detalhamento por camada** do request atual, na camada
  `"dep"` de `layer_timings_ctx`, então a amostra de request lento mostra
  quanto foi gasto fora.
* `track` é o `timed` com `layer="dep"` e `op=<nome>`: ganha o mesmo span
  (com `[otel]`) e loga em `DEBUG` (em `WARNING` quando o bloco levanta).

Com o `HTTPClient` do SDK, o transport entra pelo `transport=` que ele já
tem. Cada tentativa do retry passa pelo transport, então cada uma é uma
medição. E com transport próprio o `httpx` não aplica `verify_tls` (nem
`limits`, nem `http2`): essas opções vão no `inner`
(`inner=httpx.AsyncHTTPTransport(verify=False)`).

```python
import asyncio

import httpx
from prometheus_client import CollectorRegistry, generate_latest

from tempest_fastapi_sdk.api import make_prometheus_registry
from tempest_fastapi_sdk.metrics import DependencyMetrics, PrometheusSink
from tempest_fastapi_sdk.utils import HTTPClient

registry: CollectorRegistry = make_prometheus_registry()
deps: DependencyMetrics = DependencyMetrics(PrometheusSink(registry, namespace="app"))


def fake_gateway(request: httpx.Request) -> httpx.Response:
    """Simula o gateway respondendo 200."""
    return httpx.Response(200, json={"id": "ch_1"}, request=request)


async def main() -> None:
    """Faz uma cobrança pelo HTTPClient do SDK e imprime a série."""
    payments: HTTPClient = HTTPClient(
        base_url="https://api.gateway.test",
        transport=deps.transport("payments", inner=httpx.MockTransport(fake_gateway)),
    )
    async with payments:
        await payments.post("/charges", json={"amount": 1000})
    for line in generate_latest(registry).decode().splitlines():
        if line.startswith("app_dep_payments_duration_seconds_count"):
            print(line)


asyncio.run(main())
```

Imprime:

```text
app_dep_payments_duration_seconds_count{host="api.gateway.test",method="POST",outcome="ok",status_class="2xx"} 1.0
```

Em produção, sem `inner`, o transport cria um `httpx.AsyncHTTPTransport()`.
Para `httpx.Client` síncrono, use `deps.sync_transport("geocoder")`, com a
mesma chave, rótulos e outcomes. Os testes estão em
`tests/metrics/test_dependency.py`.

### Qual dependência segurou o request: `per_name_layer`

Use `per_name_layer=True` quando a amostra lenta precisa dizer **qual**
dependência gastou o tempo, e não só a soma. Sem ele, toda dependência soma
numa camada só, e uma rota que chama gateway e LLM mostra um `dep_ms` que não
separa um do outro. Com ele, cada duração também entra em `dep.<nome>`.

```python
import asyncio

import httpx
from fastapi import FastAPI

from tempest_fastapi_sdk.api import SlowRequestMiddleware, SlowRequestSample
from tempest_fastapi_sdk.metrics import DependencyMetrics, RecordingSink

deps: DependencyMetrics = DependencyMetrics(RecordingSink(), per_name_layer=True)


def fake_gateway(request: httpx.Request) -> httpx.Response:
    """Simula o gateway respondendo 200."""
    return httpx.Response(200, json={"id": "ch_1"}, request=request)


app: FastAPI = FastAPI()


@app.post("/checkout")
async def checkout() -> dict[str, str]:
    """Chama o gateway e o LLM, os dois medidos."""
    transport: httpx.AsyncBaseTransport = deps.transport(
        "payments", inner=httpx.MockTransport(fake_gateway)
    )
    async with httpx.AsyncClient(transport=transport) as client:
        await client.post("https://api.gateway.test/charges")
    async with deps.track("llm", op="chat"):
        await asyncio.sleep(0.2)
    return {"status": "ok"}


def report(sample: SlowRequestSample) -> None:
    """Imprime as camadas da amostra lenta."""
    print(sorted(sample.layers))


app.add_middleware(SlowRequestMiddleware, threshold_ms=100, on_slow=report)


async def main() -> None:
    """Faz um checkout lento."""
    transport: httpx.ASGITransport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        await client.post("/checkout")


asyncio.run(main())
```

Imprime:

```text
['dep.llm_ms', 'dep.payments_ms', 'dep_ms']
```

`dep_ms` continua sendo o total, e cada `dep.<nome>_ms` é a parte daquela
dependência — no `layers` do `SlowRequestSample` e no do access log. As séries
no sink não mudam (`dep.payments`, `dep.llm`). O padrão é desligado porque
acrescenta uma chave por dependência a cada amostra e linha de log; a
cardinalidade fica limitada ao número de nomes, que já são identificadores
lógicos. Os testes estão em `tests/metrics/test_dependency_per_name_layer.py`.

## Escrever o seu sink

Use um sink próprio quando o destino não é o Prometheus: um agregador em
Redis, um banco de séries. O contrato é o `MetricSink`, um `Protocol` com
dois métodos **síncronos** que **não fazem I/O**: eles rodam dentro do
trecho que você está medindo, e uma ida à rede ali somaria a própria latência ao número.
Acumule em memória e descarregue num loop seu.

```python
import asyncio
from collections.abc import Mapping

from pydantic import JsonValue

from tempest_fastapi_sdk.core import timed
from tempest_fastapi_sdk.metrics import MetricSink


class BufferedSink:
    """Acumula em memória; um loop próprio descarrega o buffer."""

    def __init__(self) -> None:
        """Começa com o buffer vazio."""
        self.buffer: list[tuple[str, float, str]] = []

    def record(
        self,
        key: str,
        duration_ms: float,
        /,
        *,
        outcome: str = "ok",
        labels: Mapping[str, str] | None = None,
        exemplar: Mapping[str, JsonValue] | None = None,
    ) -> None:
        """Só guarda: nada de I/O no caminho medido."""
        self.buffer.append((key, duration_ms, outcome))

    def set_gauge(
        self,
        key: str,
        value: float,
        /,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        """Gauges não interessam a este sink."""

    async def flush(self) -> int:
        """Descarrega o buffer (aqui, só conta) e o esvazia."""
        drained: int = len(self.buffer)
        self.buffer.clear()
        return drained


async def main() -> None:
    """Mede dois trechos e descarrega o buffer uma vez."""
    sink: BufferedSink = BufferedSink()
    assert isinstance(sink, MetricSink)
    for _ in range(2):
        async with timed("llm", op="chat", sink=sink):
            await asyncio.sleep(0)
    print(await sink.flush())


asyncio.run(main())
```

Imprime `2`. Os parâmetros obrigatórios (`key`, `duration_ms`, `value`) são
posicionais (`/`), então você pode chamá-los como quiser; os opcionais são
keyword-only e fazem parte do contrato pelo nome.

## Recap

* `with timed(...)` e `async with timed(...)` medem um trecho; o decorator
  continua igual.
* `sink=` manda cada medição para um `MetricSink`, com chave
  `"<layer>.<op>"`, `labels`, `exemplar` e um `outcome` que separa `error`,
  `timeout` e `cancelled`.
* `PrometheusSink(registry)` escreve no mesmo `/metrics` do SDK;
  `FanOutSink` manda para vários destinos; `RecordingSink` serve a testes.
* `TaskMetrics(sink=...)` põe as tasks no mesmo destino, com ou sem as
  séries Prometheus dele.
* `DependencyMetrics(sink)` mede dependências externas: `transport(...)`
  para `httpx` (timeout incluído) e `track(...)` para o resto, com chave
  `"dep.<nome>"`.
* Os outros medidores do SDK falam o mesmo protocolo:
  [`PoolMetrics`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/database/pool-metrics.md),
  [`LoopLagMonitor`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/loop-lag.md),
  [`LatencyMiddleware` e `RedisLatencyStore`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-store.md) (com o
  [histórico no banco](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/latency-rollup.md)) e o `QueueMetrics(sink=...)`
  de [confiabilidade de eventos](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/queue-tasks/events-reliability.md).

Veja também: [Observabilidade por camada](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/layer-observability.md),
[Métricas](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metrics.md) e
[Confiabilidade de tasks](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/queue-tasks/tasks-reliability.md).

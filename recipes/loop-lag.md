# Atraso do event loop (`LoopLagMonitor`)

Uma chamada síncrona dentro de código `async` (como um parse pesado ou um
`bcrypt` sem `to_thread`) trava todas as corrotinas do processo ao mesmo
tempo. O histograma de latência por rota não aponta o culpado porque todas as
rotas atrasam juntas.

O `LoopLagMonitor` mede o atraso contínuo do event loop em cada processo e,
quando um bloqueio passa do limite configurado, registra no log o stack trace
da thread do loop capturado **enquanto** ela ainda está bloqueada.

!!! info "Instalação"
    `LoopLagMonitor` e `DEFAULT_LOOP_LAG_LOGGER` fazem parte do pacote base,
    sem extra opcional. Para enviar as medições ao `/metrics`, instale o extra
    `[prometheus]` e passe um `PrometheusSink`.

## Como funciona

O monitor combina duas peças leves:

* Uma task periódica única que faz `await asyncio.sleep(interval_s)` (sem
  busy-wait) e envia `max(0.0, loop.time() - expected) * 1000` para
  `sink.record(key, lag_ms, ...)` na própria thread do event loop.
* Uma thread watchdog daemon (criada quando `block_threshold_ms` não é `None`)
  que dorme num `threading.Event` até o prazo da sonda mais
  `block_threshold_ms`. Se a sonda não avançar a tempo, o watchdog captura
  `sys._current_frames()[loop_thread_id]`, formata e trunca o stack, emite um
  único aviso `WARNING` por ciclo bloqueado e guarda o topo do frame para o
  `exemplar` da medição seguinte.

Essa abordagem evita `loop.set_debug(True)` e `slow_callback_duration`, que
instrumentam todo handle do event loop de forma contínua mesmo quando o loop
está saudável.

## Uso no lifespan do FastAPI

Use `async with` no `lifespan` da aplicação para ligar a sonda na subida e
encerrar a task e a thread watchdog com segurança no desligamento. Passe
`labels` de baixa cardinalidade como `component` e `pid` quando quiser
separar processos no mesmo destino.

```python
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.core import LoopLagMonitor
from tempest_fastapi_sdk.metrics import RecordingSink

sink: RecordingSink = RecordingSink()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Inicia e encerra o monitor de atraso do event loop junto com a API."""
    monitor: LoopLagMonitor = LoopLagMonitor(
        interval_s=0.5,
        sink=sink,
        block_threshold_ms=100,
        labels={"component": "api", "pid": str(os.getpid())},
    )
    async with monitor:
        yield


app: FastAPI = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, str]:
    """Endpoint simples de verificação."""
    return {"status": "ok"}
```

## Uso no startup de um worker

Quando o ciclo de vida do processo usa hooks separados de inicialização e
encerramento, chame `start()` e `await stop()`. Ambos são idempotentes: chamar
`start()` com o monitor já ativo não cria outra task ou thread, e chamar
`stop()` mais de uma vez (ou antes de `start()`) é seguro.

```python
import asyncio
import logging
import os

from tempest_fastapi_sdk.core import LoopLagMonitor
from tempest_fastapi_sdk.metrics import RecordingSink


async def run_worker() -> None:
    """Executa um worker com monitoramento de event loop."""
    sink: RecordingSink = RecordingSink()
    logger: logging.Logger = logging.getLogger("app.worker.loop_lag")
    monitor: LoopLagMonitor = LoopLagMonitor(
        interval_s=0.5,
        sink=sink,
        block_threshold_ms=150,
        key="worker.loop_lag",
        labels={"component": "worker", "pid": str(os.getpid())},
        logger=logger,
    )
    monitor.start()
    try:
        await asyncio.sleep(1.2)
    finally:
        await monitor.stop()
    print(len(sink.records))


asyncio.run(run_worker())
```

## Só medir, sem thread watchdog

Passe `block_threshold_ms=None` quando você quiser apenas registrar a série de
lag no `sink`, sem subir a thread watchdog nem capturar stack traces.

```python
import asyncio

from tempest_fastapi_sdk.core import LoopLagMonitor
from tempest_fastapi_sdk.metrics import RecordingSink


async def main() -> None:
    """Registra o lag do event loop sem iniciar o watchdog."""
    sink: RecordingSink = RecordingSink()
    async with LoopLagMonitor(
        interval_s=0.1,
        sink=sink,
        block_threshold_ms=None,
    ):
        await asyncio.sleep(0.35)
    print([(item.key, item.outcome) for item in sink.records])


asyncio.run(main())
```

## Parâmetros e defaults

| Parâmetro | Default | O que faz |
| --- | --- | --- |
| `interval_s` | `0.5` | Intervalo de `asyncio.sleep` entre medições, em segundos (`> 0`). |
| `sink` | `None` | Destino compatível com `MetricSink`; recebe `lag_ms` em milissegundos na thread do loop. |
| `block_threshold_ms` | `100` | Limite em ms além do prazo da sonda para disparar a captura de stack. `None` desativa o watchdog. |
| `key` | `"loop.lag"` | Chave enviada a `sink.record(...)`. |
| `labels` | `None` | Rótulos extras de baixa cardinalidade (por exemplo, `component` e `pid`). |
| `logger` | `logging.getLogger("tempest.loop_lag")` | Logger que recebe o aviso `WARNING` com o stack formatado e truncado. |

!!! warning "Falha no sink não derruba a sonda"
    Se `sink.record(...)` levantar exceção, o monitor registra a falha via
    `report_sink_failure` no logger `tempest.metrics` e segue medindo.

## Recap

* `LoopLagMonitor` mede o atraso do event loop com uma única task de
  `asyncio.sleep` e envia os valores em milissegundos para um `MetricSink`.
* Quando `block_threshold_ms` está definido, uma thread watchdog daemon
  captura o stack da thread do loop enquanto ela está bloqueada e registra um
  único aviso `WARNING` por ciclo afetado, além de anexar o topo do frame em
  `exemplar={"frame": ...}`.
* `start()` e `await stop()` são idempotentes, e `async with` cobre o
  `lifespan` do FastAPI e o ciclo de vida de workers.

Veja também: [Métricas: destinos plugáveis (sinks)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metric-sinks.md),
[Observabilidade por camada](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/layer-observability.md) e
[Vigia de dependências](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/dependency-monitor.md).

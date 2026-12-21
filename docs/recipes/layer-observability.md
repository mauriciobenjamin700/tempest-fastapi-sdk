---
description: "Use para medir tempo por camada (controller, service, repository); contém @timed, @instrument_layer, trace_id/span_id no JSONFormatter e resumo layers opt-in no AccessLogMiddleware."
---

# Observabilidade por camada

Uma requisição lenta responde `200` em `480ms`, e o access log só mostra o tempo
total. Você ainda não sabe se o tempo ficou no controller, na regra de negócio
do service ou nas queries do repository. Esta receita mostra como medir cada
camada com `@timed` e `@instrument_layer`, correlacionar cada linha JSON com
`trace_id` e `span_id`, e receber o resumo `layers` direto na linha do
`AccessLogMiddleware` — opt-in, com `include_layer_timings=True` (o padrão é
`False`).

!!! info "Instalação"
    Nenhum extra obrigatório. `@timed`, `@instrument_layer`, o resumo `layers`
    no `AccessLogMiddleware` (com `include_layer_timings=True`) e o
    `JSONFormatter` funcionam só com o pacote base.
    Se o extra `[otel]` estiver instalado (`uv add "tempest-fastapi-sdk[otel]"`),
    cada chamada cronometrada abre automaticamente um span filho no OpenTelemetry
    e o `JSONFormatter` anexa `trace_id` e `span_id` em hex minúsculo.

## Medir uma função ou método com `@timed`

Use `@timed` quando quiser medir uma operação pontual — síncrona ou
assíncrona — e emitir um log estruturado com `layer`, `op`, `duration_ms` e
`outcome` (`"ok"` ou `"error"`).

```python
import asyncio
import logging

from tempest_fastapi_sdk.core import configure_logging, timed

configure_logging(level="INFO", file_output=False)


@timed("service", op="calculate_discount")
def calculate_discount(subtotal_cents: int, pct: float) -> int:
    """Calcula o desconto em centavos."""
    return int(subtotal_cents * pct)


@timed("repository", op="fetch_order_items", threshold_ms=0.0)
async def fetch_order_items(order_id: str) -> list[str]:
    """Busca os itens de um pedido."""
    await asyncio.sleep(0.01)
    return [f"{order_id}-item-1"]


async def main() -> None:
    """Executa funções sync e async decoradas com @timed."""
    discount: int = calculate_discount(10_000, 0.1)
    items: list[str] = await fetch_order_items("ord-42")
    logging.getLogger("demo").info(
        "order ready",
        extra={"discount": discount, "count": len(items)},
    )


asyncio.run(main())
```

O decorator preserva o tipo estático exato da função decorada (`mypy` continua
vendo `int` em `calculate_discount` e `list[str]` em `fetch_order_items`). Por
padrão, os registros vão para o logger `tempest.timing`
(`DEFAULT_TIMING_LOGGER`), que propaga para o root logger configurado por
`configure_logging`.

### Filtrar chamadas rápidas com `threshold_ms`

Use `threshold_ms` quando quiser registrar apenas operações lentas sem poluir
os logs em produção. Chamadas que levantam exceção **sempre** são registradas
no nível `error_level` (padrão `logging.ERROR`), mesmo que tenham falhado abaixo
do limite — uma falha nunca desaparece silenciosamente.

```python
import logging

from tempest_fastapi_sdk.core import timed


@timed(
    "external",
    op="charge_gateway",
    threshold_ms=100.0,
    level=logging.WARNING,
    error_level=logging.ERROR,
)
async def charge_gateway(order_id: str) -> str:
    """Cobra um pedido no gateway externo."""
    return f"tx-{order_id}"
```

!!! tip "O acumulador por requisição continua preciso com `threshold_ms`"
    Mesmo quando uma chamada individual fica abaixo de `threshold_ms` e não
    emite linha própria em `tempest.timing`, a duração dela ainda entra no
    acumulador da requisição. O campo `layers` do `AccessLogMiddleware` (com
    `include_layer_timings=True`) continua
    refletindo o tempo total real gasto em cada camada.

### Medir um trecho com `with timed(...)`

Use a forma de bloco quando o que você quer medir é um trecho no meio de uma
função, não a função inteira. `timed` também é context manager, síncrono e
assíncrono; nessa forma `op` é obrigatório.

```python
import asyncio

from tempest_fastapi_sdk.core import timed


async def checkout(order_id: str) -> str:
    """Mede só a chamada ao gateway, não o checkout inteiro."""
    async with timed("external", op="payment_gateway"):
        await asyncio.sleep(0.01)
    return order_id


asyncio.run(checkout("ord-42"))
```

O bloco abre o mesmo span, soma no mesmo acumulador `layers` e emite a mesma
linha de log do decorator. Para mandar a medição também para um destino de
métrica (Prometheus, um store próprio), passe `sink=`: veja
[Métricas: destinos plugáveis](metric-sinks.md).

## Instrumentar classes inteiras com `@instrument_layer`

Use `@instrument_layer` em subclasses de `BaseController`, `BaseService`,
`BaseRepository` ou classes comuns quando quiser cronometrar todos os métodos
públicos sem repetir `@timed` método por método.

```python
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.api import AccessLogMiddleware, RequestIDMiddleware
from tempest_fastapi_sdk.core import configure_logging, instrument_layer, timed

configure_logging(level="INFO", file_output=False)


@instrument_layer("repository")
class OrderRepository:
    """Acesso a dados de pedidos."""

    async def fetch_items(self, order_id: str) -> list[str]:
        """Retorna os itens do pedido."""
        return [f"{order_id}-item-1"]


@instrument_layer("service")
class OrderService:
    """Regras de negócio de pedidos."""

    def __init__(self, repo: OrderRepository) -> None:
        """Inicializa o serviço com o repository injetado."""
        self.repo: OrderRepository = repo

    async def get_summary(self, order_id: str) -> dict[str, object]:
        """Monta o resumo de um pedido."""
        items: list[str] = await self.repo.fetch_items(order_id)
        return {"order_id": order_id, "items": items}

    @timed("service", op="recalculate_tax", threshold_ms=50.0)
    async def recalculate_tax(self, order_id: str) -> float:
        """Override pontual de @timed dentro de uma classe instrumentada."""
        return 0.15


@instrument_layer("controller")
class OrderController:
    """Orquestração entre router e service."""

    def __init__(self, service: OrderService) -> None:
        """Inicializa o controller com o service injetado."""
        self.service: OrderService = service

    async def show(self, order_id: str) -> dict[str, object]:
        """Delega a consulta ao service."""
        return await self.service.get_summary(order_id)


app: FastAPI = FastAPI()
controller: OrderController = OrderController(OrderService(OrderRepository()))


@app.get("/orders/{order_id}")
async def get_order(order_id: str) -> dict[str, object]:
    """Endpoint de consulta de pedido."""
    return await controller.show(order_id)


app.add_middleware(AccessLogMiddleware, include_layer_timings=True)
app.add_middleware(RequestIDMiddleware)

with TestClient(app) as client:
    response = client.get("/orders/ord-42", headers={"X-Request-ID": "req-demo-1"})
    print(response.status_code, response.json())
```

O que `@instrument_layer` garante em runtime e em checagem estática:

- **Métodos herdados entram com o nome da subclasse.** Em
  `class UserService(BaseService[UserRepository, UserResponseSchema])`, os CRUDs
  herdados (`get_by_id`, `list`, `paginate`, `update`, `delete`) saem como
  `UserService.get_by_id` sem mutar `BaseService`.
- **Somente `async def` por padrão.** Helpers síncronos leves como
  `BaseRepository.map_to_response` e context managers como `transaction()` ficam
  de fora; passe `include_sync=True` para incluir métodos síncronos e `exclude=`
  para pular nomes específicos.
- **Sem envolvimento duplo.** Métodos já decorados com `@timed` (como
  `recalculate_tax` acima) mantêm a própria configuração.
- **Descritores e privados preservados.** Métodos `_privados`, dunders,
  `@property` e geradores ficam intactos; `@classmethod` e `@staticmethod`
  continuam funcionando como descritores.

## Resumo `layers` no `AccessLogMiddleware`

Com `include_layer_timings=True`, o `AccessLogMiddleware` liga um acumulador
por requisição via `ContextVar` e garante o reset no `finally`, mesmo
em exceções não tratadas (500). Quando pelo menos uma camada foi medida na
requisição, a linha do access log ganha a chave `layers`:

```json
{"timestamp": "2026-12-02T21:30:03.188399Z", "level": "INFO", "logger": "tempest.access", "message": "GET /orders/ord-42 200 1.4ms", "request_id": "req-demo-1", "http_method": "GET", "http_path": "/orders/ord-42", "http_query": "", "http_status": 200, "duration_ms": 1.399, "client_ip": "testclient", "layers": {"repository_ms": 0.02, "service_ms": 0.146, "controller_ms": 0.23}}
```

Rotas sem nenhum `@timed` ou `@instrument_layer` **omitem** a chave `layers`,
mantendo compatibilidade total com consumidores e testes existentes. O padrão é
`include_layer_timings=False`: sem o opt-in, `@timed` e `@instrument_layer`
continuam emitindo as próprias linhas em `tempest.timing`, mas a linha do access
log não ganha `layers`.

## Correlação com OpenTelemetry (`trace_id` e `span_id`)

Quando o extra `[otel]` está instalado e há um span ativo gravando (por exemplo,
via [`setup_tracing`](observability.md)), duas coisas acontecem sem código
extra:

1. Cada chamada `@timed` / `@instrument_layer` abre um span filho chamado
   `"<layer>.<op>"` com os atributos `tempest.layer` e `tempest.op`, marcando o
   span como `ERROR` e registrando a exceção quando a função falha.
2. O `JSONFormatter` lê o span atual em `sys.modules["opentelemetry.trace"]` e
   emite `trace_id` (32 dígitos hexadecimais) e `span_id` (16 dígitos
   hexadecimais) em toda linha JSON — incluindo as linhas de `tempest.timing`,
   emitidas antes do fechamento do span.

Saída medida com um `TracerProvider` ativo rodando o exemplo acima:

```json
{"timestamp": "2026-12-02T21:30:03.187582Z", "level": "INFO", "logger": "tempest.timing", "message": "repository.OrderRepository.fetch_items ok 0.0ms", "request_id": "req-demo-1", "trace_id": "331c3256259206875241ee7ff44e1005", "span_id": "7091f43524868070", "layer": "repository", "op": "OrderRepository.fetch_items", "duration_ms": 0.02, "outcome": "ok"}
{"timestamp": "2026-12-02T21:30:03.187661Z", "level": "INFO", "logger": "tempest.timing", "message": "service.OrderService.get_summary ok 0.1ms", "request_id": "req-demo-1", "trace_id": "331c3256259206875241ee7ff44e1005", "span_id": "a8af6a7adc733bd2", "layer": "service", "op": "OrderService.get_summary", "duration_ms": 0.146, "outcome": "ok"}
{"timestamp": "2026-12-02T21:30:03.187696Z", "level": "INFO", "logger": "tempest.timing", "message": "controller.OrderController.show ok 0.2ms", "request_id": "req-demo-1", "trace_id": "331c3256259206875241ee7ff44e1005", "span_id": "e5c8e774f1f9be29", "layer": "controller", "op": "OrderController.show", "duration_ms": 0.23, "outcome": "ok"}
```

Sem `[otel]` ou sem span gravando, o `JSONFormatter` omite `trace_id` e
`span_id` e não importa OpenTelemetry.

## Acumulador fora de HTTP (workers e tarefas)

Use `start_layer_timings`, `get_layer_timings` e `clear_layer_timings` em
consumers de fila ou tasks em background quando quiser o mesmo resumo por camada
fora do `AccessLogMiddleware`:

```python
import asyncio

from tempest_fastapi_sdk.core import (
    clear_layer_timings,
    get_layer_timings,
    start_layer_timings,
    timed,
)


@timed("worker", op="sync_catalog")
async def sync_catalog() -> None:
    """Simula trabalho em background."""
    await asyncio.sleep(0.01)


async def run_job() -> dict[str, float] | None:
    """Executa o trabalho dentro de um escopo de timing."""
    token = start_layer_timings()
    try:
        await sync_catalog()
        return get_layer_timings()
    finally:
        clear_layer_timings(token)


print(asyncio.run(run_job()))
```

Veja todas as assinaturas na referência de
[`tempest_fastapi_sdk.core`](../reference/admin-data-api/core.md#tempest_fastapi_sdk.core.timing.timed).

## Recap

- `@timed("service", op=..., threshold_ms=...)` cronometra funções sync e async,
  loga campos estruturados (`layer`, `op`, `duration_ms`, `outcome`), sempre
  registra erros mesmo abaixo de `threshold_ms`, e abre spans OpenTelemetry
  quando `[otel]` está instalado.
- `@instrument_layer("controller" | "service" | "repository")` envolve métodos
  públicos (async por padrão, incluindo herdados de `BaseController`,
  `BaseService` e `BaseRepository`) preservando descritores, tipos estáticos e
  evitando envolvimento duplo.
- `JSONFormatter` injeta `trace_id` (32 hex) e `span_id` (16 hex) quando há um
  span OpenTelemetry ativo gravando e omite ambos sem custo quando não há.
- `AccessLogMiddleware(include_layer_timings=True)` — opt-in, o padrão é
  `False` — inclui `layers: {"<layer>_ms": ...}` quando alguma
  camada foi medida na requisição (em respostas 200 e em exceções 500), e omite
  a chave quando nenhuma rodou.

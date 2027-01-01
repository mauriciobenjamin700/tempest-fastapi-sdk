# Requests lentos (callback por request)

Use para guardar cada request que passou de um limite de duração, com rota, status, tempo por camada, queries e atributos da aplicação, via `SlowRequestMiddleware`.

Parte da receita [Camada HTTP](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/http.md).

## O problema

O `PrometheusMiddleware` agrega a latência em histogramas e o `AccessLogMiddleware` escreve uma linha por request. Nenhum dos dois guarda **o request individual** que estourou um limite, num formato que você grava e investiga depois. E o `@timed(threshold_ms=...)` só loga, e por função.

O jeito de sempre é um `@app.middleware("http")` em volta do `call_next`, cronometrado à mão, que esquece metade dos campos e soma o tempo do `enqueue` à resposta do próprio request lento.

O `SlowRequestMiddleware` faz isso uma vez: para todo request com duração **maior ou igual** a `threshold_ms`, ele monta um `SlowRequestSample` e chama o seu `on_slow`.

## Exemplo completo

```python
import asyncio

import httpx
from fastapi import Depends, FastAPI, Request
from pydantic import JsonValue

from tempest_fastapi_sdk.api import SlowRequestMiddleware, SlowRequestSample
from tempest_fastapi_sdk.core.timing import timed


async def on_slow(sample: SlowRequestSample) -> None:
    print(sample.model_dump_json(indent=2))


def slow_attributes(request: Request) -> dict[str, JsonValue]:
    return {"principal_id": getattr(request.state, "user_id", None)}


def current_user(request: Request) -> str:
    request.state.user_id = "user-42"
    return "user-42"


@timed("service")
async def load_order(order_id: int) -> dict[str, int]:
    await asyncio.sleep(0.3)
    return {"id": order_id}


app: FastAPI = FastAPI()
app.add_middleware(
    SlowRequestMiddleware,
    threshold_ms=200,
    on_slow=on_slow,
    attributes=slow_attributes,
    exempt_paths=("/health",),
)


@app.get("/orders/{order_id}")
async def get_order(order_id: int, user: str = Depends(current_user)) -> dict[str, int]:
    return await load_order(order_id)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


async def main() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await client.get("/health")
        await client.get("/orders/7")


if __name__ == "__main__":
    asyncio.run(main())
```

Rodando o arquivo, o `/health` (isento) não aparece e o `/orders/7` imprime (o `duration_ms` e o `started_at` variam a cada execução):

```json
{
  "method": "GET",
  "route": "/orders/{order_id}",
  "path": "/orders/7",
  "status": 200,
  "duration_ms": 326.292,
  "threshold_ms": 200.0,
  "started_at": "2026-12-21T18:07:10.037021Z",
  "layers": {
    "service_ms": 300.406
  },
  "query_count": null,
  "query_ms": null,
  "pool_wait_ms": null,
  "request_id": null,
  "error": null,
  "attributes": {
    "principal_id": "user-42"
  }
}
```

Em produção, o `on_slow` enfileira em vez de imprimir — `await queue.enqueue("persist_slow_request", sample.model_dump(mode="json"))`.

## Pedaço por pedaço

### O que vem na amostra

| Campo | O que é |
| --- | --- |
| `method`, `path` | O método e o path do request. *(v1.7.0+)* O token de `/auth/password-reset/{token}` e irmãos sai `[REDACTED]`; `redact_capability_urls=False` no middleware devolve o path cru. |
| `route` | O **template** da rota (`/orders/{order_id}`). Request que não casou rota nenhuma (todo 404 de scanner) vem como `"<unmatched>"` (`UNMATCHED_ROUTE_LABEL`), o mesmo valor do label do `PrometheusMiddleware` — agrupe por `route`, não por `path`. |
| `status` | O status enviado, ou `500` quando uma exceção escapou antes de qualquer resposta. |
| `duration_ms`, `threshold_ms`, `started_at` | A duração do request, o limite configurado e o início do request em UTC. |
| `layers` | Milissegundos acumulados por camada pelo `@timed` / `instrument_layer`, com a chave `"<camada>_ms"` como no campo `layers` do access log. Vazio quando nada instrumentado rodou. Com `DependencyMetrics(per_name_layer=True)`, além de `dep_ms` vem um `dep.<nome>_ms` por dependência chamada ([Métricas: destinos plugáveis](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/metric-sinks.md)). |
| `query_count`, `query_ms` | As instruções SQL do request e o tempo delas no driver — `null` quando nenhum `QueryCounter` está anexado a engine nenhuma. |
| `repeated_queries` | *(v1.20.0+)* Até 10 queries que se repetiram, com `statement`, `count`, `total_ms` e `origin` (as linhas do projeto). Precisa de um `QueryCounter` com [`warn_repeated`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/database/slow-queries.md#qual-query-se-repete-warn_repeated); senão, vazio. |
| `pool_wait_ms` | Quanto o request esperou por uma conexão livre do pool do SQLAlchemy — `null` quando nenhum `PoolMetrics` está anexado (veja [Métricas do pool](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/database/pool-metrics.md)). |
| `request_id` | O id de correlação do `RequestIDMiddleware`, em qualquer ordem de registro. |
| `error` | O nome da classe da exceção que escapou do app, ou `null`. |
| `attributes` | O que o seu extrator `attributes` devolveu. |

Corpo de request e de resposta nunca entram na amostra.

### `on_slow` não soma latência ao request

- Num request que terminou, o callback roda **depois** que a última mensagem de corpo foi entregue ao servidor — o mesmo ponto em que rodam as `BackgroundTasks` do Starlette.
- Quando uma exceção escapa do app, nenhuma resposta saiu ainda (o servidor responde o `500` mais para fora). Aí o callback vai para uma task em background, para não atrasar esse `500`; a exceção continua propagando igual.
- `async def` é aguardado; função comum roda no thread pool, então uma escrita bloqueante não trava o event loop.

!!! note "Exceção no callback nunca vira 500"
    Se o `on_slow` levanta, a exceção é logada no logger `tempest.slow_request` (com traceback) e descartada: o cliente recebe a resposta que o handler deu. O mesmo vale para o extrator `attributes` — se ele levanta, ou devolve algo que não é JSON, a amostra sai com `attributes` vazio e uma linha de erro no mesmo logger.

### `attributes` lê o request terminado

O extrator recebe o `Request` **depois** que o app respondeu, então enxerga o que a dependência de auth guardou em `request.state`. Ele só é chamado para request lento, deve ser síncrono e barato, e devolve valores JSON (`dict[str, JsonValue]`).

O extrator que quase todo serviço escreve — o id do principal autenticado — já vem pronto: `attributes=principal_attributes("auth_user")` lê `request.state.auth_user.id` (ou `["id"]`, se for um dict) e devolve `{"user_id": <id ou None>}`, com `None` em rota pública. `id_field=` e `key=` trocam os nomes; serve também no `LatencyMiddleware`.

### Resposta em streaming

A duração vai até o **último chunk** entregue ao servidor, não até os headers. Um `StreamingResponse` de três chunks com 50 ms entre eles mede pelo menos 150 ms (`tests/api/test_slow_request.py::TestStreaming`). Por isso um stream que fica aberto de propósito (SSE) é sempre "lento": isente o prefixo dele com `exempt_prefixes=("/api/sse",)`.

### Queries e camadas, junto com o access log

- Com um `QueryCounter` anexado (veja [Detectar queries lentas](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/database/slow-queries.md)), o middleware abre um escopo `track_queries()` por request. Escopos aninhados somam para cima, então um `AccessLogMiddleware(include_query_count=True)` por fora vê a mesma contagem.
- Para as camadas, ele reaproveita o acumulador que um `AccessLogMiddleware(include_layer_timings=True)` por fora já abriu, e abre o próprio quando não há nenhum — o `layers` da amostra e o da linha de log batem.

### Isenções

`exempt_paths` compara por igualdade e `exempt_prefixes` por prefixo, como em todo middleware do SDK.

## Recap

- `app.add_middleware(SlowRequestMiddleware, threshold_ms=..., on_slow=...)` chama o callback com um `SlowRequestSample` para todo request com duração `>= threshold_ms`.
- A rota é o template; todo 404 vira `"<unmatched>"`.
- O callback roda depois da resposta, e exceção nele (ou no `attributes`) é logada, nunca vira 500.
- `layers` vem do `@timed`, `query_count` do `QueryCounter`, `attributes` do seu extrator lendo `request.state`.
- Em streaming, a duração vai até o último chunk — isente SSE.

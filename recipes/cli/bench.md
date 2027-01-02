# Medir uma rota: `tempest bench`

Use para saber se uma mudança deixou a rota mais lenta ou a fez rodar mais queries.

Parte da receita [CLI](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/cli.md).

## Meça antes de mudar

```bash
tempest bench "GET /api/orders" --save base.json
```

```text
GET /api/orders: 200 requests
  median 1.443 ms, IQR 0.282 ms, p95 2.166 ms
  2 queries per request, 0.289 ms
In process, one request at a time: no network, no server, no concurrency.
wrote base.json
```

O app sobe dentro do comando, com o `lifespan`, e recebe 20 requests descartados e 200
cronometrados, um por vez.

| Número | O que diz |
| --- | --- |
| `median` | O tempo de um request típico. |
| `IQR` | Quanto o tempo varia. Diferença menor que ele não prova nada. |
| `p95` | 95% dos requests ficaram abaixo disso. |
| `queries` | Instruções SQL de um request, em todas as engines, sem contar `BEGIN` e `SAVEPOINT`. |

As queries são contadas num request a mais, depois dos cronometrados, e só as do próprio
request: laço de fundo do serviço não entra.

!!! warning "É o banco do seu `.env`"
    O comando usa a configuração do ambiente. Rode com um banco de desenvolvimento que
    tenha várias linhas: com um pedido só, o N+1 não aparece.

## Meça depois e compare

```bash
tempest bench "GET /api/orders" --compare base.json
```

```text
GET /api/orders: 200 requests
  median 7.964 ms, IQR 4.902 ms, p95 17.456 ms
  21 queries per request, 13.917 ms
  repeated 20x in 13.5 ms: SELECT ? AS customer
    at src/services/__init__.py:11 in list_orders
    at src/server.py:24 in orders
In process, one request at a time: no network, no server, no concurrency.
compared with base.json: queries 2 -> 21, median 1.443 -> 7.964 ms (+451.9%)
error: the route runs more queries
```

O comando sai com código 1, porque a rota passou de 2 para 21 queries, e mostra a query que
se repete e a linha que a dispara.

**O tempo sozinho não reprova.** Ele muda entre máquinas, e até entre duas execuções. Para
cobrar também o tempo, na mesma máquina que gravou a base, diga quanto a mediana pode subir:

```bash
tempest bench "GET /api/orders" --compare base.json --max-regression 20%
```

### A base vale para outro id e outra máquina

A comparação é pela rota, `GET /api/orders/{order_id}`, e não pela URL. A base gravada com
um id serve para outro, então dá para recriar o seed ou comparar na máquina de um colega:

```bash
tempest bench "GET /api/orders/42" --save base.json
tempest bench "GET /api/orders/97" --compare base.json
```

Quando os valores mudam, o comando avisa no stderr de qual URL a base veio: um pedido com mais
itens pode rodar mais queries sem que o código tenha mudado.

- Outra rota é recusada, com código 2.
- Nomes diferentes na query string (`?expand=items` só de um lado) também, porque é outro
  request. Valores diferentes comparam.
- Base gravada antes da 1.23.0 não tem a rota e continua comparando só com a mesma URL.
  Grave de novo.
- Quando um middleware responde no lugar da rota, a rota não é conhecida, e a base também só
  compara com a mesma URL.

## App com rate limit

O `bench` manda todos os requests em sequência, do mesmo cliente. Por isso eles pulam o rate
limit do SDK (`RateLimitMiddleware` e `make_rate_limit_dependency`), e o store, que pode
estar fora do ar na sua máquina, não é consultado.

Nenhum cliente consegue pedir isso pela rede: a marca fica no escopo ASGI, que só código
dentro do processo escreve.

- Para medir o limite junto com a rota, use `--with-rate-limit`.
- Os outros limites continuam valendo: os do `make_auth_router` (login, cadastro) e os que
  não são do SDK. Nesse caso, monte um app sem ele e passe
  `--app src.bench:app`.

## Rotas com parâmetro, login e corpo

```bash
tempest bench "GET /api/orders/42?expand=items"
tempest bench "GET /api/me" -H "Authorization: Bearer $TOKEN"
tempest bench "POST /api/orders" --body order.json --allow-writes
```

- No lugar de `{order_id}` vai um valor de verdade.
- Resposta fora de 2xx interrompe a medição, com o status e o começo do corpo.
- Método que escreve só roda com `--allow-writes`, e **grava de verdade em cada request**:
  221, no padrão.
- O arquivo do `--save` guarda método, path (com a query string), a rota, números e, de cada query
  repetida, o SQL sem valores e as linhas do projeto. Header e corpo não entram.

## Opções

| Opção | Padrão | O que faz |
| --- | --- | --- |
| `-n`, `--repetitions` | `200` | Requests cronometrados. |
| `--warmup` | `20` | Requests descartados antes. |
| `-H`, `--header` | — | `"Nome: valor"`, repetível. |
| `--body` | — | Arquivo enviado como corpo, `application/json` se nenhum header disser outro. |
| `--save` | — | Grava o resultado em JSON. |
| `--compare` | — | Compara com um resultado gravado da mesma rota. |
| `--max-regression` | — | Com `--compare`, reprova também quando a mediana sobe mais que isso. |
| `--allow-writes` | desligado | Aceita `POST`, `PUT`, `PATCH` e `DELETE`. |
| `--with-rate-limit` | desligado | Mantém o rate limit do SDK, que os requests pulam por padrão. |
| `--json` | desligado | Só o JSON no stdout. |
| `-a`, `--app` | — | O app, como `modulo:atributo`. |

Código de saída: `0` passou; `1` a rota piorou, respondeu com erro, levantou uma
exceção ou escreve sem `--allow-writes`; `2` opção inválida ou app que não importa.

O que o serviço imprime vai para o stderr, e o log abaixo de `WARNING` fica calado durante
a medição.

## Em Python

`benchmark_async` mede qualquer função async, e `benchmark_route`, uma rota:

```python
import asyncio

from fastapi import FastAPI

from tempest_fastapi_sdk.testing import (
    BenchmarkResult,
    benchmark_async,
    benchmark_route,
)

app = FastAPI()


@app.get("/ping")
async def ping() -> str:
    """Responde."""
    return "pong"


async def main() -> None:
    """Mede a rota e a função por trás dela."""
    route: BenchmarkResult = await benchmark_route(app, "GET /ping", repetitions=50)
    function: BenchmarkResult = await benchmark_async(ping, repetitions=50)
    print(route.median_ms, function.median_ms, route.queries)


asyncio.run(main())
```

Para função síncrona ou modelo, use o
[`benchmark()` do `modelops`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/modelops/measure.md).

!!! note "Não é teste de carga"
    Rede, servidor e concorrência ficam de fora. Para saber quantos usuários o serviço
    aguenta, use uma ferramenta como o Locust ou o k6 contra um ambiente de homologação.

## Recap

- `--save` antes da mudança, `--compare` depois, com qualquer id da mesma rota.
- O rate limit do SDK não entra na medição, a não ser com `--with-rate-limit`.
- Mais queries reprova sempre; tempo, só com `--max-regression`.
- No teste, [`assert_no_repeated_queries`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/testing/database.md#n1-no-teste-assert_no_repeated_queries)
  impede que o N+1 volte.

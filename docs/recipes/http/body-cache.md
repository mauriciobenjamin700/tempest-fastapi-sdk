---
description: "Use para recusar corpo grande com 413 antes do parse, responder 304 com ETag sem misturar requisições autenticadas e pôr private/Vary na resposta que depende de quem lê."
---

# Limite de body e cache HTTP (ETag / 304)

Use para recusar corpo grande com 413 antes do parse, responder 304 com ETag sem misturar requisições autenticadas e pôr `private`/`Vary` na resposta que depende de quem lê.

Parte da receita [Camada HTTP](../http.md).

## Limite de tamanho do body (`BodySizeLimitMiddleware`)

Um upload de 2 GB num endpoint que espera JSON derruba o worker antes de
qualquer validação do Pydantic. `BodySizeLimitMiddleware` é ASGI puro e corta
isso na porta:

```python
# src/api/app.py
from fastapi import FastAPI
from tempest_fastapi_sdk.api import BodySizeLimitMiddleware

app: FastAPI = FastAPI()

app.add_middleware(
    BodySizeLimitMiddleware,
    max_bytes=2 * 1024 * 1024,                           # 2 MiB pra qualquer request
    overrides={"/api/files/upload": 200 * 1024 * 1024},  # 200 MiB só no upload
    error_message="Arquivo maior que o permitido.",
)
```

São **duas** checagens:

1. **Header** — `Content-Length` acima do teto responde `413` na hora, sem ler
   um byte do corpo. Pega o caso comum, em que o cliente sabe o tamanho.
2. **Streaming** — em upload `chunked` (sem `Content-Length`), o middleware
   conta os bytes das mensagens `http.request` e aborta ao cruzar o teto.

A resposta é o envelope canônico do SDK, com HTTP 413 e o teto que recusou o
request:
`{"detail": "Arquivo maior que o permitido.", "code": "REQUEST_BODY_TOO_LARGE", "details": {"max_bytes": 2097152}}`.
`error_message=` e `error_code=` trocam os dois primeiros campos; sem eles, o
`detail` é `"Request body too large."`.

### Um teto por rota (`overrides`)

Use `overrides` *(v1.10.0+)* quando uma rota precisa de um teto **diferente**,
maior ou menor. Cada chave é um prefixo de path e o valor é o teto em bytes:

- o prefixo mais longo que casa vence, em qualquer ordem;
- `0` tira o teto daquele prefixo, como `max_bytes=0` tira o geral. Com
  `max_bytes=0`, só os `overrides` valem;
- path em `exclude_paths` fica sem teto mesmo que um `overrides` case com ele.

Isentar a rota de upload com `exclude_paths` a deixa **sem teto nenhum** aqui.
Prefira `overrides`; `exclude_paths` serve para a rota que aplica o próprio
limite.

No caso do streaming (e do `Content-Length` mentiroso, que cai na mesma
contagem), o middleware responde `413` e entrega `http.disconnect` à app, então
um handler que lê o corpo (`await request.body()`) recebe `ClientDisconnect`.
Desde o #973 essa exceção não vira erro de servidor: o middleware a descarta,
e o `ErrorEnvelopeMiddleware` de `register_exception_handlers` a deixa passar
sem log e sem `on_server_error`. Medido com uvicorn e upload `chunked` de 25
bytes contra `max_bytes=10`: antes, `ERROR: Exception in ASGI application` com
traceback (sem handlers) ou `Unhandled exception during POST /echo` (com
handlers); agora só o `413`. Um `ClientDisconnect` que não veio do `413`
continua aparecendo como antes.

### O teto de uma rota só (`exact_overrides`)

`overrides` casa por prefixo, e a rota irmã herda o teto: com
`"/api/profiles"` em 200 MiB, `/api/profiles/settings` também aceita 200 MiB.
Para o upload que mora na raiz do recurso, declare o path exato *(v1.15.0+)*:

```python
from fastapi import FastAPI
from tempest_fastapi_sdk.api import BodySizeLimitMiddleware

app: FastAPI = FastAPI()

app.add_middleware(
    BodySizeLimitMiddleware,
    max_bytes=2 * 1024 * 1024,
    exact_overrides={"/api/profiles": 200 * 1024 * 1024},
)
```

- vale para `/api/profiles` e `/api/profiles/`, e só para eles;
- é conferido antes do `overrides`;
- compara o path do request, não o template da rota: `/orders/{id}/photo` não
  casa com nada.

!!! info "`exclude_paths` casa por prefixo"
    O match é `startswith`, então quanto mais específico o prefixo, melhor —
    `("/api/files",)` libera tudo abaixo de `/api/files`. Use pra rota que
    aceita arquivo grande de propósito e aplica o **próprio** limite (via
    `UploadUtils(max_size=...)`, por exemplo). `max_bytes=0` desliga a
    checagem — não suba isso pra produção.

## Cache de resposta HTTP (ETag / 304)

`ResponseCacheMiddleware` entrega dois ganhos de performance em camadas.

**ETag + GET condicional (sempre ligado).** Toda resposta cacheável ganha um `ETag` forte (hash do corpo) e um `Cache-Control`. Quando o cliente manda um `If-None-Match` que bate, o middleware responde `304 Not Modified` sem corpo — o handler ainda roda, mas os bytes não vão pela rede.

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import ResponseCacheMiddleware


def create_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(ResponseCacheMiddleware, ttl_seconds=30)   # só ETag/304
    return app
```

**Cache server-side (opt-in via `store=`).** Com um store ligado, uma resposta `GET`/`HEAD` cacheável é guardada por `ttl_seconds`; uma requisição igual depois é servida **sem rodar o handler** (`X-Cache: HIT`), e um `If-None-Match` que bate no ETag guardado ainda curto-circuita pro `304`.

```python
from typing import Any

from fastapi import FastAPI

from tempest_fastapi_sdk.api import RedisResponseCacheStore, ResponseCacheMiddleware


def create_app(redis: Any) -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        ResponseCacheMiddleware,
        store=RedisResponseCacheStore(redis),   # compartilhado entre réplicas
        ttl_seconds=60,
        vary=("Accept-Encoding",),               # varia a chave e emite Vary
    )
    return app
```

Só métodos seguros (`GET`/`HEAD`) e respostas de sucesso (`200` por padrão) são cacheados. Respostas que optam por fora — `Cache-Control: no-store`/`private` ou com `Set-Cookie` (personalizadas) — **nunca** são guardadas.

!!! tip "Chave de cache"
    A chave é `método|path|query` mais os headers listados em `vary=`. Passe `cacheable=<predicado>` pra excluir requisições específicas, ou `exempt_paths=(...)` pra pular paths exatos. O store espelha o do idempotency (memória ou Redis com client cru), então compõe com o mesmo Redis do serviço.

!!! tip "Teto do `MemoryResponseCacheStore`"
    Com a query string na chave, cada URL diferente vira uma entrada. A cada 1000 leituras ou escritas o store em memória descarta toda entrada expirada, e `MemoryResponseCacheStore(max_entries=5_000)` põe um teto rígido: gravar com a tabela cheia descarta as expiradas e, se ainda faltar espaço, a entrada gravada há mais tempo, que vira `MISS` no próximo pedido e é guardada de novo.

### Stream nunca é drenado (e `exempt_paths` é igualdade)

Cachear significa **ler o corpo até o fim** para hashear e guardar. Num
`text/event-stream` o corpo só acaba quando o cliente desconecta, então
até a v0.285.0 uma rota SSE atrás deste middleware nunca respondia: a
requisição pendurava até o `proxy_read_timeout` do nginx e virava `504`.

Desde a v0.286.0 o middleware **passa o stream adiante intacto**. Não há
o que configurar: uma resposta com `Content-Type: text/event-stream`, ou
sem `Content-Length`, não é cacheada nem ganha `ETag`.

!!! warning "O mesmo valia para `IdempotencyMiddleware`"
    Ele drena o corpo para poder reproduzir a resposta num retry, e não
    tinha lista de isenção nenhuma. Um `POST` que devolve stream — como o
    `/generate/stream` do `make_genai_router` — pendurava do mesmo jeito
    quando o cliente mandava `Idempotency-Key`. Também passa adiante
    agora: um stream não é reproduzível a partir de store nenhum.

**`exempt_paths` mudou de significado em dois middlewares.** Ele era
igualdade em `ResponseCacheMiddleware`, `RateLimitMiddleware` e
`GracefulShutdownMiddleware`, e prefixo em `AccessLogMiddleware` e
`HoneypotBanMiddleware` — o mesmo nome de argumento, dois comportamentos.
Um serviço que isentava sua rota SSE dos dois passava a **mesma tupla**
para os dois e ganhava isenção num e nada no outro.

Agora `exempt_paths` é **igualdade nos cinco**, e prefixo tem nome
próprio:

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import AccessLogMiddleware, ResponseCacheMiddleware


def create_app() -> FastAPI:
    """Build an app whose SSE subtree is exempt from both middlewares."""
    app: FastAPI = FastAPI()
    app.add_middleware(
        ResponseCacheMiddleware,
        ttl_seconds=30,
        exempt_paths=("/health/liveness",),      # este path, e só ele
        exempt_prefixes=("/api/sse",),           # e tudo sob /api/sse
    )
    app.add_middleware(
        AccessLogMiddleware,
        exempt_prefixes=("/api/sse",),           # antes: exempt_paths
    )
    return app
```

!!! danger "Migração: `exempt_paths` de prefixo vira `exempt_prefixes`"
    Só `AccessLogMiddleware` e `HoneypotBanMiddleware` mudam de
    comportamento. Se você passava `exempt_paths=("/api/sse",)` a um
    deles contando que cobrisse `/api/sse/stream`, **renomeie para
    `exempt_prefixes`** — caso contrário a isenção deixa de valer para as
    rotas filhas.

    O alargamento contrário — tornar tudo prefixo — foi recusado de
    propósito: em `RateLimitMiddleware` uma isenção é um **buraco no rate
    limit**, e `exempt_paths=("/health",)` viraria isenção de
    `/health-admin` também, sem ninguém pedir.


### Requisição autenticada não divide entrada de cache

Repare no que a chave **não** tem: quem pediu. Se `GET /api/me` de duas pessoas cai na mesma chave, a primeira resposta guardada é servida pra segunda — e pra qualquer anônimo que peça o mesmo path.

Por isso uma requisição que carrega `Authorization`, `Cookie`, `X-Token` ou `X-API-Key` **passa por fora do store compartilhado**. Ela continua ganhando `ETag` e `304` (que são por resposta, e seguros); só não entra num cache que outra pessoa pode ler. Se a sua auth lê outro header, passe a lista em `credential_headers=`. Rota protegida por `make_token_dependency` também responde `Cache-Control: no-store`, então fica fora do store mesmo com um `header_name=` que a lista não conhece — desde que o header chegue à resposta: se a rota devolve uma `Response` própria, veja [a seção abaixo](#header-de-dependency-em-rota-que-devolve-response).

```python
from typing import Any

from fastapi import FastAPI

from tempest_fastapi_sdk.api import RedisResponseCacheStore, ResponseCacheMiddleware


def create_app(redis: Any) -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        ResponseCacheMiddleware,
        store=RedisResponseCacheStore(redis),
        ttl_seconds=60,
        cache_credentialed=True,   # opt-in: chave passa a incluir a credencial
    )
    return app
```

Com `cache_credentialed=True` um digest dos headers de credencial entra na chave, então cada chamador ganha a sua entrada e o cache volta a valer pra rota autenticada. Ligue só depois de conferir que as rotas cacheadas não carregam uma **segunda** identidade que a credencial não representa (um header de tenant, uma sessão independente do path) — nesse caso a credencial sozinha não separa o suficiente.

!!! warning "`Cache-Control` padrão é `private`"
    O default emitido é `private, max-age=<max_age>`. O middleware não tem como saber se o corpo de uma rota é personalizado, e um `public` errado ali faz um proxy compartilhado servir a resposta de um usuário pra outro. Passe `cache_control="public, max-age=…"` **de propósito**, num router que só serve conteúdo compartilhado.

## Resposta que depende de quem lê (`PrivateResponseMiddleware`)

Use quando a mesma URL responde coisas diferentes conforme o usuário — um
`is_favorite` por leitor, um preço por cliente. Um cache compartilhado na frente
da app não pode guardar essa resposta, e o cache do browser precisa saber qual
header escolhe a variante: `Cache-Control: private` e `Vary: Authorization`.

Escrever os dois na `Response` injetada só vale no `2xx`: o handler de exceção
monta outra resposta, e o `404` da mesma rota sai sem eles. Em vez disso, marque
o **request**, na dependency que resolve o leitor:

```python
# src/api/app.py
from fastapi import Depends, FastAPI, Request

from tempest_fastapi_sdk import NotFoundException, register_exception_handlers
from tempest_fastapi_sdk.api import PrivateResponseMiddleware, mark_private_response

app: FastAPI = FastAPI()
app.add_middleware(PrivateResponseMiddleware)
register_exception_handlers(app)


async def get_reader(request: Request) -> str | None:
    """Resolve who is reading, marking the response as theirs."""
    mark_private_response(request)
    return request.headers.get("authorization")


@app.get("/products/{product_id}")
async def get_product(
    product_id: int,
    reader: str | None = Depends(get_reader),
) -> dict[str, bool]:
    """Return a product as this reader sees it."""
    if product_id != 1:
        raise NotFoundException(message="Produto não encontrado")
    return {"is_favorite": reader is not None}
```

`GET /products/1` e `GET /products/2` saem os dois com `Cache-Control: private`
e `Vary: Authorization`. O mesmo vale para o `422` e, com
`register_exception_handlers`, para o `500` de exceção não tratada; rota que não
marcou o request sai sem nada (`tests/api/test_private_response.py`).

- **Marque antes de recusar.** Uma dependency que levanta `401` antes de chamar
  `mark_private_response` deixa o `401` sem os headers.
- **Token em cookie.** Quando o request não traz `Authorization` e traz cookie, o
  `Vary` sai `Authorization, Cookie`. Serviço que entrega o token por cookie deve
  passar `vary=("Authorization", "Cookie")`: assim a resposta do visitante que
  ainda não tem cookie também varia por ele.
- **O que a rota escreveu é fundido.** `no-store` e `private` ficam como estão;
  `public` e `s-maxage` saem; `max-age` continua.
- **Junto do `ResponseCacheMiddleware`,** adicione o `PrivateResponseMiddleware`
  **antes** dele: o cache enxerga o `private` e nunca guarda a resposta marcada,
  que também sai sem `ETag`. Adicionado depois, ela mantém `ETag`/`304`, e só os
  headers de credencial decidem o que entra no store.

## Header de dependency em rota que devolve `Response`

Use quando uma rota atrás de `make_token_dependency`, `make_rate_limit_dependency` ou `make_csrf_token_dependency` devolve uma `Response` própria (`JSONResponse`, `StreamingResponse`, `RedirectResponse`…). Essas dependencies escrevem header na `Response` que o FastAPI injeta nelas, e o FastAPI só copia esses headers para a resposta final quando a rota devolve **dados**. Com uma `Response` própria eles somem: o `Cache-Control: no-store` do `make_token_dependency`, o `RateLimit-*` do limite por rota e o `Set-Cookie` do token CSRF. Sem o `no-store`, um cache na frente da app pode guardar a resposta protegida por segredo e servi-la a quem não tem o segredo.

`DependencyHeadersMiddleware` põe esses headers na resposta que de fato sai:

```python
# src/api/app.py
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse

from tempest_fastapi_sdk.api import DependencyHeadersMiddleware, make_token_dependency

app: FastAPI = FastAPI()
app.add_middleware(DependencyHeadersMiddleware)


@app.get("/internal/report", dependencies=[Depends(make_token_dependency("s3cr3t"))])
async def report() -> JSONResponse:
    """Return the report as a response built by hand."""
    return JSONResponse({"ok": True})
```

Medido com `httpx.ASGITransport` (`tests/api/test_dependency_headers.py`): sem o middleware, `GET /internal/report` com o token certo sai **sem** `Cache-Control`; com ele, sai com `no-store`, e o `401` de um token errado também. Vale igual para `StreamingResponse`: o middleware só acrescenta header na mensagem de início, e o corpo passa como veio. Rota que devolve dados continua com um `no-store` só: o middleware não repete um par nome/valor que a resposta já tem. Um `Cache-Control` que a rota escreveu com outro valor fica, e o `no-store` vai ao lado — um cache que vê `no-store` em qualquer um deles não guarda.

A posição do middleware na pilha não importa. Uma dependency sua que escreve header na `Response` injetada ganha o mesmo tratamento chamando `carry_dependency_headers(request, response)`; sem o middleware instalado essa chamada não faz nada.

---
description: "Use para tirar segredo dos eventos do Sentry e ligá-lo igual na API e nos workers; contém make_sentry_before_send, redact_in_place e init_sentry."
---

# Sentry (segredo fora do evento)

Você liga o Sentry, um 500 acontece, e o evento chega no painel com o JWT do
usuário em texto puro. Esta receita mostra por que isso acontece mesmo com o
scrubber do Sentry ligado, como fechar o buraco com uma linha, e como ligar
o Sentry do mesmo jeito na API e em cada worker com `init_sentry`.

!!! info "O código vem do `tempest-common`"
    `make_sentry_before_send` e a `RedactionPolicy` são definidos no [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/redaction/) e reexportados pelo SDK em `tempest_fastapi_sdk.core`, como os mesmos objetos.

!!! info "Instalação"
    O `make_sentry_before_send` não precisa de extra: o callback só conhece o
    formato do evento, um `dict`, e o `sentry-sdk` é o que você já instala no
    serviço (`uv add sentry-sdk`). O `init_sentry` importa o `sentry-sdk` e
    vem com o extra `[sentry]` (`uv add "tempest-fastapi-sdk[sentry]"`), que
    fixa o piso em que ele sobe.

## O vazamento

O `EventScrubber` do Sentry esconde um valor pelo **nome da chave**:
`password`, `authorization`... Um segredo sem chave própria passa direto.

O caso que aparece em todo serviço FastAPI: o Sentry coleta as variáveis
locais de cada frame do traceback (é o default no `sentry-sdk` 2.x e 3.x), e
o `scope` do ASGI está numa delas. Ali os headers são uma **lista de pares**
de bytes, `[(b"authorization", b"Bearer eyJ...")]`. Não há chave
`authorization` para casar, só uma posição numa lista.

Medido com o `sentry-sdk` 2.56.0 e 3.0.2, `sentry_sdk.init` sem opção nenhuma
além do DSN, e um handler que falha com `headers` e `token` como variáveis
locais. As variáveis do frame que saíram para o transporte:

```text
token:   '[Filtered]'                                  (2.56.0)
token:   "'abc'"                                       (3.0.2)
headers: [["b'host'", "b'api.example.com'"],
          ["b'authorization'", "b'Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln'"]]
```

O JWT saiu inteiro nas duas versões. A variável chamada `token` saiu
filtrada só na 2.56.0.

## A correção: redigir pelo valor

`make_sentry_before_send()` monta um `before_send` que passa **toda string**
do evento por uma `RedactionPolicy` — a mesma da
[redação de log](logging/redaction.md#dado-pessoal-fora-de-toda-linha-redacttrue) —,
em qualquer profundidade:

```python
import sentry_sdk

from tempest_fastapi_sdk.core import make_sentry_before_send

sentry_sdk.init(
    dsn="https://public@sentry.example.com/1",
    before_send=make_sentry_before_send(),
)
```

O mesmo erro, agora:

```text
message: 'Stripe recusou [Filtered]'
token:   '[Filtered]'
headers: [["b'host'", "b'api.example.com'"],
          ["b'authorization'", "b'Bearer [Filtered]'"]]
```

Igual no 2.56.0 e no 3.0.2. O nome do header e o `host` ficam: você ainda vê
*que* havia um `Authorization`, só não vê o token.

O que a política default do callback esconde:

- **Pelo valor**, em toda string: JWT, `Bearer <credencial>`, e-mail, o
  token das rotas de capacidade do SDK (`/password-reset/<token>`...) e
  `SECRET_KEY_PATTERN` — secret key de terceiro escrita `sk_...` / `rk_...`
  (RevenueCat, Stripe `sk_live_`/`sk_test_`/`rk_live_`/`rk_test_`).
- **Pela chave**, em todo dict: as mesmas chaves sensíveis da redação de log
  (`token`, `password`, `secret`, `authorization`, `cookie`, `email`...),
  além de `chave=valor` dentro de texto.
- Tudo escrito como `[Filtered]` (`SENTRY_FILTERED`), o mesmo marcador do
  `EventScrubber`, para que um valor filtrado pelo Sentry e um filtrado pelo
  SDK se leiam igual no painel.

O callback **soma** ao scrubber do Sentry, não o substitui, e nunca descarta
o evento: devolve o mesmo `dict` que recebeu.

!!! warning "Por valor erra para o lado de esconder"
    `Bearer` casa sem olhar o tamanho, então a frase `"bearer of news"` vira
    `"[Filtered] news"`. E chave com `token` no nome some inteira — inclusive
    `token_type`. É a troca deliberada: um campo menos legível, nunca um
    segredo no painel.

## O evento mantém a forma

O Sentry espera um evento com estrutura: dict onde havia dict, lista onde
havia lista. Por isso o callback não usa `RedactionPolicy.redact_value` (o
que a redação de log usa), que devolve uma cópia achatada: a partir do
oitavo nível de aninhamento o nó vira o `str` dele, tupla vira lista e
`bytes` vira `"b'...'"`. Num evento, `exception.values[0].stacktrace.frames[i].vars.<variável>`
já está no oitavo nível.

Ele usa `RedactionPolicy.redact_in_place`:

- **Sem limite de profundidade.** Dict, lista e set são percorridos com uma
  pilha explícita, então nem um aninhamento maior que o limite de recursão do
  Python estoura. Contêiner visto duas vezes (ciclo, ou o mesmo objeto em dois
  lugares) é percorrido uma vez.
- **No lugar.** Dict e lista são alterados onde estão e voltam como o mesmo
  objeto.
- **Tipos preservados.** Tupla (named tuple também) e `frozenset` voltam como
  o mesmo tipo; `bytes` é decodificado como UTF-8 com `surrogateescape`,
  redigido e codificado de volta, então qualquer sequência de bytes faz o
  caminho de ida e volta.
- **Outros objetos ficam como estão.** Número, `None`, um objeto qualquer:
  nada vira `str`.

Você pode usá-lo fora do Sentry, em qualquer payload que precise sair sem
segredo e sem mudar de forma:

```python
from tempest_fastapi_sdk.core import RedactionPolicy

payload: dict[str, object] = {
    "headers": [(b"host", b"api.example.com"), (b"x-auth", b"Bearer abc123")],
}
RedactionPolicy().redact_in_place(payload)
print(payload)
```

```text
{'headers': [(b'host', b'api.example.com'), (b'x-auth', b'[REDACTED]')]}
```

!!! note "O que o Sentry de fato entrega ao `before_send`"
    Medido no 2.56.0 e no 3.0.2: o `sentry-sdk` serializa o evento **antes**
    de chamar o `before_send`. Por isso, no evento que o callback recebe,
    `bytes` já chega como texto `"b'...'"`, tupla como lista, e a partir de
    certa profundidade das variáveis o próprio Sentry já entrega o nó como
    texto. A preservação de tupla e `bytes` vale para o `redact_in_place`
    usado fora do Sentry; dentro dele, o que importa é a profundidade.

## Sua política

Passe uma `RedactionPolicy` para trocar o que é escondido. Ela **substitui**
a default inteira, então traga junto o que quiser manter — aqui, a secret key
e o marcador do Sentry:

```python
import sentry_sdk

from tempest_fastapi_sdk.core import (
    SECRET_KEY_PATTERN,
    SENTRY_FILTERED,
    RedactionPolicy,
    make_sentry_before_send,
)

policy: RedactionPolicy = RedactionPolicy(
    extra_keys={"cpf"},
    extra_patterns=(SECRET_KEY_PATTERN,),
    replacement=SENTRY_FILTERED,
)
sentry_sdk.init(
    dsn="https://public@sentry.example.com/1",
    before_send=make_sentry_before_send(policy),
)
```

!!! tip "Tipagem"
    O callback é genérico no tipo do evento, então o `sentry_sdk.init`
    aceita sem `cast` — conferido com mypy `--strict` e basedpyright contra
    os stubs do `sentry-sdk` 2.56.0 e 3.0.2. Um `def before_send(event:
    dict[str, object], hint: object) -> dict[str, object]` escrito à mão é
    recusado pelos dois, porque o Sentry tipa o evento como `TypedDict`.

!!! note "`_meta` fica de fora"
    O `sentry-sdk` 2.x anota valores cortados em `event["_meta"]`, com o
    caminho do valor como chave: uma variável `token` cortada vira
    `_meta...vars.token = {"": {"rem": [...]}}`. Isso não é dado do evento,
    e redigir por chave transformaria a anotação em string. O callback pula
    a chave `_meta` do topo (`SENTRY_META_KEY`).

## Um `init` para a API e os workers: `init_sentry`

Use quando o serviço tem mais de um processo — a API e um worker TaskIQ ou
um consumidor FastStream — e cada um precisa ligar o Sentry do mesmo jeito.
Copiar o bloco do `sentry_sdk.init` para cada processo acaba em worker sem
Sentry, ou com a taxa de tracing fixa em `1.0` no código.

`init_sentry` lê tudo de um mixin de settings, o `SentrySettings`, e precisa
do extra `[sentry]`:

```bash
uv add "tempest-fastapi-sdk[sentry]"
```

O `.env` de cada processo:

```bash
SENTRY_DSN=https://public@o0.ingest.sentry.io/0
SENTRY_ENVIRONMENT=production
SENTRY_TRACES_SAMPLE_RATE=0.1
SENTRY_PROFILES_SAMPLE_RATE=0.05
```

| Variável | Default | O que faz |
| --- | --- | --- |
| `SENTRY_DSN` | `""` | DSN do projeto. Vazio desliga o Sentry no processo |
| `SENTRY_ENVIRONMENT` | `""` | ambiente no painel. Vazio deixa o default do `sentry-sdk` |
| `SENTRY_TRACES_SAMPLE_RATE` | não definido | fração das transações com trace, de `0.0` a `1.0`. Sem valor, tracing desligado |
| `SENTRY_PROFILES_SAMPLE_RATE` | não definido | taxa de profiling, de `0.0` a `1.0`. Sem valor, profiling desligado |

Taxa fora de `0.0`–`1.0` recusa o boot com `ValidationError`.

### Na API

Chame antes de montar a app:

```python
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.core import init_sentry
from tempest_fastapi_sdk.settings import BaseAppSettings, SentrySettings


class Settings(SentrySettings, BaseAppSettings):
    """Settings do serviço."""


settings: Settings = Settings()
init_sentry(settings, component="api")

app: FastAPI = FastAPI()
register_exception_handlers(app)
```

### No worker TaskIQ

O evento `WORKER_STARTUP` roda só no processo do worker. Assim a API, que
importa o mesmo `broker` para enfileirar tasks, não se marca como worker:

```python
from taskiq import TaskiqEvents, TaskiqState
from taskiq_aio_pika import AioPikaBroker

from tempest_fastapi_sdk.core import init_sentry
from tempest_fastapi_sdk.settings import BaseAppSettings, SentrySettings


class Settings(SentrySettings, BaseAppSettings):
    """Settings do serviço."""


settings: Settings = Settings()
broker: AioPikaBroker = AioPikaBroker("amqp://guest:guest@localhost:5672/")


@broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def start_sentry(state: TaskiqState) -> None:
    """Liga o Sentry no processo do worker."""
    init_sentry(settings, component="worker")


@broker.task
async def send_invoice(invoice_id: int) -> None:
    """Uma task que pode falhar."""
    raise RuntimeError(f"invoice {invoice_id} failed")
```

### No consumidor FastStream

```python
from faststream import FastStream
from faststream.rabbit import RabbitBroker

from tempest_fastapi_sdk.core import init_sentry
from tempest_fastapi_sdk.settings import BaseAppSettings, SentrySettings


class Settings(SentrySettings, BaseAppSettings):
    """Settings do serviço."""


settings: Settings = Settings()
broker: RabbitBroker = RabbitBroker("amqp://guest:guest@localhost:5672/")


async def start_sentry() -> None:
    """Liga o Sentry no processo do consumidor."""
    init_sentry(settings, component="worker")


app: FastStream = FastStream(broker, on_startup=[start_sentry])


@broker.subscriber("invoices")
async def handle(invoice_id: int) -> None:
    """Um handler que pode falhar."""
    raise RuntimeError(f"invoice {invoice_id} failed")
```

### O que ele faz

- **Sem DSN, nada.** `SENTRY_DSN` vazio devolve `False` sem importar o
  `sentry-sdk`, então o ambiente de desenvolvimento não precisa nem do pacote
  nem de um projeto no Sentry.
- **Redação ligada.** O `before_send` é o `make_sentry_before_send()` desta
  página. Passe `policy=` para usar a [sua política](#sua-politica).
- **Spans redigidos também** *(v1.7.0+)*. O `before_send` só vale para evento
  de erro; com `SENTRY_TRACES_SAMPLE_RATE`, o `url.path` e o `http.query` dos
  spans levavam o token de `/auth/password-reset/{token}` e o `signature` de
  uma URL assinada em claro. O mesmo callback é instalado em
  `before_send_span` (3.x) ou `before_send_transaction` (2.x), na opção que o
  `sentry-sdk` instalado aceita, e a política padrão também esconde o `code` e
  o `state` do callback OAuth. Verificado com span real do 3.0.2 em
  `tests/core/test_sentry_span_redaction.py`.
- **`component` vira tag.** Todo evento sai com a tag `component` (`api` ou
  `worker`, `SENTRY_COMPONENT_TAG`), no escopo global, para filtrar API e
  workers no painel. O parâmetro aceita `SentryComponentEnum` ou as strings
  `"api"`/`"worker"`; outro valor levanta `ValueError`, em vez de cair calado
  num conjunto de integrações errado.
- **Integrações por componente.** Os dois ganham a integração de logging; a
  API ganha também Starlette e FastAPI. O `sentry-sdk` não tem integração de
  TaskIQ, FastStream nem aio-pika: quem leva a falha do worker ao Sentry é o
  log, porque o TaskIQ e o FastStream capturam a exceção da task e a logam em
  `ERROR` com o traceback.
- **Chamar duas vezes não reinicializa.** Se o processo já tem um cliente
  ativo — de uma chamada anterior ou de um `sentry_sdk.init` direto —, devolve
  `False` e mantém a primeira configuração e a primeira tag.
- **O resto passa direto.** Argumentos extras (`release=`,
  `send_default_pii=`...) vão para o `sentry_sdk.init` e vencem os calculados:
  um `before_send` ou `integrations` passado ali substitui o do SDK.

### Logs estruturados: `structured_logs=True`

Use quando o código escreve de propósito no produto Sentry Logs, com
`sentry_sdk.logger` — um registro de auditoria, por exemplo — e você não quer
que o resto do `logging` vá junto:

```python
import sentry_sdk

from tempest_fastapi_sdk.core import init_sentry
from tempest_fastapi_sdk.settings import BaseAppSettings, SentrySettings


class Settings(SentrySettings, BaseAppSettings):
    """Settings do serviço."""


settings: Settings = Settings()
init_sentry(settings, component="api", structured_logs=True)

sentry_sdk.logger.info("AUDIT order updated by {actor}", actor="admin")
```

- **No 2.x** liga `enable_logs=True` e mantém fora do Sentry Logs o `logging`
  da stdlib (`sentry_logs_level=None`) e o loguru, se instalado.
- **No 3.x não há o que ligar:** o `sentry_sdk.logger` envia sempre que há
  cliente ativo, com `structured_logs` `True` ou `False`.
- **Nas duas versões**, esses registros passam pelo mesmo redator, em
  `before_send_log`.

As integrações do componente não mudam. Medido por
`tests/core/test_sentry_init.py` no 2.56.0 e no 3.0.2.

!!! warning "No `sentry-sdk` 3.x, o `init` puro perde a falha do worker"
    O 3.x parou de transformar log `ERROR` em evento: o `LoggingIntegration`
    tem `event_level=None` por default e saiu das integrações default. Com
    `sentry_sdk.init(dsn=...)` sem mais nada, a task do TaskIQ que falha e o
    500 que o `register_exception_handlers` responde não chegam ao Sentry —
    zero eventos no 3.0.2, dois no 2.56.0. Com `init_sentry`, cada um é um
    evento, nas duas versões. Medido por `tests/core/test_sentry_init.py`
    (`TestEndToEnd`), no lock (3.0.2) e no piso com
    `uv run --no-sync --with sentry-sdk==2.56.0 python -m pytest tests/core/test_sentry_init.py`.

    A integração de logging é montada para se comportar igual nas duas
    majors: `ERROR` vira evento, `INFO` vira breadcrumb, e nenhum log da
    stdlib vai para o produto Sentry Logs — log não passa pelo `before_send`,
    então sairia sem redação.

!!! note "Profiling no 2.x e no 3.x"
    O 3.x removeu o `profiles_sample_rate`: passá-lo levanta
    `TypeError: Unknown option 'profiles_sample_rate'`. No 3.x,
    `SENTRY_PROFILES_SAMPLE_RATE` vira `profile_session_sample_rate` com
    `profile_lifecycle="trace"`, que perfila enquanto há transação amostrada e
    sorteia uma vez por processo, não por transação. No 2.x continua
    `profiles_sample_rate`. A escolha sai da assinatura do `sentry-sdk`
    instalado, não do número de versão.

??? info "Por que o piso do `[sentry]` é o 2.56.0"
    A instalação base do SDK traz o `markupsafe` (pelo `alembic` → `mako`),
    mas não o `jinja2`. Até o 2.55.0, a integração Starlette do `sentry-sdk`
    toma o `markupsafe` como sinal de que o `jinja2` existe e importa
    `starlette.templating`, que no Starlette 1.11.2 levanta
    `ImportError: jinja2 must be installed to use Jinja2Templates` — e o
    `sentry_sdk.init` inteiro falha, inclusive o puro, sem integração
    explícita. O 2.56.0 é a primeira versão que sobe. Reproduza numa venv
    limpa:

    ```bash
    uv venv /tmp/s && VIRTUAL_ENV=/tmp/s uv pip install "tempest-fastapi-sdk==1.5.0" "sentry-sdk==2.55.0"
    /tmp/s/bin/python -c 'import sentry_sdk; sentry_sdk.init(dsn="https://p@127.0.0.1:9/1")'
    ```

!!! note "Sem a integração asyncio no worker"
    Rodando contra um RabbitMQ local, a integração asyncio reportou como erro o
    `ChannelClosed` das tasks internas do aio-pika a cada desligamento normal
    do consumidor FastStream. Por isso o worker fica só com a de logging.

## Recap

- O `EventScrubber` do Sentry filtra por nome de chave; o header
  `Authorization` dentro do `scope` do ASGI é uma lista de pares e passa
  direto — medido no `sentry-sdk` 2.56.0 e 3.0.2.
- `sentry_sdk.init(before_send=make_sentry_before_send())` redige pelo valor
  (JWT, `Bearer`, e-mail, `sk_...`) e pela chave, escrevendo `[Filtered]`.
- O evento é alterado no lugar, sem limite de profundidade, e volta o mesmo
  objeto — nunca `None`.
- `RedactionPolicy.redact_in_place` é a peça por baixo, e serve para qualquer
  payload que precise manter tupla, `bytes` e aninhamento.
- Política própria substitui a default: traga `SECRET_KEY_PATTERN` e
  `SENTRY_FILTERED` junto se quiser mantê-los.
- `init_sentry(settings, component="api" | "worker")` liga o Sentry igual
  em todo processo a partir do `SentrySettings`: sem DSN não faz nada, a
  redação vem ligada, `component` vira tag e a segunda chamada não
  reinicializa.
- `structured_logs=True` leva o `sentry_sdk.logger` ao Sentry Logs, redigido,
  sem levar o `logging` da stdlib.
- No worker, chame-o no startup (`WORKER_STARTUP` do TaskIQ, `on_startup` do
  FastStream); a falha da task chega pelo log `ERROR`, inclusive no
  `sentry-sdk` 3.x, onde o `init` puro a perde.

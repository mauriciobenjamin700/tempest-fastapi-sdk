# Logging

Nesta receita você configura logs JSON estruturados com correlação por request, um arquivo por nível de severidade e um endpoint HTTP para lê-los. O objetivo é que cada linha de log seja parseável, rastreável até a requisição que a originou e inspecionável sem SSH no servidor.

`configure_logging` instala um handler JSON no logger raiz que emite registros JSON de uma linha carregando o request ID ativo. `LogUtils` é uma fachada fina que adiciona métodos por nível aceitando `**fields` estruturados.

!!! info "O código vem do `tempest-common`"
    `configure_logging`, `LogUtils`, `JSONFormatter` e a redação (`RedactionPolicy`, `RedactionFilter`) são definidos no [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/logging/) e reexportados pelo SDK nos mesmos caminhos, como os mesmos objetos. A redação tem página própria lá: [Redação](https://mauriciobenjamin700.github.io/tempest-common/redaction/).

```python
from tempest_fastapi_sdk.core import configure_logging
from tempest_fastapi_sdk.utils import LogUtils
from tempest_fastapi_sdk.core import get_request_id

from src.db.models import UserModel


def risky() -> None:
    """Blow up, so the log shows a real traceback."""
    raise RuntimeError("boom")


user = UserModel(email="ana@example.com")


# Imperativo — chame uma vez durante o bootstrap.
configure_logging(level="INFO", json_output=True)

# Fachada — útil para singletons de serviço.
log = LogUtils("app.users", level="INFO")
log.info("user_created", user_id=str(user.id), email=user.email)
log.warning("login_throttled", ip="1.2.3.4", attempts=5)

try:
    risky()
except RuntimeError:
    log.exception("risky_failed", op="reconcile")  # appends traceback

# Exponha o ID de correlação fora da linha de log, se necessário.
request_id = get_request_id()
```

!!! tip "Adotando num serviço que já loga em `%`-style"
    Os métodos por nível aceitam os posicionais do `logging`, então call site
    existente entra sem reescrita — e continua com interpolação **lazy** e com
    o template estável que a ferramenta de log agrega:

    ```python
    from tempest_fastapi_sdk.utils import LogUtils

    log = LogUtils("app.email", level="INFO")

    log.info("Email enviado com sucesso para %s", "ana@example.com")
    log.error("Falha ao enviar para %s: %s", "bruno@x.com", "timeout")

    log.error("Falha ao enviar para %s: %s", "bruno@x.com", "timeout", op="send")
    ```

    A última linha mostra que os dois estilos convivem: os posicionais montam
    a mensagem, e o `**fields` continua virando chave de topo no JSON.

    `funcName`/`lineno` apontam para o **seu** call site, não para dentro da
    fachada — o default é `stacklevel=2`. Quem embrulha o `LogUtils` numa
    camada própria passa `stacklevel=3` (ou mais) para atravessar os frames
    extras.

Saída JSON (uma linha — formatada aqui para legibilidade):

```json
{
  "timestamp": "2026-05-16T20:14:33.412Z",
  "level": "INFO",
  "logger": "app.users",
  "message": "user_created",
  "request_id": "d83e4b0c-7c2f-4bd6-aaa1-7d4f6cf5e5e9",
  "user_id": "9c1a5b2d-...",
  "email": "ana@example.com"
}
```

O middleware aceita um nome de header customizado (`RequestIDMiddleware(app, header_name="X-Correlation-ID")`); o mesmo header é ecoado de volta em toda resposta.


## Um conjunto de handlers, não um por módulo

`LogUtils(__name__)` é como a classe se lê, e é como ela é usada: uma linha no
topo de cada módulo.

```python
# src/services/user.py
from tempest_fastapi_sdk.utils import LogUtils

logger: LogUtils = LogUtils(__name__)

logger.info("Usuário %s criado", "u-1")
```

```python
# src/services/payment.py
from tempest_fastapi_sdk.utils import LogUtils

logger: LogUtils = LogUtils(__name__)

logger.warning("Cobrança %s expirou", "c-9")
```

Os dois módulos escrevem nos mesmos arquivos, através do **mesmo** conjunto de
handlers: o construtor configura o logger **raiz**, uma vez por processo, e
liga `__name__` a ele por propagação. O nome do logger continua em toda linha
(campo `logger`), então você ainda sabe quem escreveu o quê.

!!! warning "A primeira instância decide nível e formato"
    "Uma vez por processo" tem consequência: a segunda chamada não
    reconfigura nada, então `level=` e `json_output=` da segunda em diante são
    ignorados. Isso é o que se quer num serviço — o bootstrap decide —, mas
    surpreende em teste, onde cada caso quer o seu. Chame
    `reinitialize_logging()` entre eles.

Para isolar um logger de propósito — um subsistema cujo stream você não quer
misturado —, peça a forma antiga:

```python
from tempest_fastapi_sdk.utils import LogUtils

audit: LogUtils = LogUtils("audit", log_dir="logs/audit", scope="logger")
```


## Arquivos por nível + `500.log` isolado

**Por padrão, o SDK escreve simultaneamente no stdout E em `logs/`** (um arquivo JSON por nível). Cada arquivo recebe **apenas o seu próprio nível** (correspondência exata — um `ERROR` nunca cai no `warning.log`), então toda severidade vira um fluxo isolado e fácil de inspecionar com `grep`.

```python
from tempest_fastapi_sdk.core import configure_logging

# Defaults — stdout + logs/{debug,info,warning,error,critical,500}.log
configure_logging(level="INFO")

# Customizar diretório
configure_logging(level="INFO", log_dir="/var/log/myapp")

# Desligar arquivos (stdout puro — útil em serverless ou FS read-only)
configure_logging(level="INFO", file_output=False)

# Desligar stdout (sidecar coleta de disco)
configure_logging(level="INFO", stdout=False)

# Teto de crescimento: cada arquivo rotaciona em ~10 MB, guardando 5 gerações
configure_logging(level="INFO", max_bytes=10_000_000, backup_count=5)

# Sem rotação — quando o logrotate do host (ou um sidecar) é o dono da retenção
configure_logging(level="INFO", max_bytes=0)
```

!!! danger "Os arquivos rotacionam por padrão — e é por isso"
    `FileHandler` puro cresce sem teto. Num serviço com uma linha de log por
    request, rodando em host de longa duração, o `info.log` é o que enche o
    disco — e disco cheio derruba o serviço **e** o que mais dividir a
    partição. Por isso o default é `RotatingFileHandler` com
    `max_bytes=10_000_000` e `backup_count=5`: ~60 MB por nível, teto duro.

    O outro lado deste par já tinha o teto: o `make_logs_router` limita a
    leitura a 20 mil registros por arquivo, adicionado depois que um serviço
    com diretório de log em gigabytes respondeu com worker morto. Isto é o lado
    de quem escreve.

    Os arquivos rotacionados (`info.log.1`, `info.log.2`, …) **são** lidos
    pelo `/logs` e pela página `/admin/logs`, junto do arquivo corrente e
    dentro do mesmo teto de 20 mil registros por nível. Retenção mais longa
    que isso é trabalho de coletor.

!!! warning "Não desligue os dois"
    `configure_logging(stdout=False, file_output=False)` lança
    `ValueError` — silenciar todos os handlers deixa a aplicação
    cega.

!!! check "Log em arquivo é best-effort — nunca derruba o boot"
    Se o `log_dir` não puder ser criado ou seus arquivos não puderem ser
    abertos (FS read-only, falta de permissão de escrita, container
    endurecido, serverless, CI), o SDK **pula** os handlers de arquivo,
    emite um aviso (no logger quando o stdout está ligado, senão direto no
    `stderr`) e segue rodando só com stdout — em vez de morrer no import com
    `PermissionError: [Errno 13] ... 'logs'`. Para abrir mão do log em
    arquivo de forma explícita, passe `file_output=False`.

O resultado em disco:

```text
logs/
├── debug.log      # só registros DEBUG
├── info.log       # só registros INFO
├── warning.log    # só registros WARNING
├── error.log      # só registros ERROR (um 500 também cai aqui)
├── critical.log   # só registros CRITICAL
└── 500.log        # só erros 500 não tratados (isolado)
```

!!! danger "Erros 500 são graves — por isso ganham arquivo próprio"
    O handler catch-all registrado por `register_exception_handlers`
    marca toda exceção não tratada com o `extra` `http_500=True`. O
    `configure_logging(log_dir=...)` roteia esses registros para um
    `500.log` dedicado, **além** do `error.log`. Assim a falha mais
    grave nunca fica soterrada no meio dos outros erros.

    Isso vale para `scope="root"`, o default. Com `scope="logger"` a raiz
    não é configurada, o logger do SDK fica fora da árvore, e o registro
    não chega a nenhum dos dois arquivos — passe
    `register_exception_handlers(app, logger=log.logger)` para roteá-lo.
    Detalhe medido em
    [Avisando alguém, e escolhendo para onde o registro vai](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/http/bootstrap.md#avisando-alguem-e-escolhendo-para-onde-o-registro-vai).

!!! tip "Sempre nos logs, nunca no body"
    O traceback vai para os arquivos/terminal via logging — **não** para
    o corpo da resposta. O body de um 500 é só o envelope genérico
    (`{"detail": "Internal server error", "code": "INTERNAL_SERVER_ERROR"}`).
    Veja [Camada HTTP](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/http.md) para os flags `log_traceback` /
    `include_traceback`.
    Com `include_traceback=True` (desenvolvimento), o traceback do corpo passa
    pelo mesmo `redact_exception` e pela mesma `RedactionPolicy` do log
    *(v1.15.0+)*: o valor recusado por um schema não volta na resposta.

!!! note "Arquivos são sempre JSON"
    Os handlers de arquivo usam o `JSONFormatter` independente de
    `json_output`, para que o endpoint `/logs` consiga parseá-los. O
    `json_output` controla apenas o formato do stdout.

No scaffold, o diretório vem de `LOG_DIR` (padrão `"logs"`; deixe vazio para desativar o log em arquivo). Adicione `logs/` ao `.gitignore`.

O mixin `LogSettings` modela a configuração inteira, rotação incluída, e
`logging_kwargs()` a entrega pronta para o splat — assim a tradução
campo → argumento mora num lugar só, em vez de numa chamada escrita à mão onde
os dois argumentos mais novos são justamente os que ficam de fora:

```python
from tempest_fastapi_sdk.core import configure_logging
from tempest_fastapi_sdk.settings import LogSettings


class Settings(LogSettings):
    """Configuração do serviço."""


config = Settings()
configure_logging(**config.logging_kwargs())
```

| Variável | Padrão | O que decide |
| --- | --- | --- |
| `LOG_LEVEL` | `INFO` | Nível mínimo emitido. |
| `LOG_JSON` | `True` | JSON no stdout (arquivo é sempre JSON). |
| `LOG_DIR` | `logs` | Diretório dos arquivos; vazio desliga o log em arquivo. |
| `LOG_MAX_BYTES` | `10000000` | Tamanho em que cada arquivo rotaciona; `0` desliga a rotação. |
| `LOG_BACKUP_COUNT` | `5` | Gerações mantidas por nível. |
| `LOG_ROTATE_WHEN` | vazio | Rotaciona por tempo (`midnight`, `H`, `D`, `W0`–`W6`, `S`, `M`); vazio mantém a rotação por tamanho. |
| `LOG_ROTATE_INTERVAL` | `1` | Quantas unidades de `LOG_ROTATE_WHEN` formam um período. |

O orçamento de disco é `LOG_MAX_BYTES * (LOG_BACKUP_COUNT + 1)` por nível,
vezes os seis arquivos — sob rotação por tamanho.

### Rotacionar por tempo — manter uma semana

Teto em bytes responde "quanto disco", não "quanto tempo". Quando a
pergunta é "quero exatamente a última semana de logs", rotacione por
tempo: `rotate_when` troca cada handler de arquivo por um
`TimedRotatingFileHandler` (sempre em UTC), e `backup_count` passa a
contar **períodos**.

```python
from tempest_fastapi_sdk.core import configure_logging

configure_logging(
    level="INFO",
    log_dir="logs",
    rotate_when="midnight",
    backup_count=7,
)
```

Pelo ambiente, com o `LogSettings` da seção anterior:

```bash
LOG_ROTATE_WHEN=midnight
LOG_BACKUP_COUNT=7
```

À meia-noite UTC o arquivo do dia vira um backup com a data do período no
nome, e o mais antigo além do sétimo é apagado:

```text
logs/
├── info.log              # hoje
├── info.log.2026-10-19   # ontem
├── info.log.2026-10-18
│   ...
└── info.log.2026-10-13   # sete dias atrás — o oitavo some na próxima virada
```

Conferido em `tests/core/test_logging_time_rotation.py`: dez viradas
seguidas com `backup_count=7` deixam exatamente os sete dias mais novos.

| `rotate_when` | Período | Nome do backup |
| --- | --- | --- |
| `"S"` / `"M"` / `"H"` | segundo / minuto / hora | `info.log.2026-10-20_13-05-00` / `info.log.2026-10-20_13-05` / `info.log.2026-10-20_13` |
| `"D"` | 24 h a partir da subida | `info.log.2026-10-20` |
| `"midnight"` | dia, virando à meia-noite UTC | `info.log.2026-10-20` |
| `"W0"`–`"W6"` | semana, virando no dia indicado (`W0` = segunda) | `info.log.2026-10-20` |

`rotate_interval` multiplica a unidade: `rotate_when="H", rotate_interval=6`
rotaciona a cada seis horas.

!!! warning "Sob rotação por tempo, `max_bytes` é ignorado"
    O arquivo do período nunca é cortado por tamanho: uma rajada de log
    dentro de um dia faz o arquivo daquele dia crescer. Se o volume por
    período não for previsível, prefira a rotação por tamanho (o default)
    ou deixe a retenção com o `logrotate` do host.

!!! check "Unidade inválida falha na hora, não no primeiro log"
    `configure_logging(rotate_when="daily")` levanta `ValueError` listando as
    unidades aceitas (`validate_rotate_when`) **antes** de remover os
    handlers atuais — e `LOG_ROTATE_WHEN=daily` derruba o boot na validação
    do `Settings`.

!!! info "Os leitores enxergam os dois formatos de backup"
    `read_log_entries`, o `GET /logs` e a página `/admin/logs` leem o arquivo
    corrente e seus backups — `info.log.1` ou `info.log.2026-10-20` —, do mais
    novo pro mais antigo (`rotated_log_files`). Um diretório que trocou de
    modo continua mostrando o que o modo anterior deixou.


## Reportando um 500 seu — `error_500`

O handler catch-all do SDK marca toda exceção não tratada com `http_500=True`,
que é o filtro do `500.log`. Quando o **seu** código detecta uma falha grave
que não vira exceção — um crédito de carteira que fez rollback, uma
transferência retida no gateway —, `error_500` põe o registro no mesmo arquivo:

```python
from tempest_fastapi_sdk.utils import LogUtils

logger: LogUtils = LogUtils(__name__)


def settle(charge_id: str) -> None:
    """Credit a wallet, escalating a rollback to the 500 stream."""
    try:
        raise RuntimeError("commit failed")
    except RuntimeError:
        logger.error_500(
            "CRITICAL: crédito de carteira falhou para a cobrança %s",
            charge_id,
            charge_id=charge_id,
        )
```

O registro cai no `500.log` **e** no `error.log` — o arquivo isolado existe
para a falha grave não ficar soterrada, não para tirá-la do stream do nível. O
traceback vai junto sempre que houver um sendo tratado.

!!! tip "`exc_info="auto"` para o call site que às vezes está num `except`"
    `logger.exception(...)` exige estar dentro de um `except`; `exc_info=True`
    fora de um escreve o inútil `NoneType: None`. Um helper chamado dos dois
    lugares pede a terceira opção:

    ```python
    from tempest_fastapi_sdk.utils import LogUtils

    logger: LogUtils = LogUtils(__name__)

    logger.error("Falha ao enviar para %s", "ana@x.com", exc_info="auto")
    ```

    O default segue `False`, então call site existente não muda de saída.


## 503 esperado não é falha — `log_level` na exceção

Todo `AppException` com `status_code >= 500` cai no `500.log` com traceback,
como bug. Só que alguns `5xx` são **resposta prevista**: a integração que o
`.env` desligou (`STORAGE_ENABLED=false`) responde `503 INTEGRATION_DISABLED`
de propósito. Num serviço com storage e IA desligados, 8 dos 11 registros da
fonte "500" do painel eram esse `503`, cada um com o traceback inteiro, e o
único bug de verdade ficou no meio deles.

A exceção declara a severidade do próprio log no atributo de classe
`log_level`:

```python
import logging
from typing import ClassVar

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import AppException, register_exception_handlers
from tempest_fastapi_sdk.exceptions import IntegrationDisabledException

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


class MaintenanceException(AppException):
    """Manutenção programada: 503 esperado, não falha."""

    status_code: int = 503
    message: str = "Em manutenção programada"
    code: str = "MAINTENANCE"
    log_level: ClassVar[int | None] = logging.WARNING


app: FastAPI = FastAPI()
register_exception_handlers(app)


@app.get("/arquivos")
async def arquivos() -> None:
    raise IntegrationDisabledException("storage")


@app.get("/relatorio")
async def relatorio() -> None:
    raise MaintenanceException()


client: TestClient = TestClient(app)
print(client.get("/arquivos").status_code)
print(client.get("/relatorio").status_code)
```

Saída (medida; as linhas `httpx` do `TestClient` foram omitidas):

```text
WARNING tempest_fastapi_sdk.api.handlers: AppException 503 (INTEGRATION_DISABLED) during GET /arquivos: The storage integration is disabled in this environment
WARNING tempest_fastapi_sdk.api.handlers: AppException 503 (MAINTENANCE) during GET /relatorio: Em manutenção programada
503
503
```

Com `log_level` declarado, o handler:

- loga **nesse nível**, sem traceback;
- não põe o marcador `http_500`, então o registro fica fora do `500.log` e da
  fonte "500" do painel (continua no `warning.log`);
- não chama o `on_server_error`.

O status e o envelope não mudam. `None`, o default, mantém a regra de antes.
Do SDK, declaram `logging.WARNING` o `IntegrationDisabledException` e o
`EmailDeliveryException` (`503 EMAIL_UNAVAILABLE`), cuja falha de SMTP o mailer
já loga em `ERROR` antes de levantar.

!!! warning "Declare só o que é previsto"
    Um `5xx` de falha real (o upstream caiu, o banco recusou) continua sem
    `log_level`: é ele que precisa do traceback e do `500.log`.


## O banco e a validação citam o valor — `redact_rejected_values`

O texto de um `IntegrityError` ou de um erro de validação cita o valor recusado,
e o traceback o levaria ao log. O SDK troca esse texto por default. Veja
[Redação de dado pessoal nos logs](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/logging/redaction.md#o-banco-e-a-validacao-citam-o-valor-redact_rejected_values).

## Dado pessoal fora de toda linha — `redact=True`

`configure_logging(redact=True)` tira e-mail, `Bearer`, JWT e chave sensível de
toda linha, inclusive as que você não escreveu. Veja
[Redação de dado pessoal nos logs](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/logging/redaction.md).

## `exc_info` em todos os níveis, e o nome que o `LogRecord` não cede

`debug`, `info`, `warning`, `error` e `critical` aceitam `exc_info` como
parâmetro nomeado — `bool`, `"auto"` ou a própria exceção:

```python
from tempest_fastapi_sdk.utils import LogUtils

logger: LogUtils = LogUtils(__name__)


def refresh_cache(key: str) -> None:
    """Recarrega uma entrada, tolerando o cache indisponível."""
    try:
        raise ConnectionError("redis down")
    except ConnectionError:
        logger.warning("Cache miss em %s", key, exc_info="auto", op="refresh")
```

Os outros nomes que o `LogRecord` já usa não servem de campo:
`stack_info`, `msg`, `args`, `levelname`, `name`, `asctime` e mais. Um
campo com esse nome é recusado **na chamada**, com `TypeError`,
independente do nível:

```python
from tempest_fastapi_sdk.utils import LogUtils

logger: LogUtils = LogUtils(__name__)

try:
    logger.info("pedido processado", levelname="FAKE")
except TypeError as error:
    print(error)
```

```text
LogUtils: reserved LogRecord attribute used as a structured field:
'levelname'. logging would raise KeyError while building the record — after
the level check, so the failure stays dormant until the verbosity goes up.
Rename the field, or pass exc_info= as the named parameter every level method
accepts.
```

O conjunto de nomes é lido de um `LogRecord` de verdade, não digitado à mão,
então ele acompanha o interpretador. Medido: **22** nomes no 3.11, **23** no
3.12 e no 3.13 — o que entra é `taskName`, que não existe no 3.11.

!!! tip "Renomeie o campo, não a intenção"
    Precisa de um campo estruturado com esse sentido? Prefixe:
    `op_name` em vez de `name`, `record_args` em vez de `args`. O nome que o
    `logging` reserva é da mecânica do registro, não do seu domínio.

## Depois do Alembic — `reinitialize_logging`

`logging.config.fileConfig()` desabilita, por padrão, todo logger que já
existia. O `env.py` que este SDK ships chama exatamente isso, então uma
migration silencia os loggers da aplicação pelo resto do processo — os
registros são descartados antes de qualquer handler ver, o que parece problema
de configuração de log e não é.

```python
from tempest_fastapi_sdk.core import reinitialize_logging

reinitialize_logging()
```

Chame depois de qualquer código que reconfigure o sistema de logging. A função
re-habilita os loggers e limpa o latch de "raiz já configurado", então o
próximo `LogUtils(...)` volta a instalar handlers.


## Lendo logs por HTTP — `make_logs_router`

`make_logs_router` monta `GET /logs` e `DELETE /logs` sobre esses arquivos,
paginado e autenticado. Veja [Ler e limpar logs por HTTP](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/logging/http.md).

## Uma linha por request — `AccessLogMiddleware`

`configure_logging` formata o que você loga e `RequestIDMiddleware` amarra o id
de correlação, mas nada disso emite a **linha por request** que faz o
`make_logs_router` valer a leitura. Esse é o trabalho do `AccessLogMiddleware`:

```python
# src/api/app.py
import logging

from fastapi import FastAPI
from tempest_fastapi_sdk.api import AccessLogMiddleware, RequestIDMiddleware

app: FastAPI = FastAPI()

app.add_middleware(AccessLogMiddleware, level=logging.INFO)
app.add_middleware(RequestIDMiddleware)
```

Cada request vira um registro cujo `message` é a linha familiar
(`GET /api/users 200 12.4ms`) e cujos detalhes vão como campos de verdade —
`http_method`, `http_path`, `http_query`, `http_status`, `duration_ms`,
`client_ip` — via `extra=`. É essa diferença que faz o `JSONFormatter` gravar
chaves em vez de uma string interpolada, e portanto que faz o `GET /logs`
conseguir filtrar por elas.

!!! info "A ordem de registro não importa"
    A linha tem o `request_id` com o `AccessLogMiddleware` por dentro ou por fora do
    `RequestIDMiddleware`. Vale também para o `500` de uma exceção que escapou, com
    ou sem `register_exception_handlers`: o mesmo id sai na linha e no `x-request-id`.

    A exceção é `debug=True` ou um handler de `Exception` seu, sem o
    `register_exception_handlers`: quem responde é o `ServerErrorMiddleware` do
    Starlette, por fora de todo middleware. A linha mantém o id, a resposta sai sem o
    header. Para ter os dois, use `register_exception_handlers`.

### Nível: `ERROR` é onde a falha está

Resposta abaixo de `500` sai no `level` que você configurou (default `INFO`).
Resposta `5xx` sai em `ERROR` — tanto a que a aplicação renderizou quanto a que
escapou de um handler. Achar request que falhou filtrando por nível é o motivo
de escrever essas linhas.

A exceção que escapa é o caso que mais precisa de log e o que mais falta nas
versões escritas à mão: o handler estourou antes de mandar qualquer coisa, então
não existe status para ler. O middleware registra `500`, acrescenta o campo
`error` com o nome da classe da exceção, e **re-levanta** — quem decide o que o
cliente vê continua sendo o seu tratamento de erro.

### Stream não é request de uma hora

```python
# src/api/app.py
from fastapi import FastAPI
from tempest_fastapi_sdk.api import AccessLogMiddleware

app: FastAPI = FastAPI()

app.add_middleware(
    AccessLogMiddleware,
    exempt_paths=("/api/sse", "/api/metrics"),
)
```

`exempt_paths` casa por **prefixo**, então `("/api/sse",)` cobre
`/api/sse/stream`. Uma conexão SSE aberta por uma hora sairia no log, no
fechamento, como um request que demorou uma hora.

### Segredo na URL já foi logado

Um endpoint depreciado que recebia um token equivalente a bearer como parâmetro
de path chega ao middleware com o token na URL — recusar o request no handler
**não** desfaz o log.

As URLs com credencial que o **próprio SDK** emite já saem escondidas por
padrão, sem configuração (só no que o SDK escreve — o access log do uvicorn imprime a URL inteira, veja [Log do uvicorn](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/websocket.md#log-do-uvicorn)): o segmento de token de `/activate/{token}`,
`/password-reset/{token}`, `/email-change/{token}` e `/email-verify/{token}` (o
link do e-mail com `AUTH_BACKEND_LINKS=True` segue resgatável após a visita), o
valor de todo parâmetro `signature=` ou `*token=` da query, como o `signature`
de uma URL assinada, *(v1.7.0+)* o `code` e o `state` do callback OAuth e *(v1.10.0+)* o `ticket` do stream SSE, com o nome que você der a ele em `ticket_param=` ou `query_param=`. A
linha sai como `GET /auth/password-reset/[REDACTED] 200`. Quem faz isso é
`redact_request_url`, ligado por padrão (`redact_capability_urls=True`);
desligue só se todo mundo que lê o log também pode resgatar esses links.

| Também redigido *(v1.7.0+)* | O que sai | Desligar |
| --- | --- | --- |
| `register_exception_handlers` (500, `AppException`, `HTTPException`, validação, falha do `on_server_error`) | `path` do `extra=` e a mensagem, em `error.log` / `500.log` | não desliga |
| `SlowRequestMiddleware`, `LatencyMiddleware`, `setup_tracing`, `init_sentry` | `SlowRequestSample.path`; o `path` do exemplar de latência (guardado pelo `RedisLatencyStore`, copiado pelo `LatencyRollup`); os atributos `http.target`, `http.url` e `url.*` do span; spans (`before_send_span`, 3.x) e transações (`before_send_transaction`, 2.x) do Sentry, com a política do `before_send` | `redact_capability_urls=False`; no `init_sentry`, passe o hook em `**options` |

Parâmetro de query seu que carrega credencial: `register_credential_query_keys("invite_key")` (de `tempest_fastapi_sdk.core`), uma vez, e ele sai `[REDACTED]` em todos esses lugares. Já segredo no **path** passa pelo `redact`, **depois** disso:

```python
# src/api/app.py
import re

from fastapi import FastAPI
from tempest_fastapi_sdk.api import AccessLogMiddleware

_LEGACY_TOKEN_PATH: re.Pattern[str] = re.compile(
    r"^(?P<prefix>/api)?/auth/google/[^/]+$"
)

app: FastAPI = FastAPI()


def redact_path(value: str) -> str:
    """Replace the secret segment of a legacy path before it is logged."""
    if _LEGACY_TOKEN_PATH.match(value):
        return _LEGACY_TOKEN_PATH.sub(r"\g<prefix>/auth/google/<redacted>", value)
    return value


app.add_middleware(AccessLogMiddleware, redact=redact_path)
```

### Atrás de proxy

```python
# src/api/app.py
from fastapi import FastAPI
from tempest_fastapi_sdk.api import AccessLogMiddleware

app: FastAPI = FastAPI()

app.add_middleware(AccessLogMiddleware, trusted_ip_header="x-real-ip")
```

`client_ip` sai de `get_client_ip_from_scope`. Nunca aponte
`trusted_ip_header` para um `X-Forwarded-For` cru: esse header é **acrescentado**
ao que o cliente mandou, então a entrada mais à esquerda é escolhida pelo
atacante — e o log passaria a atribuir requests ao endereço que ele quis. Veja
[Segurança »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/security.md).

!!! check "Recap"
    - `AccessLogMiddleware` é ASGI puro: lê o status do `http.response.start` e
      deixa o caminho de exceção intocado.
    - O `request_id` entra na linha em qualquer ordem de registro: do context
      var quando ele é interno, do header da resposta quando é externo.
    - `5xx` (renderizado ou escapado) sai em `ERROR`; o resto no `level`
      configurado.
    - `exempt_paths` casa por prefixo — é o que tira o SSE do log.
    - Token das rotas de capacidade do SDK e `signature=` / `*token=` da query
      saem como `[REDACTED]` por padrão; `redact` reescreve o resto de path e
      query antes do registro existir.

## Recap

- `configure_logging` escreve JSON estruturado no stdout **e** em `logs/`, um
  arquivo por nível, cada arquivo com apenas o seu próprio nível.
- `500.log` fica isolado de propósito: o arquivo que você abre primeiro no
  incidente não vem misturado com o resto.
- O id da requisição entra em toda linha, então uma reclamação de usuário vira
  um `grep` — é isso que separa log estruturado de log bonito.
- `make_logs_router` monta `GET /logs` paginado sobre esses arquivos, mais
  recentes primeiro, para ler sem acesso ao disco do container.
- O traceback de um 5xx não carrega o valor que o banco ou a validação recusou:
  `redact_rejected_values` o troca por constraint e colunas, ou por `loc`, `msg` e
  `type`, e o `on_server_error` segue recebendo a exceção original.
- Todo nível aceita `exc_info` (`bool` ou `"auto"`); campo estruturado que
  colide com atributo do `LogRecord` é recusado na chamada, com `TypeError`.
- Com `redact=True` (ou uma `RedactionPolicy`), todo handler redige e-mail,
  `Bearer`, JWT, token das rotas de capacidade do SDK e chave sensível de mensagem, `extra=`, traceback e
  `stack_info` antes de o registro ser escrito.

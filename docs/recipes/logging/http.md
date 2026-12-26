---
description: "Use para ler ou esvaziar os arquivos de log por HTTP; contém `make_logs_router`, filtros, `DELETE /logs`, `dependencies=`, `read_log_entries` e `clear_log_files`."
---

# Ler e limpar logs por HTTP

Use para ler ou esvaziar os arquivos de log por HTTP; contém `make_logs_router`, filtros, `DELETE /logs`, `dependencies=`, `read_log_entries` e `clear_log_files`.

Parte da receita [Logging](../logging.md).

`make_logs_router` monta `GET /logs`, que lê os arquivos JSON em disco e devolve um `BasePaginationSchema[LogEntrySchema]` paginado (mais recentes primeiro).

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import make_logs_router

from src.core.settings import settings

app = FastAPI()


app.include_router(
    make_logs_router(log_dir="logs", token_secret=settings.TOKEN_SECRET.get_secret_value()),
)
```

!!! info "O comando `tempest` pede o extra `[cli]` (ou `[cli-ops]` no servidor)"
    Sem um dos dois, `tempest` sai com código 2 e imprime como instalar. Em
    desenvolvimento: `uv add --dev "tempest-fastapi-sdk[cli]"`. Detalhes em
    [Instalação → CLI](../../installation.md#cli).

!!! warning "Segredo vazio é recusado"
    `GET /logs` expõe tracebacks e metadados de request, e `DELETE /logs`
    trunca os arquivos. Os dois exigem o header `X-Token`, comparado com
    `token_secret` via `make_token_dependency` — ou as suas `dependencies=`
    (ver "Atrás da sua própria auth" abaixo). Um `token_secret` vazio (ou só
    espaço) sem `dependencies=` faz o `make_logs_router` levantar
    `ValueError` na construção: o app não sobe, em vez de subir com `/logs`
    aberto.
    Preencha o `TOKEN_SECRET` com `uv run tempest secrets init`.

    O serviço gerado pelo `tempest new` monta `/logs` só quando
    `TOKEN_SECRET` não está vazio, porque o `.env.example` sai com
    `TOKEN_SECRET=` em branco.

Para uma execução local que nada mais alcança, a recusa se desliga pelo
nome, onde quem lê a chamada vê:

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import make_logs_router

app = FastAPI()


app.include_router(
    make_logs_router(log_dir="logs", allow_unauthenticated=True),
)
```

Com `token_secret` preenchido, `allow_unauthenticated` não tem efeito: a
requisição sem `X-Token` continua recebendo `401`.

Exemplos de consulta:

```bash
# Últimos 20 registros de todos os níveis
curl -H "X-Token: $TOKEN_SECRET" "http://localhost:8000/logs"

# Só os 500 isolados, página 1, 50 por página
curl -H "X-Token: $TOKEN_SECRET" "http://localhost:8000/logs?source=500&page_size=50"

# Erros mencionando "timeout" numa janela de tempo
curl -H "X-Token: $TOKEN_SECRET" \
  "http://localhost:8000/logs?source=error&q=timeout&start=2026-05-31T00:00:00Z"
```

Parâmetros de query:

| Parâmetro | Valores | Descrição |
| --- | --- | --- |
| `source` | `all` (padrão), `debug`, `info`, `warning`, `error`, `critical`, `500` | Qual arquivo ler. `all` mescla todos os níveis; `500` retorna só os 500 isolados. |
| `q` | texto | Substring (case-insensitive) na mensagem. |
| `start` / `end` | ISO-8601 | Limita os registros a uma janela de tempo. Um valor sem offset (`2026-05-31T00:00:00`, ou só a data) é lido como UTC. |
| `page` / `page_size` | inteiros | Paginação (1-indexada). |

!!! info "A leitura é limitada por arquivo"
    Cada request lê os **20 000 registros mais recentes** de cada nível
    selecionado (`DEFAULT_MAX_RECORDS_PER_FILE`) — o arquivo corrente e os
    backups rotacionados somados, do mais novo pro mais antigo —, não o
    histórico inteiro. O
    endpoint ordena do mais novo pro mais antigo e pagina, então o que ficou de
    fora não era alcançável de qualquer forma — e sem o limite um diretório de
    log de vários gigabytes ia inteiro pra memória a cada request, derrubando o
    worker antes de responder. Ajuste com
    `make_logs_router(max_records_per_file=...)`; quando o corte acontece, um
    `WARNING` é logado nomeando o `source`.

!!! info "Uma linha ruim não derruba a página"
    Linha que não é JSON ou não valida como `LogEntrySchema` (sem `logger`,
    `level` que não é texto) fica de fora da página e do `total`, com um
    `WARNING` por request contando as puladas. Timestamp sem offset é lido
    como UTC, e byte que não é UTF-8 vira `U+FFFD` (`caf\xe9` sai `"caf�"`).

## Limpando — `DELETE /logs`

O mesmo router monta o verbo oposto, atrás do mesmo `X-Token`:

```bash
# Esvazia um nível
curl -X DELETE -H "X-Token: $TOKEN_SECRET" \
  "http://localhost:8000/logs?source=info"

# Esvazia tudo, o 500.log incluído
curl -X DELETE -H "X-Token: $TOKEN_SECRET" \
  "http://localhost:8000/logs"
```

A resposta nomeia o que foi esvaziado:

```json
{"cleared": ["debug.log", "info.log", "warning.log", "error.log", "critical.log", "500.log"]}
```

!!! warning "`all` aqui alcança o `500.log`; na leitura, não"
    É a única divergência entre os dois verbos, e é deliberada. Ler `all`
    **não** inclui o `500.log` porque todo registro dele também está no
    `error.log` — a página listaria o mesmo registro duas vezes. Limpar `all`
    **inclui**, porque um clear que deixasse o stream de 500 para trás é o
    desfecho que surpreende.

!!! info "Trunca, nunca apaga — salvo os backups, se você pedir"
    Os handlers que o `configure_logging` instalou seguram um descritor aberto
    em cada caminho. Remover o arquivo os deixaria escrevendo num inode que
    nada consegue ler de volta — o endpoint pareceria funcionar exatamente uma
    vez. Arquivo ausente é criado vazio, então a pós-condição é a mesma.

    Os backups rotacionados (`info.log.1`, `info.log.2026-10-20`) ficam
    **intactos** por padrão: apagar histórico não tem volta. Como a leitura
    os inclui, a página continua mostrando os períodos anteriores depois de
    um clear. Para apagá-los também, peça explicitamente —
    `DELETE /logs?delete_backups=true` ou
    `clear_log_files(..., delete_backups=True)` —, e eles aparecem em
    `cleared` logo depois do arquivo do nível.

!!! warning "`log_dir` vazio nunca vira o diretório corrente"
    `LOG_DIR=""` desliga o log em arquivo, mas `Path("")` é `.`. Por isso
    `make_logs_router(log_dir="")` e `clear_log_files("")` levantam
    `ValueError`, a leitura (`read_log_entries("")`) devolve nada, e a página
    `/admin/logs` mostra o estado vazio — nenhum deles lê ou trunca o
    `*.log` de onde o processo foi iniciado.

Quem precisa dos caminhos fora de uma rota — um job de arquivamento, um
coletor, um contador — usa o mesmo resolvedor que o router usa, em vez de
recopiar o mapa de nível para nome de arquivo:

```python
from pathlib import Path

from tempest_fastapi_sdk.api.routers.logs import resolve_log_files

paths: list[Path] = resolve_log_files("logs", "error")
every: list[Path] = resolve_log_files("logs", "all", include_http_500=True)
```

## Atrás da sua própria auth — `dependencies=`

Serviço que já tem login próprio (Bearer JWT de admin, role, sessão) não
precisa inventar um segredo compartilhado só para os logs. Passe a
dependência que já protege o resto do painel em `dependencies=`, e ela vale
para `GET` **e** `DELETE`:

```python
from fastapi import Depends, FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import make_logs_router, make_role_dependency
from tempest_fastapi_sdk.core import configure_logging
from tempest_fastapi_sdk.utils import JWTUtils

configure_logging(log_dir="logs")

tokens: JWTUtils = JWTUtils(secret="a-32-character-secret-for-tests!")
require_admin = make_role_dependency(tokens, ["admin"])

app: FastAPI = FastAPI()
register_exception_handlers(app)
app.include_router(
    make_logs_router(log_dir="logs", dependencies=[Depends(require_admin)]),
)
```

O que cada chamada recebe, medido com esse app:

| Requisição | Resposta |
| --- | --- |
| sem `Authorization` | `401` (`UNAUTHORIZED`) |
| Bearer com `roles: ["user"]` | `403` (`FORBIDDEN`) |
| Bearer com `roles: ["admin"]` | `200`, sem `X-Token` nenhum |

Cada item aceita as duas grafias, `Depends(require_admin)` ou só
`require_admin`. O `Depends` pronto é usado como veio, não é embrulhado de
novo.

!!! info "Como `dependencies=` convive com o `X-Token`"
    As duas peças **somam**, nunca se anulam:

    - Só `dependencies=`: elas são o gate inteiro. Nenhum `X-Token` é lido, e
      o header nem aparece no schema OpenAPI.
    - `token_secret` **e** `dependencies=`: a requisição precisa do header
      **e** de passar em toda dependência.
    - Nenhuma das duas: `ValueError` na construção, como antes, a menos que
      você passe `allow_unauthenticated=True`. Lista vazia
      (`dependencies=[]`) não conta como gate.

## Outro contrato de resposta — `read_log_entries` e `clear_log_files`

O router é uma casca sobre duas funções públicas. Quando o painel precisa de
outra forma de resposta, chame-as direto em vez de reescrever a leitura: é
nela que mora o teto por arquivo, e um leitor feito à mão que carrega o
arquivo inteiro funciona no diretório novo e derruba o worker no de vários
gigabytes.

As duas são síncronas (I/O de arquivo). Numa rota `async`, rode-as fora do
event loop com `asyncio.to_thread`:

```python
import asyncio

from fastapi import APIRouter, Depends, FastAPI
from pydantic import BaseModel

from tempest_fastapi_sdk.api import (
    LogReadResult,
    clear_log_files,
    make_role_dependency,
    read_log_entries,
)
from tempest_fastapi_sdk.utils import JWTUtils

tokens: JWTUtils = JWTUtils(secret="a-32-character-secret-for-tests!")
require_admin = make_role_dependency(tokens, ["admin"])


class AppLogsResponseSchema(BaseModel):
    messages: list[str]
    truncated: bool


router: APIRouter = APIRouter(
    prefix="/api/admin/metrics",
    dependencies=[Depends(require_admin)],
)


@router.get("/app-logs")
async def app_logs(q: str | None = None, limit: int = 100) -> AppLogsResponseSchema:
    result: LogReadResult = await asyncio.to_thread(
        read_log_entries, "logs", "error", q=q
    )
    return AppLogsResponseSchema(
        messages=[str(entry["message"]) for entry in result.entries[:limit]],
        truncated=result.truncated,
    )


@router.delete("/app-logs")
async def clear_app_logs() -> list[str]:
    return await asyncio.to_thread(clear_log_files, "logs", "error")


app: FastAPI = FastAPI()
app.include_router(router)
```

Com um `logger.error("payment gateway timeout")` gravado, o
`GET /api/admin/metrics/app-logs?q=timeout` de um admin respondeu:

```json
{"messages": ["payment gateway timeout"], "truncated": false}
```

e o `DELETE` respondeu `["error.log"]`.

- `read_log_entries(log_dir, source="all", *, q, start, end, max_records_per_file)`
  devolve um `LogReadResult`: `entries` já filtrados e do mais novo pro mais
  antigo, `truncated`, que diz se o teto cortou algum arquivo, e `skipped`,
  quantas linhas dos arquivos lidos não eram registro válido e ficaram de
  fora. Nada casou? `entries` vem `[]`.
- `clear_log_files(log_dir, source="all")` trunca no lugar e devolve os nomes
  esvaziados. Em `"all"`, o `500.log` entra — a mesma regra do `DELETE /logs`.


!!! check "Recap"
    - `configure_logging(log_dir=...)` → stdout **+** um arquivo por nível.
    - Exatidão por nível: cada arquivo só recebe a sua severidade.
    - `500.log` isola erros 500 não tratados (marcador `http_500`).
    - `make_logs_router` serve esses arquivos paginados e autenticados —
      pelo `X-Token` ou pela sua própria auth em `dependencies=`.
    - `read_log_entries` / `clear_log_files` são a leitura e a limpeza
      sem o router, para outro contrato de resposta.

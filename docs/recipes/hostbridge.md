---
description: "Use quando o serviço no WSL precisa agir no host: ler arquivos, rodar comandos e controlar energia, exposto por `make_hostbridge_router`."
---

# Controle do host (arquivos, comandos, energia)

Seu serviço roda dentro do WSL e precisa agir na **máquina** que o hospeda:
ler um arquivo em `C:\Users\...`, rodar um comando PowerShell, abrir o
seletor de arquivos nativo, desligar o computador no fim do expediente.
`tempest_fastapi_sdk.hostbridge` é essa camada — a mesma que antes vivia
como um serviço separado em cada projeto que precisava dela.

Nada aqui é montado sozinho: `create_app` não conhece este módulo, e o
router existe porque um serviço pediu.

```bash
uv add "tempest-fastapi-sdk"
```

O sistema, os arquivos e os comandos não precisam de extra nenhum — é
biblioteca padrão e FastAPI. Ler PDF precisa de `[pdf-read]`, e ler com
**layout e tabelas** precisa de `[pdf-layout]`.

!!! danger "Isto é um shell naquela máquina"
    Quem alcança estes métodos roda comando como o usuário do host e desliga
    o computador. Duas consequências, e nenhuma é opcional:
    `allowed_base_paths` começa **vazio** — negando todo caminho até alguém
    configurar — e `make_hostbridge_router` **exige** dependências de auth,
    recusando uma lista vazia. O lado que escreve (comandos, escrita,
    remoção, energia) fica atrás de `destructive=True` e vem desligado.

!!! info "O núcleo vem do `tempest-hostbridge`"
    Desde a 1.11.0 o `HostBridge`, o `RemoteHostBridge`, os schemas e a config
    moram no [`tempest-hostbridge`](https://mauriciobenjamin700.github.io/tempest-hostbridge/),
    que o SDK instala e reexporta: estes imports servem os mesmos objetos. Um
    projeto Django, um worker ou um script usa o pacote direto. O router, o
    agente e o comando `tempest hostbridge` continuam aqui.

## A primeira leitura

`HostBridge` recebe um `HostBridgeConfig` e nada mais. Tudo é `async`, e o
que toca disco ou processo roda fora do event loop:

```python
import asyncio

from tempest_fastapi_sdk.hostbridge import HostBridge, HostBridgeConfig


async def main() -> None:
    bridge = HostBridge(
        HostBridgeConfig(allowed_base_paths=("/mnt/c/Users/me/Documents",)),
    )

    info = await bridge.host_info()
    print(info.computer_name, info.os_version)

    file = await bridge.read_text("C:\\Users\\me\\Documents\\notas.txt")
    print(file.size_bytes, file.content[:80])


asyncio.run(main())
```

Repare no caminho: ele foi escrito na forma **Windows** e funcionou. O
bridge aceita as duas — `C:\Users\me` e `/mnt/c/Users/me` — e normaliza
antes de checar, com `wslpath` quando ele existe.

!!! warning "A ordem importa: resolver primeiro, checar depois"
    O caminho é resolvido (`..` colapsado, link simbólico seguido) **antes**
    de ser comparado com `allowed_base_paths`. Checar antes de resolver é o
    bug clássico: `/mnt/c/Users/me/../../../etc/passwd` começa com uma base
    permitida e termina fora dela.

`allowed_base_paths` é uma tupla, mesmo com uma pasta só: `("/srv/files",)`, com
a vírgula. Sem ela o Python lê uma string, e a config é recusada com `TypeError`
em vez de liberar `/`, a primeira letra. Uma entrada vazia, como a que sobra de
uma variável de ambiente não definida, é recusada com `ValueError`: ela liberaria
o diretório atual.

## As configurações, vindas do ambiente

Em um serviço, o lugar dessas opções é o `Settings`. Componha o mixin e
splat o mapper — a tradução campo → argumento mora num lugar só:

```python
from tempest_fastapi_sdk.settings import HostBridgeSettings, ServerSettings
from tempest_fastapi_sdk.hostbridge import HostBridge, HostBridgeConfig


class Settings(HostBridgeSettings, ServerSettings):
    """Só o que é específico do serviço fica aqui."""


settings = Settings()
bridge = HostBridge(HostBridgeConfig(**settings.hostbridge_kwargs()))
```

As variáveis de ambiente são os próprios nomes dos campos:
`HOST_ALLOWED_BASE_PATHS`, `HOST_POWERSHELL_BINARY`, `HOST_CMD_BINARY`,
`HOST_COMMAND_TIMEOUT` e `HOST_MAX_FILE_READ_BYTES` — mais `HOST_BRIDGE_URL` e
`HOST_BRIDGE_TOKEN`, que apontam o serviço para um agente no host
([Backend em container](#backend-em-container)).

!!! info "`HOST_ALLOWED_BASE_PATHS` não tem default permissivo"
    Vazio nega tudo. É a direção segura de falhar: um bridge que pode rodar
    PowerShell não deveria também poder ler o disco inteiro só porque
    ninguém lembrou de configurar.

## Expondo como HTTP

`make_hostbridge_router` devolve um `APIRouter` pronto para
`include_router`. Ele **exige** a lista de dependências — é a assinatura que
força a decisão de auth, em vez de um aviso na documentação:

```python
from fastapi import Depends, FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import make_token_dependency
from tempest_fastapi_sdk.hostbridge import (
    HostBridge,
    HostBridgeConfig,
    make_hostbridge_router,
)

app = FastAPI()
register_exception_handlers(app)

bridge = HostBridge(
    HostBridgeConfig(allowed_base_paths=("/mnt/c/Users/me/Documents",)),
)

app.include_router(
    make_hostbridge_router(
        bridge,
        dependencies=[Depends(make_token_dependency("um-segredo-longo"))],
    )
)
```

Isso monta o lado que **lê**:

| Método | Rota | O que faz |
| --- | --- | --- |
| `GET` | `/system/info` | Nome da máquina, usuário, SO, uptime |
| `GET` | `/system/files` | Lê um arquivo de texto |
| `GET` | `/system/files/list` | Lista um diretório |
| `GET` | `/system/files/pdf` | Extrai um PDF, página a página |
| `POST` | `/system/files/pick` | Abre o seletor de arquivos nativo |

O lado que **escreve** — `POST /system/exec`, `POST`/`DELETE
/system/files`, `POST /system/{shutdown,restart,abort,lock,logoff}` — só
aparece com `destructive=True`:

```python
from fastapi import Depends

from tempest_fastapi_sdk.api import make_token_dependency
from tempest_fastapi_sdk.hostbridge import (
    HostBridge,
    HostBridgeConfig,
    make_hostbridge_router,
)

bridge = HostBridge(
    HostBridgeConfig(allowed_base_paths=("/mnt/c/Users/me/Documents",)),
)

router = make_hostbridge_router(
    bridge,
    dependencies=[Depends(make_token_dependency("um-segredo-longo"))],
    destructive=True,
)
```

!!! tip "Ligue o lado destrutivo só com alguém para confirmar"
    Um assistente que executa comandos sem confirmação humana é um assistente
    que apaga a pasta errada uma vez só. O padrão que funciona é segurar a
    chamada até o usuário aprovar, mostrando os argumentos exatos.

## Os erros, com código

Toda falha sobe como exceção do envelope do SDK, então um serviço que já
chama `register_exception_handlers` responde `{detail, code, details}` sem
fiação extra — e com a frase em PT-BR ou en-US conforme o `Accept-Language`:

| Código | Status | Quando |
| --- | --- | --- |
| `HOST_INVALID_PATH` | 400 | Caminho fora das bases, ou intraduzível |
| `HOST_FILE_NOT_FOUND` | 404 | Não existe arquivo ali |
| `HOST_FILE_TOO_LARGE` | 413 | Acima de `max_file_read_bytes` |
| `HOST_FILE_DECODE_FAILED` | 400 | Bytes não decodificam — um PDF ou imagem |
| `HOST_COMMAND_FAILED` | 500 | O comando saiu com status diferente de zero |
| `HOST_COMMAND_TIMEOUT` | 504 | O comando passou do tempo e foi morto; um processo que ele deixou em segundo plano continua vivo |
| `HOST_UNAVAILABLE` | 503 | O executável que a ação chama (PowerShell, `wslpath`, `shutdown.exe`) não existe aqui — basta faltar um |

`HOST_UNAVAILABLE` é o que separa "esta máquina não tem host Windows" de
"a ação falhou": num container Linux puro, o chamador degrada em vez de
relatar erro.

## Lendo um PDF do host

```python
import asyncio

from tempest_fastapi_sdk.hostbridge import HostBridge, HostBridgeConfig
from tempest_fastapi_sdk.pdf import PdfExtractorEnum


async def main() -> None:
    bridge = HostBridge(
        HostBridgeConfig(allowed_base_paths=("/mnt/c/Users/me/Documents",)),
    )
    document = await bridge.read_pdf(
        "C:\\Users\\me\\Documents\\contrato.pdf",
        extractor=PdfExtractorEnum.LAYOUT,
    )
    for page in document.pages:
        print(page.page_number, len(page.tables), page.text[:60])


asyncio.run(main())
```

`PdfExtractorEnum.TEXT` é `pypdf` — rápido, prosa corrida, extra `[pdf-read]`.
`PdfExtractorEnum.LAYOUT` é `pdfplumber`, extra `[pdf-layout]`: mais lento, mas
recupera colunas e preenche `page.tables`.

!!! warning "Não há OCR aqui"
    Página escaneada é imagem sem camada de texto: ela volta com `text=""`
    em vez de sumir — a entrada `n` é sempre a página `n`. Cheque isso e
    mande esses arquivos para outro lugar; entregar página vazia a um modelo
    é como se inventa uma resposta confiante sobre algo que ninguém leu.

## Rodando comandos

```python
import asyncio

from tempest_fastapi_sdk.hostbridge import (
    CommandSchema,
    HostBridge,
    HostBridgeConfig,
)


async def main() -> None:
    bridge = HostBridge(HostBridgeConfig())
    result = await bridge.run_command(
        CommandSchema(command="Get-Date -Format o", shell="powershell", timeout=10),
    )
    print(result.return_code, result.stdout.strip(), result.duration_seconds)


asyncio.run(main())
```

!!! note "Elevação (UAC) não acontece daqui"
    Um comando que precisa de administrador falha. Passe por `gsudo` ou por
    uma entrada pré-criada no Agendador de Tarefas do lado Windows.

## Backend em container

Dentro de um container Docker não existe `powershell.exe` nem `/mnt/c`: o
`HostBridge` responde `HOST_UNAVAILABLE` em toda chamada. Quem tem acesso ao
host é a **máquina** em que o container roda — então o host roda um agente,
e o serviço fala com ele por HTTP:

```text
container                              host (WSL)
┌──────────────────────────┐   HTTP    ┌────────────────────────────────┐
│ serviço                  │  X-Token  │ tempest hostbridge serve       │
│   RemoteHostBridge ──────┼──────────►│   make_hostbridge_router       │
│                          │           │     HostBridge → powershell.exe│
└──────────────────────────┘           └────────────────────────────────┘
```

`RemoteHostBridge` tem os mesmos métodos, os mesmos schemas de retorno e
levanta as mesmas exceções que o `HostBridge`. O router, uma ferramenta de
chat, um script: quem está tipado contra `HostBridgeProtocol` aceita os dois
sem saber qual recebeu.

### 1. O agente, no host

O SDK não instala o uvicorn, então ele entra junto:

```bash
uv tool install "tempest-fastapi-sdk[cli-ops,pdf-read]" --with uvicorn
```

O token é obrigatório e tem no mínimo **32 caracteres**; o
`tempest secrets generate` imprime 64. Sem token, com um curto demais ou sem
uvicorn, o comando sai com código `2` antes de abrir porta nenhuma:

```bash
export HOST_BRIDGE_TOKEN="$(tempest secrets generate)"
export HOST_ALLOWED_BASE_PATHS='["/mnt/c/Users/me/Documents"]'
tempest hostbridge serve --host 172.17.0.1 --port 8765
```

A configuração vem do ambiente (e de um `.env` no diretório de trabalho)
pelo `HostBridgeSettings` — os mesmos `HOST_*` do bridge em processo — e cada
flag sobrescreve a sua variável:

| Flag | Variável | Default |
| --- | --- | --- |
| `--host` | `HOST_BRIDGE_BIND` | `127.0.0.1` |
| `--port` | `HOST_BRIDGE_PORT` | `8765` |
| `--token` | `HOST_BRIDGE_TOKEN` | — (obrigatório) |
| `--allow` (repetível) | `HOST_ALLOWED_BASE_PATHS` | `[]` (nega tudo) |
| `--destructive` / `--read-only` | `HOST_BRIDGE_DESTRUCTIVE` | `--read-only` |
| `--powershell` | `HOST_POWERSHELL_BINARY` | `powershell.exe` |
| `--cmd` | `HOST_CMD_BINARY` | `cmd.exe` |
| `--command-timeout` | `HOST_COMMAND_TIMEOUT` | `30` |
| `--locale` | — | `pt-BR` |

!!! tip "Prefira a variável à flag `--token`"
    Argumento de linha de comando aparece na lista de processos (`ps aux`)
    para qualquer usuário da máquina. A variável não.

O agente serve `/health/liveness` sem token (para o healthcheck), o router em
`/system` atrás do `X-Token` comparado em tempo constante, e **nenhum**
documento OpenAPI.

### 2. Onde ligar a porta

Medido com Docker Engine 29.10 rodando dentro do WSL (Ubuntu 24.04):

- **`127.0.0.1` (o default)** — o container **não** alcança: conexão recusada.
  Serve só para um serviço que roda no próprio host.
- **`172.17.0.1`, o IP da bridge `docker0`** — alcançado por um container na
  rede default **e** por um numa rede criada pelo usuário (a de um
  `docker compose`). Não aparece para a rede local. É a recomendação.
- **`0.0.0.0`** — alcança tudo, inclusive outras máquinas da rede. Só com
  regra de firewall na frente; o comando avisa ao subir assim.

O IP da `docker0` sai de `ip -4 addr show docker0`. Do lado do container, o
nome `host.docker.internal` **não resolve** no Docker Engine até a linha
`extra_hosts` mapeá-lo para `host-gateway` — que aponta exatamente para esse
IP:

```yaml
services:
  api:
    image: my-service
    extra_hosts:
      - "host.docker.internal:host-gateway"
    environment:
      HOST_BRIDGE_URL: "http://host.docker.internal:8765"
      HOST_BRIDGE_TOKEN: "${HOST_BRIDGE_TOKEN}"
```

!!! danger "O token é a única coisa entre a rede e um shell"
    Com `--destructive`, quem tem o token roda comando como o usuário do host
    e desliga a máquina. Mantenha o agente na `docker0` ou no loopback, gere
    o token com `tempest secrets generate` e guarde-o fora do repositório.

### 3. O serviço, no container

Os dois campos novos do `HostBridgeSettings` — `HOST_BRIDGE_URL` e
`HOST_BRIDGE_TOKEN` (`SecretStr`, nunca impresso) — decidem qual bridge o
serviço recebe. `hostbridge_from_settings` devolve um `RemoteHostBridge`
quando a URL existe e um `HostBridge` quando não, então o mesmo código roda no
host em desenvolvimento e no container em produção:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import make_token_dependency
from tempest_fastapi_sdk.hostbridge import (
    hostbridge_from_settings,
    make_hostbridge_router,
)
from tempest_fastapi_sdk.settings import HostBridgeSettings, ServerSettings


class Settings(HostBridgeSettings, ServerSettings):
    """Só o que é específico do serviço fica aqui."""


settings = Settings()
bridge = hostbridge_from_settings(settings)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield
    await bridge.aclose()


app = FastAPI(lifespan=lifespan)
register_exception_handlers(app)
app.include_router(
    make_hostbridge_router(
        bridge,
        dependencies=[Depends(make_token_dependency("um-segredo-longo"))],
        destructive=True,
    )
)
```

`HOST_BRIDGE_URL` sem `HOST_BRIDGE_TOKEN` não sobe: o `Settings()` recusa,
porque toda chamada seria recusada pelo agente. O `aclose()` existe nos dois
bridges — no `HostBridge` ele não faz nada —, então o lifespan fecha o que
recebeu sem perguntar qual é.

Sem `Settings`, a construção é direta:

```python
from tempest_fastapi_sdk.hostbridge import RemoteHostBridge

bridge = RemoteHostBridge(
    "http://host.docker.internal:8765",
    token="o-mesmo-segredo-do-agente-com-32-ou-mais",
)
```

### Os erros, do outro lado do fio

Cada falha que o agente responde volta como a **mesma classe** que o
`HostBridge` levantaria, pelo `code` do envelope — `HOST_FILE_NOT_FOUND`
vira `HostFileNotFoundError`, `PDF_DECRYPT_FAILED` vira `PdfDecryptError`, e
assim por diante, com o `details` preservado. Três situações são do fio, não
do host:

| Situação | Exceção | Código | Status |
| --- | --- | --- | --- |
| Agente fora do ar, porta fechada, conexão caiu | `HostUnavailableError` | `HOST_UNAVAILABLE` | 503 |
| Agente recusou o token (`401`/`403`) | `HostBridgeUnauthorizedError` | `HOST_BRIDGE_UNAUTHORIZED` | 503 |
| Código desconhecido — erro não tratado no host, rota de escrita num agente `--read-only` (`404`, ou `405` em `/files`, que existe para leitura), proxy no meio | `HostBridgeRemoteError` | `HOST_BRIDGE_REMOTE_ERROR` | 502 |

O token recusado vira `503`, não `401`, de propósito: quem recebe a resposta é
o usuário final do serviço, e um `401` diria a ele que a **sessão dele**
expirou. `HostBridgeUnauthorizedError` estende `HostUnavailableError`, então
quem já degrada em `HOST_UNAVAILABLE` continua degradando.

!!! info "A frase do erro é a do agente"
    O envelope carrega `detail`, `code` e `details`, mas não os valores que
    montaram a frase (o caminho, o tamanho, o tempo). O serviço com catálogo
    continua traduzindo todo código cuja frase não tem placeholder; os outros
    chegam com a frase do agente, na língua do agente (`--locale`).

### Tempo limite

Um comando roda no host até o timeout dele (`CommandSchema.timeout`, ou o
`default_command_timeout`) e o agente responde `HOST_COMMAND_TIMEOUT`. O
`RemoteHostBridge` espera esse tempo **mais uma margem** (`timeout_margin`,
10 s) antes de desistir, para a resposta do agente chegar primeiro. O seletor
de arquivos espera `timeout_seconds` mais a margem; leitura, listagem e PDF
usam `request_timeout` (60 s). Se mesmo assim o agente não responde, a
chamada levanta `HostCommandTimeoutError` com os segundos esperados.

### Subindo com o login: `systemd --user`

```ini
# ~/.config/systemd/user/tempest-hostbridge.service
[Unit]
Description=tempest hostbridge agent

[Service]
EnvironmentFile=%h/.config/tempest-hostbridge.env
ExecStart=%h/.local/bin/tempest hostbridge serve --host 172.17.0.1 --port 8765
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
```

O `tempest-hostbridge.env` guarda `HOST_BRIDGE_TOKEN=...` e
`HOST_ALLOWED_BASE_PATHS=[...]` (deixe-o `chmod 600`). Se a `docker0` ainda
não existe quando o agente sobe, o bind falha e o `Restart=on-failure` tenta
de novo a cada 5 s. Ative com
`systemctl --user daemon-reload && systemctl --user enable --now tempest-hostbridge`.

## Recap

- `HostBridge` + `HostBridgeConfig` dão a superfície inteira; `HostBridgeSettings`
  é a mesma coisa vinda do ambiente, via `hostbridge_kwargs()`.
- `allowed_base_paths` vazio nega tudo, e o caminho é resolvido antes de ser
  checado.
- `make_hostbridge_router` exige auth por assinatura, e só monta o lado que
  escreve com `destructive=True`.
- Toda falha carrega um `code` — `HOST_UNAVAILABLE` avisa que esta máquina
  não tem host para controlar.
- PDF: `[pdf-read]` para texto, `[pdf-layout]` para colunas e tabelas, sem
  OCR em nenhum dos dois.
- Em container: `tempest hostbridge serve` no host (token de 32+ caracteres,
  bind na `docker0`), `RemoteHostBridge` no serviço — ou
  `hostbridge_from_settings` com `HOST_BRIDGE_URL` + `HOST_BRIDGE_TOKEN`. Mesmos
  métodos, mesmas exceções; o fio acrescenta `HOST_BRIDGE_UNAUTHORIZED` e
  `HOST_BRIDGE_REMOTE_ERROR`.

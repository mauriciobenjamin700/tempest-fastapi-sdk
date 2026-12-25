---
description: "Use para expor ferramentas do serviço via MCP ou consumir outro servidor MCP num `Agent`; contém `mount_mcp`, auth, sessão, `add_agent_tools`, `add_fastapi_routes`, tool sobre o controller e stdio."
---

# MCP (Model Context Protocol)

O [MCP](https://modelcontextprotocol.io) é o protocolo com que um cliente de
IA (Claude Desktop, um IDE, outro agente) descobre e chama ferramentas de um
servidor. O módulo `tempest_fastapi_sdk.mcp` cobre as duas direções, em cima
do [FastMCP](https://gofastmcp.com):

| Você quer… | Use |
| --- | --- |
| que um cliente MCP chame ferramentas do **seu** serviço | `mount_mcp` + `add_agent_tools` / `add_fastapi_routes` |
| que um `Agent` do SDK use ferramentas de um servidor MCP **de fora** | `MCPToolset` |

## Instalação

```bash
pip install "tempest-fastapi-sdk[fastmcp]"
```

O extra instala `tempest-agents[mcp]`, que declara `fastmcp>=4.1.0`. O piso
é a 4.1.0 porque ela é a primeira que valida os segmentos de parâmetro de
caminho nas ferramentas geradas de OpenAPI — o mesmo caminho por onde
`add_fastapi_routes` passa argumentos escolhidos pelo modelo. A suíte do módulo
passa na 4.1.0 e na 4.2.11.

!!! note "Fora do `[all]`"
    Numa venv nova com Python 3.12, o extra somou 47 pacotes à instalação base
    do SDK (fastmcp 4.1.8), entre eles um segundo cliente HTTP (`httpx2`), e
    exige `starlette>=1.0.1`. Por isso ele é opt-in e não entra no `[all]`.
    Sem o extra, `import tempest_fastapi_sdk.mcp` funciona; cada função levanta
    `ImportError` dizendo o que instalar.

## Servir: um endpoint MCP na sua aplicação

Um serviço de pedidos que já tem uma rota `POST /orders` autenticada, e quer
que um cliente MCP possa criar pedidos, perguntar quem está logado e usar uma
ferramenta de agente que já existe:

```python title="mcp_server.py"
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI
from fastmcp import FastMCP
from pydantic import BaseModel, Field

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import make_bearer_token_dependency
from tempest_fastapi_sdk.utils import JWTUtils
from tempest_fastapi_sdk.agents import AgentContext, text_tool
from tempest_fastapi_sdk.mcp import (
    add_agent_tools,
    add_fastapi_routes,
    mcp_principal,
    mount_mcp,
)

jwt = JWTUtils("troque-por-um-segredo-de-32-bytes-ou-mais")
current_user = make_bearer_token_dependency(jwt)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    print("app: abrindo recursos")
    yield
    print("app: fechando recursos")


app = FastAPI(lifespan=lifespan)
register_exception_handlers(app)


class OrderInSchema(BaseModel):
    sku: str = Field(min_length=1, description="Código do produto.")
    quantity: int = Field(ge=1, description="Quantidade.")


class OrderOutSchema(BaseModel):
    sku: str
    quantity: int
    owner: str


@app.post("/orders", operation_id="create_order", tags=["orders"])
async def create_order(
    order: OrderInSchema,
    claims: dict[str, Any] = Depends(current_user),
) -> OrderOutSchema:
    return OrderOutSchema(sku=order.sku, quantity=order.quantity, owner=claims["sub"])


async def shout(arguments: dict[str, Any], _context: AgentContext) -> str:
    return str(arguments["text"]).upper()


server = FastMCP("pedidos", mask_error_details=True)


@server.tool
def whoami() -> str:
    """Return the subject of the token that called this tool."""
    return str(mcp_principal(dict)["sub"])


add_agent_tools(server, [text_tool("shout", "Return the text in upper case.", shout)])
add_fastapi_routes(server, app, operations=["create_order"])
mount_mcp(app, server, principal=current_user)
```

Rode com `uvicorn mcp_server:app`. O endpoint fica em `/mcp`.

### O servidor é seu: `FastMCP`

O SDK não embrulha o `FastMCP`. Você o constrói e registra ferramentas,
recursos e prompts com os decoradores dele (`@server.tool`, `@server.resource`,
`@server.prompt`), que derivam o schema das anotações de tipo — um parâmetro
anotado com um modelo Pydantic vira o schema daquele modelo.

Uma coisa o `mount_mcp` exige dele: **`mask_error_details=True`**. Num
`FastMCP` padrão, a exceção de uma ferramenta chega ao cliente com o texto
(medido no fastmcp 4.1.8, ferramenta que levanta
`RuntimeError("postgres://admin:hunter2@db/prod")`):

```text
Error calling tool 'boom': postgres://admin:hunter2@db/prod
```

Com `mask_error_details=True`, o cliente lê só o nome da ferramenta, e o texto
fica no log do servidor:

```text
Error calling tool 'boom'
```

Um servidor que não mascara é recusado na montagem:

```text
ValueError: mount_mcp serves only FastMCP servers that mask error details, or a tool exception reaches the MCP client with its text; build 'pedidos' with FastMCP(..., mask_error_details=True)
```

A checagem desce também nos servidores montados dentro do seu com
`server.mount(filho)`: cada um responde os próprios erros, e um filho que não
mascara vaza o texto mesmo com o pai mascarando. A configuração global do
fastmcp (`FASTMCP_MASK_ERROR_DETAILS=true`) também conta, porque o `FastMCP`
a lê ao ser construído. Quando a mensagem **deve** chegar ao modelo, levante
`fastmcp.exceptions.ToolError("pedido 42 já fechado")`: ela passa pela máscara
de propósito.

### A autenticação é a das suas rotas: `mount_mcp`

`mount_mcp` registra `/mcp` como uma **rota FastAPI** comum (`GET`, `POST` e
`DELETE`, fora do OpenAPI). Por isso a dependência que você passa em
`principal=` roda exatamente como roda no `POST /orders`: o mesmo
`current_user`, a mesma resposta de recusa. Sem token, a requisição para antes
de chegar ao servidor MCP:

```text
HTTP/1.1 401 Unauthorized
content-type: application/json

{"detail":"Authorization token is missing or invalid","code":"UNAUTHORIZED","details":{}}
```

O que `principal=` resolveu fica disponível dentro da ferramenta por
`mcp_principal(tipo)` — `dict` para as claims de
`make_bearer_token_dependency`, o seu model de usuário para
`make_jwt_user_dependency`. O `isinstance` é conferido, então o retorno já sai
tipado. Gates extras (permissão, papel) entram em `dependencies=`, como num
`APIRouter`.

Uma dependência `soft=True` (a que devolve `None` para quem não mandou token,
em vez de recusar) não abre o endpoint: se `principal=` resolve `None`, o
`mount_mcp` responde o mesmo `401` acima. Para aceitar chamador anônimo de
propósito, passe `allow_unauthenticated=True` — aí o anônimo chega à
ferramenta, e `mcp_principal(dict)` levanta `TypeError` para ele (`None` não é
um `dict`) — o cliente lê `Error calling tool '<nome>'`, porque o servidor
mascara o erro.

!!! danger "Endpoint aberto só por escolha explícita"
    `mount_mcp` sem `principal=` e sem `dependencies=` levanta `ValueError`. Um
    endpoint MCP executa ferramentas em nome de quem chama; aberto, executa para
    qualquer um que ache a URL. Para servir sem autenticação de propósito (uma
    demo local), passe `allow_unauthenticated=True`.

### Sessão: nenhuma por padrão, e presa ao dono quando existe

Por padrão o transporte roda **sem sessão** (`stateless=True`): cada requisição
é autenticada sozinha e nenhum `Mcp-Session-Id` é emitido. Recursos que
precisam de sessão (notificação de progresso numa requisição posterior,
sampling) pedem `stateless=False`.

Com `stateless=False`, a sessão fica **presa ao principal que a abriu**. O
`mount_mcp` guarda `Mcp-Session-Id → dono` quando o transporte emite o id, e
toda requisição seguinte com aquele id passa pela mesma dependência de
`principal=` e é comparada com o dono. O dono é o claim `sub` quando o
principal é um dicionário de claims (sobrevive à renovação do token), e o tipo
mais o `id` quando é um objeto, como o model de usuário. Outro usuário com
token válido — ou um anônimo, com `allow_unauthenticated=True` — que apresenta
o id recebe exatamente o que o transporte responde para uma sessão que não
existe:

```text
HTTP/1.1 404 Not Found
content-type: application/json

{"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Session not found"}}
```

É `404`, e não `403`, porque é o que a especificação do MCP manda responder
para sessão que o servidor não atende — o cliente abre outra —, e porque `403`
contaria a quem tentou que o id existe.

O registro é liberado quando um `DELETE` encerra a sessão, e uma ligação sem
requisição em andamento há mais de 30 minutos (a mesma janela em que o SDK do
MCP encerra a sessão ociosa) é descartada quando outra sessão abre. Ele vive
no processo, como as próprias sessões do transporte: atrás de vários workers,
a sessão só funciona se as requisições dela chegam ao worker que a abriu.

!!! note "Sem `principal=`, todos são o mesmo dono"
    A ligação compara o principal. Montado só com `dependencies=` (um segredo
    compartilhado, por exemplo), todo chamador tem a mesma identidade e a
    sessão não separa um do outro. Um principal sem identidade estável — um
    dicionário sem `sub`, um objeto sem `id` — faz a requisição falhar com
    `TypeError`; sirva esse caso com `stateless=True`.

### O lifespan é composto, não substituído

O transporte MCP precisa rodar dentro do lifespan da aplicação. `mount_mcp`
troca o `app.router.lifespan_context` por um que entra primeiro no **seu**
lifespan e depois no do transporte — o MCP para antes de os recursos que você
abriu fecharem. Rodando o exemplo e encerrando com `Ctrl+C`:

```text
INFO:     Waiting for application startup.
app: abrindo recursos
INFO:     Application startup complete.
...
INFO:     Waiting for application shutdown.
app: fechando recursos
INFO:     Application shutdown complete.
```

Chame `mount_mcp` depois de definir o lifespan da aplicação, e sirva com o
lifespan ligado (o uvicorn liga por padrão; num teste, `with TestClient(app)`).

### Ferramentas de agente que já existem: `add_agent_tools`

`add_agent_tools(server, tools)` publica `AgentTool`s com o `parameters` que
elas já declaram — o cliente MCP vê o mesmo schema que um `Agent` do SDK vê. O
contrato de falha é o dos agentes:

| A ferramenta… | O cliente MCP recebe |
| --- | --- |
| levanta `AgentToolError("pedido 42 já fechado")` | o erro com essa mensagem |
| levanta qualquer outra exceção | `tool failed: <Tipo>` — o texto fica no log do servidor, porque pode carregar uma DSN ou um token |
| passa de `timeout` (padrão 120 s) | `tool '<nome>' timed out after <n>s` |
| devolve `ToolResult` com artefatos | o texto, e cada artefato como conteúdo `image`/`audio` do MCP ou recurso binário embutido |

Cada chamada roda com um `AgentContext` novo: uma chamada MCP não carrega
artefatos de chamadas anteriores.

### Rotas FastAPI, sem duplicar schema: `add_fastapi_routes`

`add_fastapi_routes(server, app, operations=[...], tags=[...])` publica as
rotas que você **escolheu** — por `operation_id` ou por tag — com o schema tirado
do OpenAPI da própria aplicação. Sem seleção ela levanta `ValueError`: expor
todas as rotas (inclusive os `DELETE`) não é padrão. Um `operation_id` que não
existe, ou uma tag sem rota, também levanta — que é o que avisa quando a função
foi chamada antes de as rotas serem incluídas.

A chamada vai para a rota no mesmo processo (transporte ASGI, sem socket), e
**as credenciais do cliente MCP vão junto**: `Authorization` e `Cookie` (os
nomes em `forward_headers`) são copiados da requisição MCP. A rota autentica com
as próprias dependências, e autentica **quem chamou o MCP** — no exemplo, o
`owner` do pedido é o `sub` do token do cliente. Esses cabeçalhos também saem
do schema da ferramenta, e um valor que o modelo coloque nos argumentos é
sobrescrito (ou removido, se a requisição MCP não tinha o cabeçalho).

A rota vê a chamada como veria a requisição MCP: o `Host` e o endereço do
cliente são os da requisição MCP (um `TrustedHostMiddleware` aceita, e um
limite por IP conta cada cliente no próprio balde), e uma exceção não tratada
na rota termina no `500` que a aplicação responde por HTTP, nunca como a
própria exceção — e o cliente MCP lê `Error calling tool '<nome>'`, sem o texto
dela.

A ferramenta só executa a operação escolhida: cada chamada confere em qual rota
a aplicação vai cair e responde `404` quando o `operation_id` dela não está na
seleção.

#### Argumento de caminho com barra: `{key:path}`

Um argumento de caminho só aceita `/` quando a rota o declara com `:path`, como
em qualquer rota FastAPI. Aqui `key` aceita e `tenant` não:

```python title="arquivos_mcp.py"
import asyncio

from fastapi import FastAPI
from fastmcp import Client, FastMCP

from tempest_fastapi_sdk.mcp import add_fastapi_routes

app = FastAPI()


@app.get("/tenants/{tenant}/files/{key:path}", operation_id="read_file")
async def read_file(tenant: str, key: str) -> dict[str, str]:
    return {"tenant": tenant, "key": key}


server = FastMCP("arquivos", mask_error_details=True)
add_fastapi_routes(server, app, operations=["read_file"])


async def main() -> None:
    async with Client(server) as client:
        for tenant in ("acme", "acme/files/x"):
            result = await client.call_tool(
                "read_file",
                {"tenant": tenant, "key": "2026/relatorio.pdf"},
                raise_on_error=False,
            )
            print(result.is_error, result.structured_content)


asyncio.run(main())
```

A saída:

```text
False {'tenant': 'acme', 'key': '2026/relatorio.pdf'}
True None
```

A segunda chamada é recusada antes de chegar à rota. O caminho dela é
decodificado para `/tenants/acme/files/x/files/2026/relatorio.pdf`, e a rota
leria `tenant="acme"`: outro valor, que a chamada da ferramenta não mostra. O
cliente lê `Error calling tool 'read_file'`, e o motivo fica no log do servidor.

O fastmcp recusa barra em argumento de caminho por conta própria a partir da
4.2.10, com uma opção única para todas as rotas publicadas. O SDK liga essa opção
só quando uma rota escolhida declara `:path`, e continua recusando nos outros
parâmetros o que o fastmcp recusa: `/`, `\` e as formas codificadas (`%2F`).

Numa aplicação com `root_path`, um caminho que comece por ele também é recusado.
Com `root_path` em `/api`, a aplicação tira esse prefixo antes de rotear, e
`tenant="api"` em `/{tenant}/orders` cairia em `/orders`, outra rota.

!!! tip "Cabeçalho de `make_token_dependency`"
    Uma rota protegida por segredo compartilhado lê outro cabeçalho
    (`X-Token` por padrão). Acrescente-o:
    `forward_headers=("authorization", "cookie", "x-token")`.

O OpenAPI é gerado uma vez, na chamada, e o cache da aplicação
(`app.openapi_schema`) é deixado como estava — a página `/docs` continua vendo
rotas incluídas depois.

### Ferramenta nativa sobre o seu controller: `Depends` do FastMCP

Use quando a ferramenta não corresponde a uma rota — ou quando você quer que ela
chame o controller direto, sem passar por HTTP — num serviço montado em camadas
(router → controller → service → repository). O caminho é o mesmo do
[composition root](agents-db.md): uma função `build_*` monta o grafo a partir de
uma sessão, e cada porta de entrada só decide **de onde** a sessão vem. A rota
recebe a sessão pelo `Depends` do FastAPI; a ferramenta MCP, pelo `Depends` do
FastMCP:

```python title="pedidos_camadas.py"
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from fastapi import Depends, FastAPI
from fastmcp import FastMCP
from fastmcp.dependencies import Depends as McpDepends
from pydantic import BaseModel as PydanticModel
from sqlalchemy import String, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    register_exception_handlers,
)
from tempest_fastapi_sdk.api import RequestIDMiddleware, make_bearer_token_dependency
from tempest_fastapi_sdk.utils import JWTUtils, LogUtils
from tempest_fastapi_sdk.mcp import mcp_principal, mount_mcp

logger: LogUtils = LogUtils(__name__, log_dir=None)
db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
jwt: JWTUtils = JWTUtils("troque-por-um-segredo-de-32-bytes-ou-mais")
current_user = make_bearer_token_dependency(jwt)


class OrderModel(BaseModel):
    __tablename__ = "orders"

    sku: Mapped[str] = mapped_column(String(32))
    owner: Mapped[str] = mapped_column(String(64))


class OrderResponseSchema(PydanticModel):
    id: UUID
    sku: str
    owner: str


class OrderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session: AsyncSession = session

    async def list_by_owner(self, owner: str) -> list[OrderModel]:
        logger.info("repository.list_by_owner", owner=owner)
        rows = await self.session.scalars(
            select(OrderModel).where(OrderModel.owner == owner),
        )
        return list(rows)


class OrderService:
    def __init__(self, repository: OrderRepository) -> None:
        self.repository: OrderRepository = repository

    async def list_mine(self, owner: str) -> list[OrderResponseSchema]:
        logger.info("service.list_mine", owner=owner)
        orders = await self.repository.list_by_owner(owner)
        return [
            OrderResponseSchema(id=order.id, sku=order.sku, owner=order.owner)
            for order in orders
        ]


class OrderController:
    def __init__(self, service: OrderService) -> None:
        self.service: OrderService = service

    async def list_mine(self, owner: str) -> list[OrderResponseSchema]:
        logger.info("controller.list_mine", owner=owner)
        return await self.service.list_mine(owner)


def build_order_controller(session: AsyncSession) -> OrderController:
    return OrderController(OrderService(OrderRepository(session)))


def get_order_controller(
    session: AsyncSession = Depends(db.session_dependency),
) -> OrderController:
    return build_order_controller(session)


@asynccontextmanager
async def order_controller_for_tool() -> AsyncIterator[OrderController]:
    async with db.get_session_context() as session:
        yield build_order_controller(session)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await db.connect()
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    async with db.get_session_context() as session:
        session.add_all(
            [OrderModel(sku="CAFE", owner="maria"), OrderModel(sku="PAO", owner="joao")],
        )
        await session.commit()
    yield
    await db.disconnect()


app: FastAPI = FastAPI(lifespan=lifespan)
app.add_middleware(RequestIDMiddleware)
register_exception_handlers(app)


@app.get("/orders/mine")
async def my_orders(
    claims: dict[str, Any] = Depends(current_user),
    controller: OrderController = Depends(get_order_controller),
) -> list[OrderResponseSchema]:
    return await controller.list_mine(claims["sub"])


server: FastMCP = FastMCP("pedidos", mask_error_details=True)


@server.tool
async def list_my_orders(
    controller: OrderController = McpDepends(order_controller_for_tool),
) -> list[OrderResponseSchema]:
    """List the orders that belong to the caller."""
    return await controller.list_mine(str(mcp_principal(dict)["sub"]))


mount_mcp(app, server, principal=current_user)
```

Rode com `uvicorn pedidos_camadas:app --port 8765`, e chame a ferramenta com o
`MCPToolset`, mandando um `X-Request-ID` próprio:

```python title="chamar_pedidos.py"
import asyncio

from tempest_fastapi_sdk.utils import JWTUtils
from tempest_fastapi_sdk.agents import AgentContext
from tempest_fastapi_sdk.mcp import MCPToolset

jwt: JWTUtils = JWTUtils("troque-por-um-segredo-de-32-bytes-ou-mais")


async def main() -> None:
    token = jwt.encode({"sub": "maria", "typ": "access"})
    async with MCPToolset.http(
        "http://127.0.0.1:8765/mcp",
        name="pedidos",
        token=token,
        headers={"X-Request-ID": "pedido-mcp-1"},
    ) as pedidos:
        tools = {tool.name: tool for tool in await pedidos.tools()}
        print(tools["list_my_orders"].parameters)
        result = await tools["list_my_orders"].invoke({}, AgentContext())
        print(result.text)


asyncio.run(main())
```

A saída:

```text
{'type': 'object', 'additionalProperties': False, 'properties': {}}
[{"id":"3896f995-4a24-403d-8026-1fc3059f5088","sku":"CAFE","owner":"maria"}]
```

O parâmetro `controller` **não aparece** no schema da ferramenta: o FastMCP
resolve quem é `Depends` antes de chamar a função e o tira do que o modelo vê.
Quem chamou vem de `mcp_principal(dict)`, que lê o que `principal=` resolveu no
`mount_mcp` — o controller recebe o `sub` do token, nunca um argumento que o
modelo escolhe.

#### Uma requisição, três camadas, o mesmo `request_id`

O `RequestIDMiddleware` vale também para `/mcp`, porque `mount_mcp` serve o
transporte numa rota comum da aplicação. A chamada acima e um
`GET /orders/mine` com `X-Request-ID: pedido-http-1` deixaram no log do servidor:

```text
{"timestamp": "2026-12-02T17:38:59.694700Z", "level": "INFO", "logger": "pedidos_camadas", "message": "controller.list_mine", "request_id": "pedido-mcp-1", "owner": "maria"}
{"timestamp": "2026-12-02T17:38:59.694772Z", "level": "INFO", "logger": "pedidos_camadas", "message": "service.list_mine", "request_id": "pedido-mcp-1", "owner": "maria"}
{"timestamp": "2026-12-02T17:38:59.694799Z", "level": "INFO", "logger": "pedidos_camadas", "message": "repository.list_by_owner", "request_id": "pedido-mcp-1", "owner": "maria"}
{"timestamp": "2026-12-02T17:39:00.402457Z", "level": "INFO", "logger": "pedidos_camadas", "message": "controller.list_mine", "request_id": "pedido-http-1", "owner": "maria"}
{"timestamp": "2026-12-02T17:39:00.402531Z", "level": "INFO", "logger": "pedidos_camadas", "message": "service.list_mine", "request_id": "pedido-http-1", "owner": "maria"}
{"timestamp": "2026-12-02T17:39:00.402553Z", "level": "INFO", "logger": "pedidos_camadas", "message": "repository.list_by_owner", "request_id": "pedido-http-1", "owner": "maria"}
```

A ferramenta MCP e a rota passam pelas mesmas três camadas, e cada linha carrega
o id da requisição que a originou — filtrar o log por `pedido-mcp-1` mostra a
chamada inteira, do controller ao repository.

#### A sessão abre antes da ferramenta e fecha depois dela

O FastMCP entra no `order_controller_for_tool()` antes de chamar
`list_my_orders` e sai dele quando a função retorna — com `print` em cada ponto,
a ordem medida foi `session open` → `tool returning` → `session closed`, antes
de a resposta chegar ao cliente. `get_session_context()` faz commit na saída e
rollback se a ferramenta levantar (ver [Agentes de IA (banco de dados)](agents-db.md)).

!!! warning "A dependência do FastAPI não serve para o FastMCP"
    São dois sistemas de injeção diferentes, e os dois enganos óbvios não
    levantam na montagem — só quando a ferramenta roda, e o cliente MCP lê só
    `Error calling tool 'list_my_orders'`, porque o servidor mascara o erro:

    | Você passa para `McpDepends`… | O log do servidor mostra | O mypy |
    | --- | --- | --- |
    | `get_order_controller` (a fábrica da rota, com `Depends(db.session_dependency)`) | `AttributeError: 'Depends' object has no attribute 'scalars'` — no repository, depois de controller e service já terem rodado | não acusa |
    | um gerador `async def ... yield` sem `@asynccontextmanager` | `AttributeError: 'async_generator' object has no attribute 'list_mine'` | acusa: `Incompatible default for parameter "controller"` |

    O gerador cru é injetado como está, e o parâmetro com `Depends(...)` do
    FastAPI fica com o próprio objeto `Depends` como valor. Por isso a porta MCP
    tem a própria função, decorada com `@asynccontextmanager`, e as duas portas
    só compartilham o `build_order_controller`.

!!! tip "Rota ou ferramenta nativa?"
    Se a operação já é uma rota, `add_fastapi_routes` reaproveita tudo — a
    validação, as dependências de auth, o tratamento de erro — sem uma linha
    nova. A ferramenta nativa compensa quando a operação não existe como rota,
    ou quando o retorno para o modelo deve ser diferente do da API.

## Consumir: ferramentas de outro servidor MCP num `Agent`

`MCPToolset` mantém **uma** conexão com um servidor MCP e transforma as
ferramentas que ele lista em `AgentTool`s. Contra o servidor acima, com o
modelo roteirizado pelo `ScriptedBackend` (ver
[Agentes de IA (testes)](agents-testing.md)):

```python title="mcp_client.py"
import asyncio

from tempest_fastapi_sdk.utils import JWTUtils
from tempest_fastapi_sdk.agents import Agent
from tempest_fastapi_sdk.agents.testing import (
    ScriptedBackend,
    replies,
    replies_with_tool,
    tool_steps,
)
from tempest_fastapi_sdk.mcp import MCPToolset

jwt = JWTUtils("troque-por-um-segredo-de-32-bytes-ou-mais")


async def main() -> None:
    token = jwt.encode({"sub": "maria", "typ": "access"})
    backend = ScriptedBackend(
        [
            replies_with_tool("pedidos_whoami"),
            replies_with_tool("pedidos_create_order", {"sku": "CAFE", "quantity": 2}),
            replies("Pedido criado."),
        ],
    )
    async with MCPToolset.http(
        "http://127.0.0.1:8000/mcp",
        name="pedidos",
        token=token,
        prefix="pedidos_",
    ) as pedidos:
        tools = await pedidos.tools()
        print([tool.name for tool in tools])
        run = await Agent(backend, tools=tools).run("Faça um pedido de 2 cafés.")
    for step in tool_steps(run):
        print(step.name, "->", step.output)
    print(run.stop_reason, run.output)


asyncio.run(main())
```

Com o `mcp_server.py` rodando na porta 8000, ele imprime:

```text
['pedidos_whoami', 'pedidos_shout', 'pedidos_create_order']
pedidos_whoami -> maria
pedidos_create_order -> {"sku":"CAFE","quantity":2,"owner":"maria"}
completed Pedido criado.
```

`prefix=` separa ferramentas de dois servidores que usam o mesmo nome;
`include=` adapta só as que você listar.

!!! warning "Um nome remoto igual ao de uma ferramenta sua"
    O `Agent` despacha pelo nome e recusa duas ferramentas diferentes com o
    mesmo nome: `ValueError` na construção, em qualquer ordem da lista. Um
    servidor externo que passe a listar `send_email` não recebe as chamadas da
    sua `send_email` local, mas o agente deixa de subir. Dê um `prefix=` ao
    toolset para os nomes nunca colidirem. Ou passe as ferramentas que o agente
    já tem em `reserved=`: a recusa vem antes, em `tools()`, e a mensagem diz
    qual servidor listou o nome repetido:

    ```python
    from tempest_fastapi_sdk.agents import Agent, AgentBackend, AgentTool
    from tempest_fastapi_sdk.mcp import MCPToolset


    async def build_agent(
        backend: AgentBackend, local: list[AgentTool], crm: MCPToolset
    ) -> Agent:
        """Junta as ferramentas locais e as do servidor sem deixar sombrear."""
        return Agent(backend, tools=[*local, *await crm.tools(reserved=local)])
    ```

### Servidor local, por stdio

Servidores MCP distribuídos como programa (`uvx`, `npx`, um script Python)
falam por stdio. `MCPToolset.stdio` sobe o processo no `connect` e o encerra no
`disconnect`:

```python title="stdio_client.py"
import asyncio
import sys

from tempest_fastapi_sdk.agents import AgentContext
from tempest_fastapi_sdk.mcp import MCPToolset


async def main() -> None:
    async with MCPToolset.stdio(
        sys.executable,
        ["local_server.py"],
        name="local",
    ) as local:
        tools = {tool.name: tool for tool in await local.tools()}
        print(tools["add"].parameters)
        result = await tools["add"].invoke({"a": 2, "b": 3}, AgentContext())
        print(result.text)


asyncio.run(main())
```

Com um `local_server.py` que define `add(a: int, b: int) -> int` num `FastMCP` e
termina em `server.run(transport="stdio")`, a saída é:

```text
{'type': 'object', 'additionalProperties': False, 'properties': {'a': {'type': 'integer'}, 'b': {'type': 'integer'}}, 'required': ['a', 'b']}
5
```

O `StdioTransport` do FastMCP, no padrão (`keep_alive=True`), deixa o
subprocesso vivo depois que o `Client` sai do `with` — medido no fastmcp 4.1.8:
o PID do servidor ainda respondia 1 s depois. O `MCPToolset.stdio` passa
`keep_alive=False`, e a suíte confere que o processo do servidor deixa de
existir depois do `disconnect()`.

### Ciclo de vida

`MCPToolset` tem `connect()` e `disconnect()`, idempotentes — é um
`LifecycleResource`, então também abre no lifespan da aplicação ou em
`TaskQueue(resources=[...])` e fica aberto a vida do processo. As ferramentas
adaptadas chamam pela conexão do toolset: depois do `disconnect` elas
respondem com `AgentToolError("... is not connected")`, que o modelo lê, em vez
de travar.

### Erros que o modelo lê

| Acontece… | A ferramenta levanta |
| --- | --- |
| o servidor marca o resultado como erro | `AgentToolError` com o texto do servidor |
| a chamada passa de `timeout` (padrão 30 s) ou do `deadline` da execução do agente | `AgentToolError("... timed out after <n>s")` |
| a execução do agente já não tem tempo | `AgentToolError("no time left ...")`, sem chamar |
| o servidor responde com erro JSON-RPC | `AgentToolError` com a mensagem do erro |
| o transporte quebra | a exceção sobe, e o agente a mostra como `tool failed: <Tipo>` — o texto pode carregar a URL do servidor |

Imagem, áudio e recurso binário que o servidor devolve viram **artefatos** do
agente (`<ferramenta>.png`, …), nunca base64 no prompt; o texto da ferramenta
diz com que nome cada um foi salvo.

## Recap

- `mount_mcp(app, server, principal=current_user)` serve um `FastMCP` em `/mcp`
  atrás das mesmas dependências das suas rotas, dentro do lifespan da app —
  e só um `FastMCP(..., mask_error_details=True)`.
- Com `stateless=False`, a sessão fica presa a quem a abriu; outro principal
  recebe `404`.
- `add_agent_tools` publica `AgentTool`s com o schema que elas já têm;
  `add_fastapi_routes` publica as rotas escolhidas, com o schema do OpenAPI e as
  credenciais do chamador.
- Uma ferramenta nativa chega ao controller com `Depends` do **FastMCP** sobre
  uma função `@asynccontextmanager` que abre a sessão e chama o mesmo `build_*`
  da rota; a fábrica do FastAPI não serve ali. O `request_id` do
  `RequestIDMiddleware` atravessa as camadas também numa chamada MCP.
- `MCPToolset.http` / `.stdio` trazem ferramentas de outro servidor para um
  `Agent`, com timeout e erros convertidos em `AgentToolError`.

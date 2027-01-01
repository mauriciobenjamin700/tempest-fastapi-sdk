---
description: "Use para enviar mensagens de WhatsApp pelo gateway zap-api com o cliente gerado; contém envio versus entrega, retry com idempotência, três formas de mídia, corpo `bytes` e regeneração."
---

# WhatsApp pela zap-api

O `zap-api` é o gateway de WhatsApp da casa. O SDK ships o cliente inteiro
dele — 42 schemas e 35 operações — gerado da especificação OpenAPI e
commitado, então você importa e usa, sem rodar codegen no seu serviço.

!!! info "O cliente vem do `tempest-integrations`"
    O núcleo mora no [`tempest-integrations`](https://mauriciobenjamin700.github.io/tempest-integrations/), que o SDK instala e
    reexporta. Fora do FastAPI, como em Django ou num script, importe de
    `tempest_integrations.messaging.zap`.

```python
import asyncio

from tempest_fastapi_sdk.integrations.messaging.zap import (
    SendTextRequest,
    ZapClient,
    zap_http_client,
)


async def main() -> None:
    """Enviar uma mensagem de texto."""
    async with zap_http_client("http://127.0.0.1:3000", "<sua chave>") as http:
        client: ZapClient = ZapClient(http)
        accepted = await client.send_text(
            body=SendTextRequest(
                to="5511999999999", text="seu pedido saiu para entrega"
            ),
            idempotency_key="4f1c9a2e-...",
        )
        print(accepted.id, accepted.status, accepted.deduped)


asyncio.run(main())
```

A autenticação é o header `x-api-key` (`ZAP_API_KEY_HEADER`), e só ele.
`zap_http_client` configura o `HTTPClient` com esse header como default e
recusa `base_url` ou `api_key` vazios na construção — não há fallback por
query string, e o `idempotency_key` **não** autentica nada.

## Configurar com `ZapSettings` e abrir no `lifespan`

Use `ZapSettings` quando a URL, a chave da API e o segredo do webhook vêm do
ambiente (ou do `.env`). O mixin compõe com `EnvironmentSettings` e entrega
`zap_http_kwargs()` já tipado (`ZapHttpKwargs`) para `zap_http_client`:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvironmentSettings,
    ZapSettings,
)
from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZapClient,
    zap_http_client,
)


class Settings(EnvironmentSettings, ZapSettings, BaseAppSettings):
    """Configuração do serviço com a integração zap-api."""


settings: Settings = Settings()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Abre o cliente HTTP da zap-api junto com a aplicação.

    Args:
        app (FastAPI): Instância da aplicação.

    Yields:
        None: Enquanto o serviço aceita requisições.
    """
    if not settings.ZAP_ENABLED:
        app.state.zap = None
        yield
        return
    async with zap_http_client(**settings.zap_http_kwargs()) as http:
        app.state.zap = ZapClient(http)
        yield


app: FastAPI = FastAPI(lifespan=lifespan)
```

- `ZAP_BASE_URL`, `ZAP_API_KEY`, `ZAP_WEBHOOK_SECRET`, `ZAP_TIMEOUT` (default
  `10.0`) e `ZAP_ENABLED` (default `True`) vêm prontos do mixin.
- Em `ENV=production` com `ZAP_ENABLED=true`, `ZAP_BASE_URL` ou `ZAP_API_KEY`
  vazios derrubam o boot via `production_violations()`.
- Com `ZAP_ENABLED=false`, a checagem de produção é pulada e
  `settings.disabled_integrations()` inclui `"zap"`.
- `settings.zap_webhook_secret` devolve `str | None` (`None` quando
  `ZAP_WEBHOOK_SECRET` está vazio), pronto para passar ao receiver de webhook.

## Enviar não é entregar

Esta é a parte que muda como você escreve o serviço. Um envio responde
`202` com a **linha que foi enfileirada**, não com a confirmação de que o
WhatsApp recebeu:

```python
import asyncio

from tempest_fastapi_sdk.utils import HTTPClient
from tempest_fastapi_sdk.integrations.messaging.zap import (
    AcceptedResponseStatus,
    SendTextRequest,
    ZapClient,
)


async def main() -> None:
    """Ler o status que o 202 devolve."""
    http: HTTPClient = HTTPClient(
        base_url="http://127.0.0.1:3000",
        default_headers={"x-api-key": "<sua chave>"},
    )
    async with http:
        client: ZapClient = ZapClient(http)
        accepted = await client.send_text(
            body=SendTextRequest(to="5511999999999", text="oi"),
        )
        assert accepted.status == AcceptedResponseStatus.QUEUED


asyncio.run(main())
```

O `status` caminha `queued → sending → sent → delivered → read`, ou
`failed`. Essas transições chegam no **webhook de status** do gateway.

!!! info "`id` e `status` são nuláveis, e só num caso"
    Um gateway rodando **sem persistência** (`DATABASE_URL` não setada)
    envia inline em vez de enfileirar, e responde o mesmo `202` com `id` e
    `status` nulos — não existe linha de outbox para nomear nem para
    reportar estado. É a única situação em que eles vêm nulos.

!!! tip "O webhook é modelado à mão"
    A especificação descreve o webhook em prosa e **não** declara um bloco
    `webhooks` nem `callbacks`, então não há o que gerar dela — medido em
    2026-12-26 contra o documento que este pacote gerou: 34 operações, zero
    `callbacks`, `webhooks` ausente. O receiver é portado do código do
    gateway: veja [Receber mensagens do WhatsApp (zap-api)](zap-inbound.md).

## Retry precisa da chave de idempotência

Como o envio é assíncrono, um `202` perdido deixa você sem saber se a
mensagem foi enfileirada. Reenviar às cegas manda duas.

Passe um `idempotency_key` novo por mensagem, e **reutilize o mesmo** ao
repetir aquela mensagem:

```python
import asyncio
from uuid import uuid4

from tempest_fastapi_sdk.utils import HTTPClient
from tempest_fastapi_sdk.integrations.messaging.zap import (
    SendTextRequest,
    ZapClient,
)


async def main() -> None:
    """Repetir um envio sem mandar a mensagem duas vezes."""
    http: HTTPClient = HTTPClient(
        base_url="http://127.0.0.1:3000",
        default_headers={"x-api-key": "<sua chave>"},
    )
    async with http:
        client: ZapClient = ZapClient(http)
        key: str = str(uuid4())

        accepted = await client.send_text(
            body=SendTextRequest(to="5511999999999", text="oi"),
            idempotency_key=key,
        )

        again = await client.send_text(
            body=SendTextRequest(to="5511999999999", text="oi"),
            idempotency_key=key,
        )
        assert again.deduped is True
        assert again.id == accepted.id


asyncio.run(main())
```

A segunda chamada é o retry: a rede caiu e você não viu a resposta.
Repetindo com a **mesma** chave, o gateway devolve a linha original
(`deduped: true`) e não envia nada de novo.

!!! danger "A chave fica presa à mensagem, não à tentativa"
    Ela é escopada ao seu consumidor e **continua reivindicada enquanto a
    linha existir**. Reutilizar uma chave antiga para uma mensagem
    **nova** responde `deduped: true` e **não envia nada** — o silêncio
    parece sucesso. Gere uma chave por mensagem.

## O que mais dá para fazer

| Método | O que faz |
| --- | --- |
| `send_text`, `send_image`, `send_video`, `send_audio`, `send_document` | Enfileiram uma mensagem. Todos aceitam `reply_to` |
| `send_location` | Enfileira um ponto no mapa (`latitude`, `longitude`, `name`, `address`) |
| `send_status` | Publica um status de texto, visto só por `recipients` |
| `list_groups`, `get_group`, `list_group_messages`, `list_group_senders`, `list_group_changes`, `request_group_history` | Leitura dos grupos de que o número participa |
| `upload_image`, `upload_video`, `upload_audio`, `upload_document` | Enviam o arquivo no corpo, em `multipart/form-data` |
| `send_image_base64`, `send_video_base64`, `send_audio_base64`, `send_document_base64` | Enviam o arquivo embutido em base64, em JSON |
| `react` | Enfileira uma reação de emoji a uma mensagem |
| `set_typing`, `mark_read` | Sinais de presença. Respondem `204` |
| `check_number` | Se o número existe no WhatsApp, e o JID dele |
| `get_history` | Últimas mensagens de um chat (`limit` de 1 a 200) |
| `get_message_media` | Os bytes da mídia de uma mensagem armazenada |
| `start_session`, `get_session_status`, `get_session_qr`, `get_session_qr_image`, `disconnect_session` | Ciclo de vida da conexão |
| `health`, `ready`, `metrics` | Sondas e exposição Prometheus |

O `to` aceita duas grafias, e a diferença é real: os `send_*` exigem
dígitos (`^\d{10,15}$`), enquanto `react`, `mark_read` e `set_typing`
aceitam também o JID completo que o webhook de entrada entrega
(`^\d{10,15}(@s\.whatsapp\.net)?$`).

## Publicar um link com prévia: conversa, grupo e status

*(desde a 1.15.0)* Com uma URL no texto, o gateway busca a primeira na hora do
envio e monta o cartão com as tags Open Graph da página: `og:title`,
`og:description` e `og:image`. Quem gera essa página é o
[`make_share_router`](share-preview.md):

```python
from tempest_fastapi_sdk.integrations.messaging.zap import (
    SendStatusRequest,
    SendTextRequest,
    ZapClient,
)


async def publish_link(
    zap: ZapClient,
    *,
    item_id: str,
    link: str,
    phone: str,
    group: str,
    contacts: list[str],
) -> None:
    """Publica o link numa conversa, num grupo e no status.

    Args:
        zap (ZapClient): Cliente do gateway.
        item_id (str): Item compartilhado, usado na chave de idempotência.
        link (str): URL pública da página do item.
        phone (str): Telefone da conversa, só dígitos.
        group (str): JID do grupo (`...@g.us`).
        contacts (list[str]): Telefones que veem o status, até 256.
    """
    await zap.send_text(
        body=SendTextRequest(to=phone, text=link),
        idempotency_key=f"share-{item_id}-{phone}",
    )
    await zap.send_text(
        body=SendTextRequest(chat=group, text=link),
        idempotency_key=f"share-{item_id}-{group}",
    )
    await zap.send_status(
        body=SendStatusRequest(text=link, recipients=contacts),
        idempotency_key=f"share-{item_id}-status",
    )
```

- **Conversa** usa `to`, só dígitos. **Grupo** usa `chat`, o JID que o webhook
  entrega em `message.from_`. Mande um dos dois: ambos, ou nenhum, é `400`. O
  `chat` vale também para imagem, vídeo, áudio e documento.
- **Status** é só texto, e só quem está em `recipients` vê. Número sem conta no
  WhatsApp é pulado. No webhook, o `kind` é `ZapOutboundKindEnum.STATUS`.
- **A página precisa estar num endereço público.** O gateway não busca em
  `localhost` nem em rede privada. Se a página não responde, a mensagem sai sem
  o cartão. `link_preview=False` desliga a busca.

Para listar os grupos e achar o JID, use `list_groups()`.

!!! info "O gateway precisa ter essas rotas"
    Grupo, status e prévia chegaram juntos na `zap-api`. O cliente novo num
    gateway antigo continua enviando para telefone; o resto depende de atualizar
    o gateway.

## Três formas de mandar mídia

A mesma imagem chega ao WhatsApp por três caminhos, e a escolha é sobre
onde o arquivo está:

| Rota | Quando usar |
| --- | --- |
| `send_image(body=...)` | O arquivo já tem URL pública; o gateway baixa |
| `upload_image(file=...)` | O arquivo só existe no disco de quem chama |
| `send_image_base64(body=...)` | Você já tem os bytes e quer um corpo JSON só |

As de `upload_*` são `multipart/form-data`, então o cliente as expõe com
os campos do formulário achatados — o arquivo em `files`, os escalares em
`data`:

```python
import asyncio
from pathlib import Path

from tempest_fastapi_sdk.utils import HTTPClient
from tempest_fastapi_sdk.integrations.messaging.zap import ZapClient


async def main() -> None:
    """Subir uma imagem do disco."""
    http: HTTPClient = HTTPClient(
        base_url="http://127.0.0.1:3000",
        default_headers={"x-api-key": "<sua chave>"},
    )
    async with http:
        client: ZapClient = ZapClient(http)
        accepted = await client.upload_image(
            file=Path("nota-fiscal.png").read_bytes(),
            to="5511999999999",
            caption="sua nota fiscal",
        )
        print(accepted.id, accepted.status)


asyncio.run(main())
```

!!! warning "O arquivo é `bytes`, e isso é por causa do retry"
    O `HTTPClient` repete a requisição em erro de rede e em `5xx`, e um
    retry reenvia os mesmos argumentos. Um objeto de arquivo já foi
    consumido na primeira tentativa, então a segunda subiria um corpo
    truncado — que o servidor não tem como distinguir de um arquivo curto.
    Por isso o part é `bytes`.

    Passando um stream direto ao `HTTPClient`, ele **não repete**: uma
    tentativa só, e a resposta dela é o que você recebe. É a troca certa
    entre não repetir e repetir errado.

!!! note "O limite é `MEDIA_MAX_BYTES`"
    16MB por default, aplicado enquanto o corpo trafega — um upload grande
    demais é cortado no meio do voo, não bufferizado inteiro para ser
    recusado depois. O cliente vê `413`.

## Corpo que não é JSON chega como `bytes`

Três operações respondem um corpo de sucesso que não é JSON:
`get_message_media` (`application/octet-stream`), `get_session_qr_image`
(`image/png`) e `metrics` (`text/plain`). O cliente as tipa `-> bytes` e
entrega o corpo **sem decodificar** — a especificação não carrega charset,
e adivinhar um corrompe em silêncio.

```python
import asyncio
from pathlib import Path

from tempest_fastapi_sdk.utils import HTTPClient
from tempest_fastapi_sdk.integrations.messaging.zap import ZapClient


async def main() -> None:
    """Salvar a mídia de uma mensagem recebida."""
    http: HTTPClient = HTTPClient(
        base_url="http://127.0.0.1:3000",
        default_headers={"x-api-key": "<sua chave>"},
    )
    async with http:
        client: ZapClient = ZapClient(http)

        media: bytes = await client.get_message_media("3EB0C767D26B8E3C1A2B")
        Path("recebido.bin").write_bytes(media)

        scrape: bytes = await client.metrics()
        print(scrape.decode("utf-8"))


asyncio.run(main())
```

!!! danger "A mídia não é rebaixável"
    O gateway baixa a mídia enquanto a mensagem ainda está em memória, e o
    WhatsApp **não a serve de novo**. Uma mensagem cujo download falhou ou
    estourou `MEDIA_MAX_BYTES` fica armazenada com tipo e sem arquivo, e
    responde `404` aqui. Este endpoint é o único caminho para esses bytes —
    busque-os quando o webhook de entrada avisar, não depois.

!!! note "`health` e `ready` continuam `-> None`"
    Estas duas não são o caso acima: a especificação as declara **sem
    content**, então não há corpo declarado para tipar. Só que elas
    respondem JSON de verdade — medido em 2026-09-06 contra um gateway
    rodando:

    ```console
    $ curl -s http://127.0.0.1:3000/health
    {"status":"ok","session":"disconnected","ready":false,
     "reconnectAttempts":0,"queue":{"queued":0,"oldestQueuedSeconds":null}}
    $ curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3000/ready
    503
    ```

    O `/ready` devolve o mesmo objeto sem o `status`. **Nada no repositório
    reproduz isto**: o gateway é externo, e não há fixture nem cassette
    aqui — o comando acima é a evidência, e ele precisa de um gateway no
    ar. Declarar o schema no gateway faz a regeneração passar a expô-lo,
    e aí passa a ser verificável offline como o resto.

## Regenerar

O cliente é gerado do documento OpenAPI do gateway, no repositório do
[`tempest-integrations`](https://github.com/mauriciobenjamin700/tempest-integrations):

```bash
make zap-fetch    # relê o documento do gateway (precisa dele no ar)
make zap-regen    # regenera a partir do vendorizado, offline
```

O SDK reexporta o resultado, então a mudança chega subindo a versão do pacote.
O `zap-fetch` lê de `ZAP_OPENAPI_URL`, ou de `http://127.0.0.1:3000` por
default. Diferente do OpenPix e do Mercado Pago, **não existe URL pública
canônica** para esta especificação — ela é nossa, e é servida de onde o
gateway estiver. Por isso o arquivo vendorizado é a autoridade, e o
`SPEC_SHA256` registra de quais bytes o checkout do `tempest-integrations`
gerou.

## Recapitulando

- `ZapSettings` lê `ZAP_*` do ambiente, protege o boot em produção e alimenta
  `zap_http_client(**settings.zap_http_kwargs())` no `lifespan`.
- `ZapClient` sobre `zap_http_client`, com `x-api-key` (`ZAP_API_KEY_HEADER`)
  como header default.
- Envio responde `202` e uma linha enfileirada — **não** uma entrega.
- Uma `idempotency_key` por mensagem, reutilizada só em retry da mesma.
- Corpo não-JSON chega como `bytes`; a mídia só existe uma vez.
- O webhook (entrada e status) se recebe com `make_zap_webhook_dependency`:
  [Receber mensagens do WhatsApp (zap-api)](zap-inbound.md).
- O cliente é gerado no repositório do `tempest-integrations`; o SDK o reexporta.

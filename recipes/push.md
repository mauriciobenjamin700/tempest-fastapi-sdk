# Push (web + mobile num fluxo só)

Um produto que tem site **e** app acaba com duas APIs de notificação: uma
para o navegador, outra para o celular, e um caller que precisa saber de
que tipo é cada aparelho antes de mandar qualquer coisa. O módulo
`tempest_fastapi_sdk.push` existe para apagar essa diferença.

Você diz "notifica esse usuário". O SDK lê os aparelhos dele, manda cada
um pelo transporte certo, e **apaga exatamente os que o provedor
renegou** — 404/410 no Web Push, `UNREGISTERED` no FCM. Uma regra, dois
vocabulários.

!!! info "Instalação"
    - Web: extra `[webpush]` — `uv add "tempest-fastapi-sdk[webpush]"`.
    - Mobile: extra `[firebase]` — `uv add "tempest-fastapi-sdk[firebase]"`
      (o mesmo extra e a mesma service account da
      [Auth Firebase](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/firebase-auth.md); uma credencial serve às duas
      features).
    - Só web, só mobile, ou os dois: você instala o que usa.
      `import tempest_fastapi_sdk.push` funciona sem nenhum dos dois.

!!! info "Já uso `webpush`, quebra?"
    Não. `tempest_fastapi_sdk.webpush` continua exportando
    `WebPushDispatcher`, `WebPushSubscriptionService`,
    `make_web_push_router` e os schemas — mesmo código, mesmos nomes. O
    módulo `push` é **adição**, não substituição: use quando quiser um
    caminho só para navegador e celular. A receita de
    [Web Push](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/webpush.md) continua valendo para quem só tem navegador.

## O caminho mínimo

### 1. A tabela de aparelhos

```python
# src/db/models/device.py
from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from uuid import UUID

from tempest_fastapi_sdk.db import BaseDeviceTokenModel


class DeviceModel(BaseDeviceTokenModel):
    """Um aparelho — navegador ou celular — que recebe notificação."""

    __tablename__ = "device_tokens"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
```

Uma tabela para os dois mundos: linha de navegador guarda `p256dh` /
`auth`; linha de celular deixa esses campos `NULL` e põe o token de
registro do FCM em `token`.

??? info "Meu usuário tem PK inteira"
    `user_id_column` monta a FK nos dois casos: `UUID` (o padrão) ou `int`.
    Com `int` a coluna é `BIGINT`, que o PostgreSQL aceita apontando para
    uma PK `INTEGER` ou `BIGINT`. O `# type: ignore` existe porque a base
    anota `Mapped[UUID]`.

    ```python
    # src/db/models/device.py
    from sqlalchemy.orm import Mapped

    from tempest_fastapi_sdk.db import BaseDeviceTokenModel, user_id_column


    class DeviceModel(BaseDeviceTokenModel):
        """Um aparelho de um usuário com PK inteira."""

        __tablename__ = "device_tokens"

        user_id: Mapped[int] = user_id_column(  # type: ignore[assignment]
            "users", user_id_type=int
        )
    ```

    O serviço ganha o tipo da chave no segundo parâmetro:
    `DeviceService[DeviceModel, int]`. Sem ele, continua `UUID`.

### 2. Os transportes

```python
# src/api/dependencies/push.py
from tempest_fastapi_sdk.auth import FirebaseAuth
from tempest_fastapi_sdk.push import FCMTransport, WebPushTransport
from tempest_fastapi_sdk.webpush import WebPushDispatcher

from src.core.settings import settings

firebase = FirebaseAuth(credentials_path=settings.FIREBASE_CREDENTIALS_PATH)

transports = [
    WebPushTransport(WebPushDispatcher(**settings.webpush_kwargs())),
    FCMTransport(auth=firebase),
]
```

`FCMTransport(auth=...)` reaproveita o app Firebase que a verificação de
ID token já inicializou — uma service account carregada, duas features.

### 3. O serviço e a rota

```python
# src/api/dependencies/services.py
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.push import DeviceService

from src.api.dependencies.push import transports
from src.db.models import DeviceModel


def device_service(session: AsyncSession) -> DeviceService[Any]:
    """Constrói o serviço de aparelhos para a requisição."""
    repository: BaseRepository[Any] = BaseRepository(session, model=DeviceModel)
    return DeviceService(repository, transports)
```

```python
# src/api/routers/push.py
from tempest_fastapi_sdk.push import make_push_router

from src.api.dependencies.auth import current_user_id
from src.api.dependencies.services import device_service
from src.core.settings import settings
from src.db.session import get_session

router = make_push_router(
    service_factory=device_service,
    session_factory=get_session,
    current_user_id=current_user_id,
    vapid_public_key=settings.VAPID_PUBLIC_KEY,
)
```

Pronto: `POST /api/push/register`, `POST /api/push/unregister` e
`GET /api/push/vapid-public-key`.

!!! info "O `/unregister` só remove dispositivo do próprio usuário"
    O token de dispositivo é credencial, mas vaza — log de terceiro, aparelho
    compartilhado. Por isso o router passa o usuário autenticado para
    `DeviceService.unregister(token, user_id=...)`: token de outra conta
    continua cadastrado, e a resposta é o mesmo `200` de um token
    desconhecido, sem revelar de quem ele é. Se você sobrescreve `unregister`
    com a assinatura antiga (sem `user_id`), o router confere a posse por
    `list_for_user` antes de chamar o seu override.

!!! info "Endpoint web interno é recusado no `/register`"
    Um registro `web` passa pelo dispatcher do `WebPushTransport` antes de
    ser gravado (`WebPushDispatcher.check_endpoint`): endpoint que não é
    `https`, ou que é ou resolve para loopback, rede privada ou link-local,
    responde `422 PUSH_ENDPOINT_NOT_PUBLIC`. É a mesma regra do envio, com o
    mesmo `allow_private_networks` — detalhes em
    [Web Push](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/webpush.md#para-onde-o-envio-vai).

### 4. Notificar

```python
import asyncio
from typing import Any
from uuid import UUID

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.push import DeviceService, PushPayloadSchema

from src.api.dependencies.push import transports
from src.db.models import DeviceModel
from src.db.session import get_session


async def main() -> None:
    """Run this example."""
    async for session in get_session():
        repository: BaseRepository[Any] = BaseRepository(session, model=DeviceModel)
        service: DeviceService[Any] = DeviceService(repository, transports)
        result = await service.notify_user(
            UUID("2f1b0f1e-0f4a-4e35-9a5f-2c8a2f9a1234"),
            PushPayloadSchema(
                title="Pedido confirmado",
                body="Seu pedido #1042 saiu para entrega.",
                tag="order:1042",
                data={"url": "/orders/1042"},
            ),
        )
        print(result.as_dict())


asyncio.run(main())
```

Saída típica com três aparelhos, um deles morto:

```json
{"delivered": 2, "pruned": ["ios/9f2c1a0b3d4e"], "failed": [], "skipped": []}
```

## Como funciona, peça por peça

### O contrato: um método

```python
from typing import Protocol

from tempest_fastapi_sdk.push import PushDevice, PushPayloadSchema


class PushDispatcher(Protocol):
    """Entrega uma notificação para um aparelho."""

    platforms: frozenset[str]

    async def send(self, device: PushDevice, payload: PushPayloadSchema) -> str | None:
        """Entrega o payload no aparelho e devolve o id da mensagem, se houver."""
        ...
```

É um `Protocol`, no mesmo formato que `UploadStorage` usa para storage:
o serviço depende do contrato, nunca de um backend concreto. Um teste
passa um transporte falso sem herdar de nada; um provedor novo (APNs
direto, Huawei Push) entra sem tocar no serviço.

O `str` é o id que o provedor deu à mensagem aceita; quem não tem id
devolve `None`. Um transporte anotado `-> None` continua valendo.

O interessante — fan-out, poda, falha parcial — é trabalho do **serviço**,
não do transporte. É o que impede as duas metades de divergirem.

### O payload que atravessa os dois

`PushPayloadSchema` é a interseção que sobrevive nos dois provedores:

| Campo | No navegador | No FCM |
| --- | --- | --- |
| `title` / `body` | `Notification` | `messaging.Notification` |
| `image` | `icon` da notificação | `notification.image` |
| `tag` | `tag` (coalescência) | `android.collapse_key` + `apns-collapse-id` |
| `data` | payload do `notificationclick` | `data` |

!!! warning "`data` é `dict[str, str]`, e isso não é capricho"
    O FCM **recusa** valores que não sejam string. O schema estreita o
    tipo aqui para o erro aparecer na borda, com nome de campo, em vez de
    virar rejeição do provedor no meio de um fan-out.

### A poda: uma regra, dois códigos

Esse é o ponto do módulo. Quando o provedor diz que o aparelho não existe
mais, a linha sai do banco — mas cada provedor fala isso do seu jeito:

| Provedor | Sinal | Vira |
| --- | --- | --- |
| Web Push | HTTP 404 / 410 | `PushDeviceGoneError` → linha apagada |
| Web Push | `p256dh` fora da curva P-256 ou `auth` que não é base64url; endpoint IPv6 literal ou com `usuário:senha@` (a `py_vapid` não assina o `aud`) | `PushDeviceGoneError` → linha apagada (#1041) |
| FCM | `UnregisteredError` | `PushDeviceGoneError` → linha apagada |
| FCM | `SenderIdMismatchError` (token de outro projeto) | `PushDeviceGoneError` → linha apagada |
| FCM | `InvalidArgumentError` com a frase "The registration token is not a valid FCM registration token" | `PushDeviceGoneError` → linha apagada (#1192) |
| FCM | credencial recusada pelo Google (`RefreshError` de `invalid_grant`, chave revogada, relógio errado) | `PushError` → linha **mantida**: a culpa é do serviço, não do aparelho (#1042) |
| Qualquer um | qualquer outra falha | `PushError` → linha **mantida**, tenta de novo |

!!! danger "`InvalidArgumentError` do FCM só poda quando a frase acusa o token"
    O FCM levanta `InvalidArgumentError` tanto para token ruim quanto
    para **payload malformado**, e o tipo da exceção não separa os dois.
    Tratar o tipo como "aparelho morto" apagaria a frota inteira do usuário
    na primeira vez que um corpo de notificação sair errado. O
    `firebase-admin` preserva a frase da resposta, e só a que diz que o
    token de registro não é válido poda; qualquer outra mantém a linha, ao
    custo de uma tentativa falha por fan-out até o cliente re-registrar.

    O detalhe estruturado (`fieldViolations` em `message.token`) **não** é
    usado: há relato do FCM respondendo isso para
    [token válido com problema no payload](https://github.com/firebase/firebase-admin-node/issues/1224).

### Falha de um aparelho não aborta os outros

As entregas rodam concorrentes e independentes. O resultado diz o que
aconteceu com cada uma. Isso vale também para um transport que levante
algo fora de `PushError` (um transport seu, ou o `FCMTransport` antes da
#1042, que deixava escapar o `RefreshError` e derrubava até os aparelhos
web): o `DeviceService` loga a exceção com traceback e marca só aquele
aparelho como falho, sem apagar a linha.

```python
import asyncio
from typing import Any
from uuid import UUID

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.push import DeviceService, PushFanoutResult, PushPayloadSchema

from src.api.dependencies.push import transports
from src.db.models import DeviceModel
from src.db.session import get_session


async def main() -> None:
    """Run this example."""
    async for session in get_session():
        repository: BaseRepository[Any] = BaseRepository(session, model=DeviceModel)
        service: DeviceService[Any] = DeviceService(repository, transports)
        result: PushFanoutResult = await service.notify_user(
            UUID("2f1b0f1e-0f4a-4e35-9a5f-2c8a2f9a1234"),
            PushPayloadSchema(title="Oi"),
        )
        print(result.delivered)   # quantos aceitaram
        print(result.pruned)      # apagados (mascarados)
        print(result.failed)      # falharam e continuam na tabela
        print(result.skipped)     # sem transporte configurado


asyncio.run(main())
```

#### Por que este aparelho não recebeu?

Cada item de `result.results` é um `PushResult` com o que o provedor
respondeu:

| Desfecho | `delivered` | `pruned` | `error_code` | `status_code` |
| --- | --- | --- | --- | --- |
| Aceito | `True` | `False` | `None` | `None` |
| Token morto (FCM) | `False` | `True` | `UNREGISTERED` | `404` |
| Token malformado (FCM) | `False` | `True` | `INVALID_ARGUMENT` | `400` |
| Payload inválido (FCM) | `False` | `False` | `INVALID_ARGUMENT` | `400` |
| Assinatura morta (Web Push) | `False` | `True` | `None` | `404` / `410` |
| Outra recusa (Web Push) | `False` | `False` | `None` | o status HTTP |
| Credencial do Google recusada, ou claims VAPID que não assinam | `False` | `False` | `CREDENTIAL_REFUSED` | `None` |
| Sem resposta: DNS, conexão, timeout | `False` | `False` | `NETWORK_ERROR` | `None` |

No aceite, `message_id` traz o id que o FCM emitiu
(`projects/<projeto>/messages/<id>`); o Web Push não emite um, e ali ele
fica `None`. Quando nenhum provedor respondeu, o `error_code` é um valor de
`PushErrorCodeEnum`; fora isso, é a palavra do próprio provedor.

!!! tip "Token de aparelho nunca aparece em log"
    Um token de registro é credencial: quem tem, notifica aquele
    aparelho. Tudo que o resultado expõe — e tudo que o SDK loga — passa
    por `mask_push_token`, que guarda 12 caracteres de SHA-256. É o mesmo
    tratamento que `_mask_endpoint` já dava ao endpoint do Web Push.

### `skipped` não é `pruned`

Um serviço que configurou **só** Web Push e tem linhas de iOS no banco
não apaga essas linhas: o aparelho está vivo, o que falta é fiação. Elas
saem em `skipped`, e passam a ser entregues no dia em que o
`FCMTransport` for adicionado.

### Guardar o que aconteceu

O `PushFanoutResult` some no fim da chamada. Para responder "por que não
chegou?" na semana seguinte, monte o serviço com `delivery_log=` e cada aparelho
vira uma linha na tabela, mascarado, com o motivo. A receita está em
[Central de notificações](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/notifications.md#so-push-sem-a-central).

### Recortar o fan-out

```python
import asyncio
from typing import Any
from uuid import UUID

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.push import DeviceService, PushPayloadSchema, PushPlatformEnum

from src.api.dependencies.push import transports
from src.db.models import DeviceModel
from src.db.session import get_session


async def main() -> None:
    """Run this example."""
    async for session in get_session():
        repository: BaseRepository[Any] = BaseRepository(session, model=DeviceModel)
        service: DeviceService[Any] = DeviceService(repository, transports)
        await service.notify_user(
            UUID("2f1b0f1e-0f4a-4e35-9a5f-2c8a2f9a1234"),
            PushPayloadSchema(title="Só no navegador"),
            platforms=[PushPlatformEnum.WEB],
            exclude_tokens=["https://push.example/o-aparelho-que-causou-o-evento"],
        )


asyncio.run(main())
```

`exclude_tokens` é o caso de sincronização multi-aparelho: quem fez a
mudança não deve notificar a si mesmo. Aparelho excluído não é contatado
**nem podado**.

### Registro é idempotente por token

Registrar duas vezes o mesmo token, pela mesma conta, atualiza a linha e
renova `last_seen_at`, em vez de duplicar.

Token já registrado por **outra conta** não muda de dono: a linha fica
intacta e a resposta é a mesma de um registro novo (`201`,
`{"status": "registered"}`), para a rota não virar oráculo de "este token é
de alguém". Antes da v0.330.0, quem conhecesse o token tomava o aparelho de
outra conta. No celular compartilhado, o app chama `POST /unregister` no
logout, antes do próximo login registrar; sem isso, o aparelho continua com
a conta anterior.

Quando mover o aparelho entre contas for um caso real, ligue
explicitamente: `DeviceService.register(..., transfer_ownership=True)`, ou
`make_push_router(..., transfer_ownership=True)`.

### Configuração

```python
from tempest_fastapi_sdk.settings import BaseAppSettings
from tempest_fastapi_sdk.settings import PushSettings


class Settings(PushSettings, BaseAppSettings):
    """Settings de um serviço que notifica navegador e celular."""


settings = Settings()
print(settings.web_enabled, settings.mobile_enabled, settings.enabled)
```

`PushSettings` junta `WebPushSettings` e `FirebaseSettings` e acrescenta a
pergunta que nenhuma das metades responde: `enabled`, "dá para notificar
alguém?". As metades ficam legíveis em `web_enabled` / `mobile_enabled`.
Compondo os dois mixins na mão, cada canal responde pelo próprio nome:
`webpush_enabled` e `firebase_enabled`. Até a 0.352.0 os dois se chamavam
`enabled`, e o MRO escolhia em silêncio o do Web Push (#742).

## Testando

O contrato é um `Protocol`, então um transporte falso é uma classe com um
método:

```python
from tempest_fastapi_sdk.push import PushDevice, PushDeviceGoneError, PushPayloadSchema


class FakeTransport:
    """Aceita tudo, menos os tokens que você mandar renegar."""

    platforms: frozenset[str] = frozenset({"web", "ios", "android"})

    def __init__(self, gone: set[str]) -> None:
        """Guarda os tokens que devem ser renegados."""
        self.gone: set[str] = gone
        self.sent: list[str] = []

    async def send(self, device: PushDevice, payload: PushPayloadSchema) -> None:
        """Registra a entrega ou renega o aparelho."""
        if device.token in self.gone:
            raise PushDeviceGoneError("gone", masked_token=device.masked_token)
        self.sent.append(device.token)
```

A suíte do SDK vai além nos transportes de verdade: o teste do FCM
constrói a mensagem com as classes reais do `firebase_admin` e afirma que
o JSON serializado carrega `token`. Isso pega um detalhe medido — na
7.5.0 o `Message.token` está **deprecated** em favor de `fid`, mas os
dois são **campos de wire diferentes** (`{"token": ...}` vs
`{"fid": ...}`), e um token de registro do FCM pertence a `token`. Seguir
a depreciação ao pé da letra mandaria o campo errado.

## Push mobile desligado (`FIREBASE_ENABLED=false`)

Push não levanta: com `FIREBASE_ENABLED=false`, `settings.firebase_enabled` (e
`PushSettings.mobile_enabled`) responde `False`, então o wiring que já
consulta essa flag não monta `FCMTransport` e o `DeviceService` pula os
aparelhos mobile (eles aparecem em `PushFanoutResult.skipped`). Se o
transporte for montado mesmo assim sobre um
`FirebaseAuth(**settings.firebase_kwargs())`, ele não reivindica
plataforma nenhuma, loga um aviso ao ser construído, e o resultado é o
mesmo: o push mobile é descartado. Só uma chamada direta a
`FCMTransport.send` levanta `IntegrationDisabledException`. Veja
[Ligar e desligar integrações](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/system-checks.md#ligar-e-desligar-integracoes-deploy-por-partes).

## Recap

- Um `PushDispatcher` (`Protocol`), dois transportes: `WebPushTransport`
  e `FCMTransport`.
- Uma tabela (`BaseDeviceTokenModel`) e um serviço (`DeviceService`) para
  navegador e celular.
- Poda unificada: 404/410 e `UNREGISTERED`/`SenderIdMismatch` apagam a
  linha; qualquer outra falha mantém e tenta de novo. `InvalidArgument`
  do FCM só poda quando a resposta acusa o token, para um payload ruim não
  apagar a frota.
- Falha de um aparelho não aborta os outros; o `PushFanoutResult` diz
  quem entregou, quem foi podado, quem falhou e quem ficou sem
  transporte, com `message_id`, `error_code` e `status_code` por aparelho.
- Token nunca aparece em log nem em resposta — só o hash mascarado.
- `tempest_fastapi_sdk.webpush` continua igual; `push` é adição.

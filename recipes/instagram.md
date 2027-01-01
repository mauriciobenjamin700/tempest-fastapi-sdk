# Instagram

Publique foto, Reel, carrossel e Story numa conta profissional do Instagram. Não
precisa de extra.

!!! info "O cliente vem do `tempest-integrations`"
    O SDK reexporta o [`tempest-integrations`](https://mauriciobenjamin700.github.io/tempest-integrations/) e soma as settings e as
    exceções. Os limites de cada tipo de post e o fluxo passo a passo estão na
    [receita do pacote](https://mauriciobenjamin700.github.io/tempest-integrations/recipes/instagram/).

Antes de começar:

- A conta precisa ser **Business ou Creator**, e você precisa de um app na Meta
  com o produto Instagram.
- A mídia precisa estar numa **URL HTTPS pública**, porque é o Instagram que
  baixa o arquivo. Foto é JPEG. Arquivo em bucket privado vai com
  [URL assinada](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/storage-visibility.md).

## Configurar

```python
from tempest_fastapi_sdk.integrations.social.instagram import (
    InstagramClient,
    InstagramOAuthClient,
    instagram_http_client,
)
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvironmentSettings,
    InstagramSettings,
)


class AppSettings(EnvironmentSettings, InstagramSettings, BaseAppSettings):
    """Settings do serviço."""


def build_oauth(settings: AppSettings) -> InstagramOAuthClient:
    """Cria o cliente de login."""
    return InstagramOAuthClient(**settings.instagram_oauth_kwargs())


def build_client(settings: AppSettings, access_token: str) -> InstagramClient:
    """Cria o cliente que publica na conta dona do token."""
    http = instagram_http_client(**settings.instagram_http_kwargs(access_token))
    return InstagramClient(http, enabled=settings.INSTAGRAM_ENABLED)
```

| Variável | Padrão | Para quê |
| --- | --- | --- |
| `INSTAGRAM_CLIENT_ID`, `INSTAGRAM_CLIENT_SECRET` | vazio | credenciais do app. Obrigatórias em `ENV=production` |
| `INSTAGRAM_ENABLED` | `true` | com `false`, toda chamada levanta `IntegrationDisabledException` (`503`) |
| `INSTAGRAM_GRAPH_VERSION` | `v27.0` | versão da API |
| `INSTAGRAM_TIMEOUT` | `30.0` | segundos por requisição |

## Conectar a conta

```python
from tempest_fastapi_sdk.integrations.social.instagram import InstagramOAuthClient

REDIRECT: str = "https://app.example.com/api/instagram/callback"


def consent_url(oauth: InstagramOAuthClient, state: str) -> str:
    """Devolve a página onde a pessoa autoriza o app."""
    return oauth.authorization_url(redirect_uri=REDIRECT, state=state)


async def finish_login(oauth: InstagramOAuthClient, code: str) -> tuple[str, str]:
    """Troca o `code` da callback pelo id da conta e o token de 60 dias."""
    short = await oauth.exchange_code(code, redirect_uri=REDIRECT)
    token = await oauth.exchange_long_lived_token(short.access_token)
    profile = await oauth.get_profile(token.access_token)
    return profile.user_id, token.access_token
```

!!! warning "Três cuidados que ficam com o seu serviço"
    - **`state`**: gere um valor aleatório, guarde na sessão e compare na
      callback. Sem isso, um link forjado conecta a conta de outra pessoa.
    - **O token publica em nome da conta**: guarde cifrado e fora dos logs.
    - **O token dura 60 dias e não há refresh token**: renove com
      `refresh_long_lived_token` numa [tarefa periódica](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/queue-tasks.md),
      depois das primeiras 24 horas e antes de vencer.

## Publicar

```python
from tempest_fastapi_sdk.integrations.social.instagram import (
    InstagramCarouselItemSchema,
    InstagramPublisher,
)

CDN: str = "https://cdn.example.com"


async def publish_launch(client: InstagramPublisher, account: str) -> str:
    """Publica um post de cada tipo e devolve o id do primeiro."""
    post = await client.publish_image_post(
        account, f"{CDN}/photo.jpg", caption="Novidade", alt_text="Produto novo"
    )
    await client.publish_reel(account, f"{CDN}/reel.mp4", caption="Bastidores")
    await client.publish_carousel(
        account,
        [
            InstagramCarouselItemSchema(image_url=f"{CDN}/1.jpg", alt_text="Frente"),
            InstagramCarouselItemSchema(video_url=f"{CDN}/2.mp4"),
        ],
        caption="Frente e verso",
    )
    await client.publish_image_story(account, f"{CDN}/story.jpg")
    return post.media_id
```

`account` é o id que o login devolveu.

Cada `publish_*` espera o Instagram processar a mídia, **até 5 minutos**. Chame
de uma [tarefa em segundo plano](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/queue-tasks.md), não de uma rota.

## Tratar erros

Toda recusa é uma `InstagramApiException`, com texto em pt-BR e en-US no `default_message_catalog()`.

| Situação | Exceção | Sua API responde |
| --- | --- | --- |
| token inválido ou vencido | `InstagramUnauthorizedException` | `502` |
| falta permissão, conta restrita | `InstagramForbiddenException` | `502` |
| limite de chamadas ou de posts do dia | `InstagramRateLimitException` | `503` |
| arquivo recusado ou demorado | `InstagramMediaProcessingException` | `502` |
| outro motivo ou rede | `InstagramApiException` | `502` |

```python
from tempest_fastapi_sdk.exceptions import (
    InstagramMediaProcessingException,
    InstagramUnauthorizedException,
)
from tempest_fastapi_sdk.integrations.social.instagram import InstagramPublisher


async def publish_video(client: InstagramPublisher, account: str, url: str) -> str:
    """Publica um Reel e diz o que fazer quando não dá."""
    try:
        return (await client.publish_reel(account, url)).media_id
    except InstagramUnauthorizedException:
        return "peça para conectar a conta de novo"
    except InstagramMediaProcessingException as exc:
        if exc.reason == "processing_timeout":
            return f"retome o container {exc.container_id}"
        return f"arquivo recusado: {exc.reason}"
```

!!! warning "Resposta perdida não é falha"
    Num erro de rede ou `5xx` com `exc.container_id`, o post pode ter saído.
    Confira com `get_container_status` antes de repetir. Por isso a tarefa que
    publica não deve ter repetição automática.

## Testar

```python
import asyncio

from tempest_fastapi_sdk.testing.fakes import FakeInstagramClient


async def test_publishes_the_reel() -> None:
    """O dublê espera sem dormir e guarda o que foi publicado."""
    client = FakeInstagramClient(polls_until_ready=3)
    await client.publish_reel("17841400000000000", "https://cdn.example.com/r.mp4")
    assert len(client.published) == 1


if __name__ == "__main__":
    asyncio.run(test_publishes_the_reel())
```

`fail_next(...)` e `fail_processing_next()` simulam a recusa.

!!! note "Testado com respostas simuladas"
    Os testes usam as respostas que a documentação da Meta mostra para a v27.0,
    sem chamar o Instagram. Faça um post de teste na sua conta antes de ir para
    produção.

## Recap

- `InstagramSettings` traz as credenciais e o liga/desliga.
- Login em três chamadas; o token dura 60 dias e se renova.
- Um método por tipo de post, sempre em segundo plano.
- Resposta perdida: confira antes de repetir.
- [Referência completa](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/integrations-social-instagram.md).

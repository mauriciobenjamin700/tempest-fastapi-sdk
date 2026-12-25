---
description: "Use para rodar actors do Apify de forma assíncrona e fazer scraping de perfis e posts do Instagram; contém ApifyClient, ApifySettings, InstagramApifyScraper e FakeApifyClient."
---

# Apify (actors e scraping de Instagram)

Quando um serviço precisa executar actors do [Apify](https://apify.com/) — por
exemplo para validar perfis ou coletar posts públicos do Instagram — o caminho
cru em `httpx` costuma repetir quatro armadilhas: colocar o token na query
string (`?token=...`, vazando em logs e traces), interpolar `actor_id` sem
validar contra path traversal, engolir falhas HTTP retornando `[]` e repetir
o parser de URLs e handles do Instagram em cada serviço.

O SDK entrega o cliente assíncrono genérico `ApifyClient`, o mixin de settings
`ApifySettings`, a exceção tipada `ApifyRequestException`, o adapter
`InstagramApifyScraper` com helpers puros de username/URL e o dublê
`FakeApifyClient` para testes offline.

!!! info "O cliente vem do `tempest-integrations`"
    O núcleo mora no [`tempest-integrations`](https://mauriciobenjamin700.github.io/tempest-integrations/), que o SDK instala e
    reexporta. Fora do FastAPI, como em Django ou num script, importe de
    `tempest_integrations.scraping.apify`.

!!! info "Instalação"
    Nenhum extra novo. O cliente usa o `HTTPClient` do SDK sobre o `httpx`, que
    já vem instalado na base.

!!! note "Escopo da integração"
    Os formatos de entrada e saída dos actors do Instagram seguem a API REST v2
    do Apify (`/v2/acts/{actorId}/run-sync-get-dataset-items`) e foram
    validados offline com `httpx.MockTransport` — nenhuma chamada foi medida
    contra uma conta paga ao vivo.

## Configurar com `ApifySettings`

Use `ApifySettings` para ler token, URL base, timeout e o kill-switch do
ambiente, e conectá-los diretamente a `apify_http_client`.

```python
from tempest_fastapi_sdk.integrations.scraping.apify import (
    ApifyClient,
    apify_http_client,
)
from tempest_fastapi_sdk.settings import (
    ApifySettings,
    BaseAppSettings,
    EnvironmentSettings,
)


class Settings(EnvironmentSettings, ApifySettings, BaseAppSettings):
    """Configurações da aplicação com credenciais do Apify."""


def build_apify_client(settings: Settings) -> ApifyClient:
    """Constroi o cliente Apify autenticado por header Bearer."""
    http = apify_http_client(**settings.apify_http_kwargs())
    return ApifyClient(http)
```

| Variável | Padrão | Efeito |
| --- | --- | --- |
| `APIFY_ENABLED` | `true` | Kill-switch; `false` pula a checagem de produção e inclui `"apify"` em `disabled_integrations()` |
| `APIFY_API_TOKEN` | `""` | Token pessoal enviado em `Authorization: Bearer <token>` (nunca na query string) |
| `APIFY_BASE_URL` | `https://api.apify.com/v2` | URL base da API REST v2 |
| `APIFY_TIMEOUT` | `120.0` | Timeout por requisição em segundos (deve ser `> 0`) |

Com `ENV=production` e `APIFY_ENABLED=true`, deixar `APIFY_API_TOKEN` vazio
falha o boot na construção de `Settings`. Para subir o serviço antes de
provisionar a credencial, defina `APIFY_ENABLED=false`.

!!! tip "Timeout e retry em actors síncronos"
    Quando `retry_policy=None`, `apify_http_client` cria
    `RetryPolicy(retry_on_read_timeout=False)` para que um `ReadTimeout` não
    dispare o mesmo actor várias vezes.

## Rodar qualquer actor com `ApifyClient`

Use `ApifyClient.run_actor_sync_items` para chamar qualquer actor do Apify de
forma síncrona e receber os itens do dataset padrão como `list[dict[str, JsonValue]]`.

```python
from pydantic import JsonValue

from tempest_fastapi_sdk.exceptions import ApifyRequestException
from tempest_fastapi_sdk.integrations.scraping.apify import (
    ApifyClient,
    apify_http_client,
)


async def fetch_actor_items(
    api_token: str,
    actor_id: str,
    run_input: dict[str, JsonValue],
) -> list[dict[str, JsonValue]]:
    """Executa um actor do Apify e devolve os itens do dataset."""
    http = apify_http_client(api_token, timeout=90.0)
    async with ApifyClient(http) as client:
        try:
            return await client.run_actor_sync_items(actor_id, run_input)
        except ApifyRequestException as exc:
            raise exc
```

O `actor_id` aceita tanto a grafia `owner~actor` quanto `owner/actor` (que é
normalizada para `owner~actor` no caminho
`/acts/{actor_id}/run-sync-get-dataset-items`) ou um ID opaco. Entradas com
`..`, barras extras, espaços, `?` ou `#` levantam `ValueError` antes de
qualquer requisição HTTP.

Erros de transporte, status fora de `2xx`, JSON inválido ou resposta que não
seja uma lista de objetos nunca são engolidos: o cliente levanta
`ApifyRequestException` (HTTP `502`, código `APIFY_REQUEST_FAILED`, com
tradução `pt-BR` e `en-US` no catálogo padrão), preservando `upstream_status`,
`actor_id` e `upstream_detail`.

## Helpers puros de Instagram

Use `extract_instagram_username` e `instagram_profile_url` para normalizar
handles e URLs vindos de formulários, bios ou planilhas sem depender de rede.

```python
from tempest_fastapi_sdk.integrations.scraping.apify import (
    extract_instagram_username,
    instagram_profile_url,
)


def normalize_lead_instagram(raw_value: str) -> str | None:
    """Normaliza handle ou URL do Instagram para a URL canônica do perfil."""
    username: str | None = extract_instagram_username(raw_value)
    if username is None:
        return None
    return instagram_profile_url(username)
```

`extract_instagram_username` aceita URLs (`instagram.com/...`,
`instagr.am/...`), `@handle`, handle puro ou texto com URL embutida, converte
para minúsculas e recusa rotas genéricas do Instagram (`p`, `reel`, `reels`,
`stories`, `explore`, `accounts`, `direct`, `tv`, `about`, `legal`, `privacy`,
`terms`, `oauth`, `api`, `graphql`, entre outras), e-mails, domínios de
terceiros (`xinstagram.com/...` dentro de texto inclusive) e caracteres
inválidos. O texto é varrido em tempo linear no tamanho — até a 1.6.1 uma
sequência longa de caracteres de hostname deixava a varredura quadrática
(32 000 caracteres levavam segundos) —, mas continua sendo CPU síncrona:
limite o tamanho do campo da requisição que a alimenta.

## Coletar posts e validar perfis com `InstagramApifyScraper`

Use `InstagramApifyScraper` para transformar as respostas dos actors
`apify~instagram-scraper` e `apify~instagram-profile-scraper` nos schemas
tipados `InstagramPostSchema` e `InstagramProfileSchema`.

```python
from tempest_fastapi_sdk.integrations.scraping.apify import (
    ApifyClient,
    InstagramApifyScraper,
    InstagramPostSchema,
    InstagramProfileSchema,
    apify_http_client,
)


async def inspect_instagram_account(
    api_token: str,
    handle: str,
) -> tuple[InstagramProfileSchema, list[InstagramPostSchema]]:
    """Valida o perfil e coleta os 12 posts mais recentes via Apify."""
    http = apify_http_client(api_token)
    async with ApifyClient(http) as client:
        scraper = InstagramApifyScraper(client)
        profile: InstagramProfileSchema = await scraper.validate_profile(handle)
        if not profile.exists or profile.is_private:
            return profile, []
        posts: list[InstagramPostSchema] = await scraper.scrape_profile_posts(
            profile.username,
            max_posts=12,
        )
        return profile, posts
```

- `scrape_profile_posts` envia `directUrls`, `resultsType="posts"` e
  `resultsLimit=max_posts`, normaliza campos camelCase/snake_case, converte
  timestamps ISO-8601 ou Unix para UTC e trata contagens negativas (como `-1`
  quando curtidas estão ocultas) como `None`. Quando não há posts, devolve
  `[]`.
- `validate_profile` envia `{"usernames": [username]}`, devolve `exists=False`
  quando o dataset vem vazio ou traz apenas um item de erro (`errors` preenchido)
  e preserva `is_private`, `followers_count` e `posts_count`.
- Você pode trocar os actors via `post_actor_id=` e `profile_actor_id=` no
  construtor.

## Testar sem rede com `FakeApifyClient`

Use `FakeApifyClient` (disponível em `tempest_fastapi_sdk.testing.fakes` e em
`tempest_fastapi_sdk.testing`) para enfileirar respostas por actor, simular
falhas e inspecionar as chamadas registradas.

```python
from tempest_fastapi_sdk.exceptions import ApifyRequestException
from tempest_fastapi_sdk.integrations.scraping.apify import (
    DEFAULT_INSTAGRAM_POST_ACTOR_ID,
    DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID,
    InstagramApifyScraper,
)
from tempest_fastapi_sdk.testing.fakes import FakeApifyClient


async def run_offline_check() -> int:
    """Exercita InstagramApifyScraper sem credencial nem rede."""
    fake = FakeApifyClient()
    fake.set_actor_items(
        DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID,
        [
            {
                "username": "padaria.central",
                "private": False,
                "followersCount": 2400,
                "postsCount": 55,
            }
        ],
    )
    fake.enqueue_items(
        [
            {
                "id": "1001",
                "shortCode": "CxYz111",
                "caption": "Fornada das 16h",
                "displayUrl": "https://cdn.example.com/1.jpg",
                "timestamp": "2026-05-10T16:00:00Z",
                "likesCount": 90,
                "commentsCount": 8,
            }
        ],
        actor_id=DEFAULT_INSTAGRAM_POST_ACTOR_ID,
    )

    scraper = InstagramApifyScraper(fake)
    profile = await scraper.validate_profile("@Padaria.Central")
    posts = await scraper.scrape_profile_posts(profile.username, max_posts=5)

    fake.fail_next(
        ApifyRequestException(
            upstream_status=429,
            actor_id=DEFAULT_INSTAGRAM_POST_ACTOR_ID,
            detail="rate-limit",
        )
    )
    return len(posts)
```

Consulte todos os símbolos na
[referência de `integrations.scraping.apify`](../reference/integrations-payments/integrations-scraping-apify.md).

## Recap

- `ApifySettings` modela `APIFY_ENABLED`, `APIFY_API_TOKEN`, `APIFY_BASE_URL` e
  `APIFY_TIMEOUT`, com validação em `ENV=production` e `apify_http_kwargs()`.
- `apify_http_client` autentica sempre via `Authorization: Bearer` e nunca na
  query string.
- `ApifyClient.run_actor_sync_items` bloqueia path traversal no `actor_id` e
  levanta `ApifyRequestException` (`502`, `APIFY_REQUEST_FAILED`) em falhas de
  HTTP, transporte ou payload.
- `extract_instagram_username`, `instagram_profile_url` e
  `InstagramApifyScraper` normalizam perfis e posts do Instagram em schemas
  Pydantic.
- `FakeApifyClient` substitui `ApifyClient` em testes offline com respostas
  enfileiradas, erros configuráveis e registro de chamadas.

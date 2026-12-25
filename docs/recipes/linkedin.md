---
description: "Use para automatizar publicações no LinkedIn: OAuth 2.0 com escopos pessoais vs organização, Posts API, upload de imagens, erros tipados e FakeLinkedInClient."
---

# LinkedIn (OAuth e Posts API)

Use `tempest_fastapi_sdk.integrations.social.linkedin` para autenticar contas
por OAuth 2.0, publicar posts de texto, artigo ou imagem na Posts API
versionada do LinkedIn (`/rest/posts` e `/rest/images`), apagar posts e testar
todo o fluxo offline com `FakeLinkedInClient`.

Nada exige extra: a integração usa apenas `httpx`, que já vem na instalação
base do SDK.

!!! info "O cliente vem do `tempest-integrations`"
    O núcleo mora no [`tempest-integrations`](https://mauriciobenjamin700.github.io/tempest-integrations/), que o SDK instala e
    reexporta. Fora do FastAPI, como em Django ou num script, importe de
    `tempest_integrations.social.linkedin`.

!!! info "Escopo do que foi verificado"
    O formato das rotas, headers (`LinkedIn-Version`,
    `X-Restli-Protocol-Version: 2.0.0`, `x-restli-id`), escopos OAuth e
    payloads de `/rest/posts`, `/rest/images?action=initializeUpload`,
    `/oauth/v2/accessToken` e `/v2/userinfo` seguem a documentação oficial da
    LinkedIn Marketing / Community Management API. Todo o comportamento do
    cliente neste SDK foi verificado **offline** com `httpx.MockTransport` —
    nenhuma chamada foi executada contra uma conta real do LinkedIn.

## 1. Configuração com `LinkedInSettings`

Use `LinkedInSettings` para carregar as credenciais OAuth, fixar o header
`LinkedIn-Version` (`YYYYMM`) e ligar o kill-switch `LINKEDIN_ENABLED` junto
com `EnvironmentSettings`.

```python
from tempest_fastapi_sdk.integrations.social.linkedin import (
    LinkedInClient,
    LinkedInOAuthClient,
    linkedin_http_client,
)
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvironmentSettings,
    LinkedInSettings,
)


class AppSettings(EnvironmentSettings, LinkedInSettings, BaseAppSettings):
    """Settings da aplicação com guarda de produção para o LinkedIn."""


def build_oauth_client(settings: AppSettings) -> LinkedInOAuthClient:
    """Constroi o cliente OAuth a partir das variáveis de ambiente."""
    return LinkedInOAuthClient(**settings.linkedin_oauth_kwargs())


def build_posts_client(
    settings: AppSettings,
    access_token: str,
) -> LinkedInClient:
    """Constroi um cliente da Posts API para o token OAuth de um usuário."""
    http = linkedin_http_client(**settings.linkedin_http_kwargs(access_token))
    return LinkedInClient(http, enabled=settings.LINKEDIN_ENABLED)
```

O que o mixin garante:

- `LINKEDIN_API_VERSION` (default `"202505"`) é validado no boot no formato
  `YYYYMM` com mês entre `01` e `12`.
- Em `ENV=production`, `production_violations()` recusa `LINKEDIN_CLIENT_ID` ou
  `LINKEDIN_CLIENT_SECRET` vazios enquanto `LINKEDIN_ENABLED=True`.
- Com `LINKEDIN_ENABLED=False`, a guarda de produção é pulada,
  `disabled_integrations()` inclui `"linkedin"` e qualquer operação nos
  clientes levanta `IntegrationDisabledException("linkedin")` (`503`).

## 2. OAuth 2.0: escopos pessoais vs. organização

Use `LinkedInOAuthClient` para gerar a URL de consentimento, trocar o `code`
por token e ler `/v2/userinfo` para descobrir o `person_urn`
(`urn:li:person:<sub>`) do autor.

Por padrão, `authorization_url` pede apenas `LINKEDIN_PERSONAL_SCOPES`
(`openid`, `profile`, `w_member_social`) e **nunca** mistura escopos de
organização — assim aplicativos sem aprovação da Community Management API não
falham na tela de consentimento. Para páginas de empresa, passe
`LINKEDIN_ORGANIZATION_SCOPES` explicitamente.

```python
import asyncio

from tempest_fastapi_sdk.integrations.social.linkedin import (
    LINKEDIN_ORGANIZATION_SCOPES,
    LinkedInOAuthClient,
)


async def run_oauth_flow(code: str) -> str:
    """Gera URLs de consentimento, troca o code e devolve o person_urn."""
    redirect_uri: str = "https://app.example.com/auth/linkedin/callback"
    async with LinkedInOAuthClient(
        client_id="app-client-id",
        client_secret="app-client-secret",
    ) as oauth:
        personal_url: str = oauth.authorization_url(
            redirect_uri=redirect_uri,
            state="csrf-state-1",
        )
        org_url: str = oauth.authorization_url(
            redirect_uri=redirect_uri,
            state="csrf-state-2",
            scopes=LINKEDIN_ORGANIZATION_SCOPES,
        )
        _ = (personal_url, org_url)

        token = await oauth.exchange_code(code, redirect_uri=redirect_uri)
        userinfo = await oauth.get_userinfo(token.access_token)
        return userinfo.person_urn


if __name__ == "__main__":
    print(asyncio.run(run_oauth_flow("demo-code")))
```

## 3. Publicar texto, artigo e imagem na Posts API

Use `linkedin_http_client` + `LinkedInClient` para publicar posts em perfil
pessoal (`urn:li:person:...`) ou página de organização
(`urn:li:organization:...`).

Cada requisição gerada por `linkedin_http_client` carrega:

- `Authorization: Bearer <access_token>`
- `LinkedIn-Version: <YYYYMM>`
- `X-Restli-Protocol-Version: 2.0.0`
- `Content-Type: application/json`

O LinkedIn responde `201 Created` sem corpo e devolve o URN do post no header
`x-restli-id`, que `publish_post` lê para preencher
`LinkedInPostResultSchema.post_urn`.

```python
import asyncio

from tempest_fastapi_sdk.integrations.social.linkedin import (
    LinkedInArticleContentSchema,
    LinkedInClient,
    LinkedInLifecycleStateEnum,
    LinkedInVisibilityEnum,
    linkedin_http_client,
)


async def publish_examples(access_token: str, author_urn: str) -> None:
    """Publica um post de artigo e um post com imagem no LinkedIn."""
    http = linkedin_http_client(access_token, api_version="202505")
    async with LinkedInClient(http) as client:
        article_post = await client.publish_post(
            author_urn,
            "Notas de lançamento da nova versão.",
            visibility=LinkedInVisibilityEnum.PUBLIC,
            lifecycle_state=LinkedInLifecycleStateEnum.PUBLISHED,
            article=LinkedInArticleContentSchema(
                source="https://example.com/blog/release",
                title="Notas de lançamento",
                description="Resumo técnico das mudanças.",
            ),
        )
        print(article_post.post_urn)

        image_urn: str = await client.upload_image(
            author_urn,
            b"\x89PNG\r\n\x1a\nexample-bytes",
            content_type="image/png",
        )
        media_post = await client.publish_post(
            author_urn,
            "Arquitetura atualizada.",
            media_urn=image_urn,
            alt_text="Diagrama da arquitetura",
        )
        print(media_post.post_urn)

        await client.delete_post(media_post.post_urn)


if __name__ == "__main__":
    asyncio.run(publish_examples("access-token", "urn:li:person:abc123"))
```

Detalhes do fluxo:

- `upload_image` executa os dois passos da Images API: primeiro
  `POST /rest/images?action=initializeUpload` com o `owner_urn`, depois `PUT`
  binário dos bytes para o `uploadUrl` retornado, devolvendo o
  `urn:li:image:...` pronto para `publish_post(..., media_urn=...)`.
- `article` e `media_urn` são mutuamente exclusivos na Posts API; passar ambos
  juntos ou passar `alt_text` sem `media_urn` falha localmente com `ValueError`
  antes de qualquer requisição HTTP.
- `delete_post` aplica percent-encoding no URN (`:` vira `%3A`), enviando
  `DELETE /rest/posts/urn%3Ali%3Ashare%3A...` como exige o protocolo Rest.li 2.0.

## 4. Tratamento de erros tipados

Use a hierarquia `LinkedInApiException` para diferenciar token expirado,
permissão ausente e rate limit sem inspecionar strings cruas do `httpx`.

| Status HTTP do LinkedIn | Exceção | `code` | `status_code` na sua API |
| --- | --- | --- | --- |
| `401` | `LinkedInUnauthorizedException` | `LINKEDIN_UNAUTHORIZED` | `502` |
| `403` | `LinkedInForbiddenException` | `LINKEDIN_FORBIDDEN` | `502` |
| `429` | `LinkedInRateLimitException` | `LINKEDIN_RATE_LIMITED` | `503` |
| Outros / erro de rede | `LinkedInApiException` | `LINKEDIN_API_ERROR` | `502` |

Todas as subclasses herdam de `LinkedInApiException` e trazem traduções em
`pt-BR` e `en-US` no catálogo padrão de exceções. Em respostas `429` com header
numérico `Retry-After`, o valor fica disponível em `exc.retry_after`.

O `linkedin_http_client` manda cada requisição **uma vez**: um `POST /rest/posts`
cuja resposta se perde pode já ter publicado, e repetir publicaria de novo. Com
`exc.details["reason"] == "network_error"`, confira no LinkedIn antes de tentar
outra vez. Para repetir mesmo assim, passe `retry_policy=`.

```python
from tempest_fastapi_sdk.exceptions import (
    LinkedInApiException,
    LinkedInForbiddenException,
    LinkedInRateLimitException,
    LinkedInUnauthorizedException,
)
from tempest_fastapi_sdk.integrations.social.linkedin import LinkedInClient


async def publish_safely(
    client: LinkedInClient,
    author_urn: str,
    text: str,
) -> str | None:
    """Publica e classifica os erros mais comuns da API do LinkedIn."""
    try:
        result = await client.publish_post(author_urn, text)
        return result.post_urn
    except LinkedInUnauthorizedException:
        return None
    except LinkedInForbiddenException:
        raise
    except LinkedInRateLimitException as exc:
        _ = exc.retry_after
        return None
    except LinkedInApiException:
        raise
```

## 5. Testar offline com `FakeLinkedInClient`

Use `FakeLinkedInClient` nos testes de serviço para gravar posts publicados,
imagens enviadas e posts removidos em memória, mantendo a mesma validação de
URN e injetando falhas com `fail_next`.

```python
import asyncio

from tempest_fastapi_sdk.exceptions import LinkedInRateLimitException
from tempest_fastapi_sdk.testing.fakes import FakeLinkedInClient


async def test_publishing_service() -> None:
    """Exercita upload, publicação, exclusão e falha de rate limit em memória."""
    async with FakeLinkedInClient() as fake:
        image_urn: str = await fake.upload_image(
            "urn:li:organization:42",
            b"jpeg-bytes",
            content_type="image/jpeg",
        )
        result = await fake.publish_post(
            "urn:li:organization:42",
            "Novo recurso no ar.",
            media_urn=image_urn,
            alt_text="Banner do lançamento",
        )
        await fake.delete_post(result.post_urn)

        assert len(fake.uploaded_images) == 1
        assert len(fake.published_posts) == 1
        assert fake.deleted_posts == [result.post_urn]

        fake.fail_next(LinkedInRateLimitException(retry_after=60.0))
        try:
            await fake.publish_post("urn:li:organization:42", "Segundo post")
        except LinkedInRateLimitException as exc:
            assert exc.retry_after == 60.0


if __name__ == "__main__":
    asyncio.run(test_publishing_service())
```

## Recap

- `LinkedInSettings` valida `LINKEDIN_API_VERSION` (`YYYYMM`), protege o boot
  em produção e oferece `linkedin_oauth_kwargs()` e `linkedin_http_kwargs(token)`.
- `LinkedInOAuthClient` mantém `LINKEDIN_PERSONAL_SCOPES` separado de
  `LINKEDIN_ORGANIZATION_SCOPES` e expõe `userinfo.person_urn`.
- `LinkedInClient` envia os headers obrigatórios via `linkedin_http_client`,
  lê `x-restli-id` em `publish_post`, executa upload de imagem em dois passos
  em `upload_image` e aplica percent-encoding no URN em `delete_post`.
- Erros `401`, `403`, `429` e demais falhas sobem na hierarquia
  `LinkedInApiException`, e `FakeLinkedInClient` permite testar tudo sem rede.
- Superfície completa na referência:
  [`tempest_fastapi_sdk.integrations.social.linkedin`](../reference/integrations-payments/integrations-social-linkedin.md).

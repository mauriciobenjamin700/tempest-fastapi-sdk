---
description: "Use para gravar backups em pastas do Google Drive de uma conta Gmail pessoal via OAuth 2.0 (`OAuthRefreshTokenProvider` e `make_google_drive_connect_router`)."
---

# Backup no Google Drive com conta Gmail

Seu serviço precisa guardar backups (por exemplo, `<máquina>/<alvo>/<data>.tar.gz`)
no Google Drive de uma conta **Gmail pessoal**. A receita de
[Google Drive (uploads)](google-drive.md) usa *service account*, que não serve
aqui: segundo a [documentação de erros da API do Drive](https://developers.google.com/workspace/drive/api/guides/handle-errors)
e a [documentação de Drives compartilhados](https://developers.google.com/workspace/drive/api/guides/about-shareddrives),
contas de serviço não têm cota própria nem podem ser donas de arquivos no Meu
Drive, e dependem de um Shared Drive (recurso de Google Workspace). Numa conta
Gmail pessoal, então, a expectativa é o envio falhar por falta de cota — isso
vem da documentação do Google e **não foi medido** neste repositório.

O caminho para Gmail é **OAuth 2.0 de usuário**: o dono da conta autoriza uma
única vez, o seu serviço guarda o *refresh token* cifrado onde preferir, e o
`OAuthRefreshTokenProvider` renova o *access token* automaticamente.

```bash
uv add "tempest-fastapi-sdk[upload,google-drive]>=1.4.0"
```

## O que esta receita usa

| Peça | O que resolve |
| --- | --- |
| `OAuthRefreshTokenProvider` | Troca o *refresh token* por *access token*, cacheia com margem de renovação e serializa chamadas concorrentes |
| `GoogleDriveAuthRevokedException` | Captura `invalid_grant` (token revogado ou expirado) com `status_code = 502` e `code = "GOOGLE_DRIVE_AUTH_REVOKED"` |
| `build_google_drive_authorize_url` | Monta a URL com `access_type=offline`, `prompt=consent` e escopo padrão `drive.file` |
| `exchange_google_drive_code` | Troca o `code` do callback por `OAuthTokens` com suporte a PKCE (`code_verifier`) e redação de erros |
| `make_google_drive_connect_router` | Router opcional `GET /connect` → Google → `GET /callback` com validação de `state` e PKCE |
| `create_folder`, `find_folder`, `ensure_folder_path`, `list_children`, `upload(..., parent_id=...)` | Cria e percorre pastas de backup no `GoogleDriveClient` |

## Passo 1 — Configure o projeto no Google Cloud

1. Abra o [Google Cloud Console](https://console.cloud.google.com/), crie ou
   escolha um projeto e anote o **ID do projeto**.
2. Em **APIs e serviços → Biblioteca**, procure **Google Drive API** e clique
   em **Ativar**.
3. Configure a **tela de consentimento OAuth** seguindo o guia oficial
   [Configurar a tela de consentimento OAuth](https://developers.google.com/workspace/guides/configure-oauth-consent):
   - Escolha tipo de usuário **Externo** (necessário para contas `@gmail.com`).
   - Preencha nome do app, e-mail de suporte e contato do desenvolvedor.
   - Adicione o escopo mínimo `https://www.googleapis.com/auth/drive.file`, que
     limita o acesso aos arquivos criados ou abertos pelo próprio app conforme o
     guia [Escopos específicos da API do Drive](https://developers.google.com/workspace/drive/api/guides/api-specific-auth).
4. Em **APIs e serviços → Credenciais → Criar credenciais → ID do cliente
   OAuth**:
   - Escolha **Aplicativo da Web**.
   - Em **URIs de redirecionamento autorizados**, cadastre a URL exata do seu
     callback, por exemplo `https://painel.exemplo.com/api/drive/callback` (ou
     `http://127.0.0.1:8000/api/drive/callback` em desenvolvimento local).
   - Copie o **Client ID** e o **Client Secret**.

!!! warning "Publique o app para o refresh token não expirar em 7 dias"
    A [documentação oficial do Google OAuth 2.0](https://developers.google.com/identity/protocols/oauth2)
    descreve que projetos com status de publicação **Testing** emitem *refresh
    tokens* que expiram em **7 dias**. Para um servidor de backups contínuo,
    altere o status da tela de consentimento para **In production** (publicar o
    app). Esta regra vem da documentação do Google e **não foi medida** contra
    uma conta real neste repositório.


## Passo 2 — Exponha o fluxo de conexão (`GET /connect` e `GET /callback`)

O SDK **não persiste** o *refresh token*. O router opcional
`make_google_drive_connect_router` cuida do `state` CSRF (em cookie `HttpOnly`
comparado em tempo constante), do PKCE `S256` (`code_challenge` /
`code_verifier`) e dos parâmetros `access_type=offline` e `prompt=consent`
descritos no [guia OAuth 2.0 para servidor Web](https://developers.google.com/identity/protocols/oauth2/web-server).
Quando o Google devolve os tokens, ele chama o seu callback `on_tokens(tokens)`
para que o serviço grave `tokens.refresh_token` cifrado.

```python
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api.oauth import OAuthTokens
from tempest_fastapi_sdk.integrations.storage.google_drive import (
    make_google_drive_connect_router,
)

app: FastAPI = FastAPI()
register_exception_handlers(app)


async def save_drive_tokens(tokens: OAuthTokens) -> None:
    """Persista tokens.refresh_token cifrado no cofre ou banco do seu serviço."""
    if tokens.refresh_token is None:
        raise RuntimeError("Refresh token ausente na resposta do Google.")
    print("Drive conectado; escopo concedido:", tokens.scope)


drive_connect_router = make_google_drive_connect_router(
    client_id="SEU_CLIENT_ID.apps.googleusercontent.com",
    client_secret="SEU_CLIENT_SECRET",
    redirect_uri="https://painel.exemplo.com/api/drive/callback",
    on_tokens=save_drive_tokens,
    prefix="/api/drive",
)
app.include_router(drive_connect_router)
```

Pedaço por pedaço:

- **Escopo padrão `drive.file`:** o router pede apenas
  `https://www.googleapis.com/auth/drive.file`. Para pedir um escopo maior,
  passe `scopes=(DRIVE_SCOPE,)` explicitamente.
- **Proteja a rota no serviço:** monte o router atrás da autenticação de
  administrador do seu app (`app.include_router(..., dependencies=[...])`).
- **Nenhum token na resposta HTTP:** sem `success_redirect_url`, `GET /callback`
  responde `{"connected": true, "scope": "..."}`. Com `success_redirect_url`,
  redireciona com `303`.
- **Desenvolvimento local em HTTP:** `cookie_secure` é `True` por padrão; só
  passe `cookie_secure=False` em `http://127.0.0.1` durante o teste local.
- **Reautorização sem `refresh_token`:** se o Google não devolver
  `refresh_token`, o router recusa com `GoogleDriveException`
  (`reason="missing_refresh_token"`). Revogue o acesso anterior do app na conta
  Google e conecte novamente.

??? tip "Montar a URL e trocar o `code` sem o router"
    Se o seu serviço já tem rotas próprias de callback, use os helpers direto:

    ```python
    import httpx

    from tempest_fastapi_sdk.api.oauth import OAuthTokens, generate_oauth_state
    from tempest_fastapi_sdk.integrations.storage.google_drive import (
        build_google_drive_authorize_url,
        exchange_google_drive_code,
        generate_pkce_pair,
    )


    def start_connect() -> tuple[str, str, str]:
        """Retorna (url, state, code_verifier) para iniciar o consentimento."""
        state: str = generate_oauth_state()
        pkce = generate_pkce_pair()
        url: str = build_google_drive_authorize_url(
            client_id="SEU_CLIENT_ID.apps.googleusercontent.com",
            redirect_uri="https://painel.exemplo.com/api/drive/callback",
            state=state,
            code_challenge=pkce.challenge,
        )
        return url, state, pkce.verifier


    async def finish_connect(code: str, code_verifier: str) -> OAuthTokens:
        """Troca o code pelo pacote OAuthTokens com verificação PKCE."""
        async with httpx.AsyncClient(timeout=30.0) as http:
            return await exchange_google_drive_code(
                code=code,
                client_id="SEU_CLIENT_ID.apps.googleusercontent.com",
                client_secret="SEU_CLIENT_SECRET",
                redirect_uri="https://painel.exemplo.com/api/drive/callback",
                http_client=http,
                code_verifier=code_verifier,
            )
    ```

## Passo 3 — Configure as settings

`GoogleDriveSettings` aceita os dois modos sem renomear nenhuma variável
existente. O padrão continua `"service_account"`.

| Variável | O que é |
| --- | --- |
| `GOOGLE_DRIVE_AUTH` | `"service_account"` (padrão) ou `"oauth"` |
| `GOOGLE_DRIVE_OAUTH_CLIENT_ID` | Client ID do aplicativo Web no Google Cloud |
| `GOOGLE_DRIVE_OAUTH_CLIENT_SECRET` | Client Secret (`SecretStr`, mascarado em `repr` e `model_dump`) |
| `GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN` | Refresh token obtido no Passo 2 (`SecretStr`) |
| `GOOGLE_DRIVE_FOLDER_ID` | ID de uma pasta raiz **criada pelo próprio app** (veja o aviso abaixo) |

```bash
GOOGLE_DRIVE_AUTH=oauth
GOOGLE_DRIVE_OAUTH_CLIENT_ID=1234567890-abc.apps.googleusercontent.com
GOOGLE_DRIVE_OAUTH_CLIENT_SECRET=GOCSPX-...
GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN=1//0g...
GOOGLE_DRIVE_FOLDER_ID=1AbCdEfGhIjKlMnOp
```

!!! warning "Com `drive.file`, a raiz de backups precisa ser criada pelo app"
    O escopo `drive.file` dá acesso **por arquivo**: só ao que o próprio app
    criou ou abriu, segundo a
    [documentação de escopos do Drive](https://developers.google.com/workspace/drive/api/guides/api-specific-auth).
    Uma pasta criada à mão no Drive, então, não deve ficar visível ao app, e
    listar ou gravar nela deve falhar — expectativa tirada da doc, **não
    medida** neste repositório. Crie a raiz pelo app: `ensure_folder_path`
    sem `root_id` cria a pasta na raiz do Meu Drive, e o `id` que ela devolve é
    o que vai em `GOOGLE_DRIVE_FOLDER_ID`. Para usar uma pasta que já existe,
    peça o escopo maior `https://www.googleapis.com/auth/drive` por parâmetro
    explícito (`scopes=`).

## Passo 4 — Grave backups em pastas (`<máquina>/<alvo>/<arquivo>`)

Use `ensure_folder_path` para garantir a hierarquia de pastas de forma
idempotente (a segunda chamada não faz nenhum `POST` de criação) e passe
`parent_id=` no `upload` do `GoogleDriveClient`. Os detalhes de criação e
busca seguem os guias oficiais de
[criação de pastas](https://developers.google.com/workspace/drive/api/guides/folder),
[termos de busca](https://developers.google.com/workspace/drive/api/guides/ref-search-terms)
e a [referência `files`](https://developers.google.com/workspace/drive/api/reference/rest/v3/files).

```python
import asyncio
from collections.abc import AsyncIterator

import httpx

from tempest_fastapi_sdk.exceptions import GoogleDriveAuthRevokedException
from tempest_fastapi_sdk.integrations.storage.google_drive import (
    GoogleDriveClient,
    GoogleDriveFile,
    GoogleDriveUploadStorage,
    OAuthRefreshTokenProvider,
)
from tempest_fastapi_sdk.settings import GoogleDriveSettings


async def backup_stream() -> AsyncIterator[bytes]:
    """Produz os bytes do arquivo de backup."""
    yield b"backup-payload"


async def upload_backup(
    settings: GoogleDriveSettings,
    machine: str,
    target: str,
    filename: str,
) -> GoogleDriveFile:
    """Garante tempest-backups/<máquina>/<alvo>, criadas pelo app, e envia o arquivo."""
    async with httpx.AsyncClient(timeout=60.0) as http:
        provider = OAuthRefreshTokenProvider(
            client_id=settings.GOOGLE_DRIVE_OAUTH_CLIENT_ID,
            client_secret=settings.GOOGLE_DRIVE_OAUTH_CLIENT_SECRET.get_secret_value(),
            refresh_token=settings.GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN.get_secret_value(),
            http_client=http,
        )
        client = GoogleDriveClient(token_provider=provider, http_client=http)
        folder: GoogleDriveFile = await client.ensure_folder_path(
            ["tempest-backups", machine, target],
        )
        return await client.upload(
            backup_stream(),
            metadata={"name": filename},
            content_type="application/gzip",
            parent_id=folder.id,
        )


async def upload_with_settings_factory(settings: GoogleDriveSettings) -> None:
    """Alternativa para usar o backend compatível com UploadUtils."""
    storage: GoogleDriveUploadStorage = GoogleDriveUploadStorage.from_settings(settings)
    try:
        children: list[GoogleDriveFile] = await storage.client.list_children(
            settings.GOOGLE_DRIVE_FOLDER_ID
        )
        print("itens na raiz:", len(children))
    except GoogleDriveAuthRevokedException:
        print("Autorização expirada ou revogada: reconecte o Drive.")
    finally:
        await storage.aclose()


async def main() -> None:
    """Exemplo de execução."""
    settings = GoogleDriveSettings()
    uploaded = await upload_backup(settings, "srv-01", "postgres", "2026-12-20.tar.gz")
    print("backup salvo:", uploaded.id, uploaded.web_view_link)


if __name__ == "__main__":
    asyncio.run(main())
```

Quando o *refresh token* é revogado ou expira (`invalid_grant`), o provider
levanta `GoogleDriveAuthRevokedException` (`502`,
`code="GOOGLE_DRIVE_AUTH_REVOKED"`), subclasse de `GoogleDriveException`, com
mensagem acionável pedindo para reconectar o Drive. Nenhum valor de
`client_secret`, `refresh_token` ou `access_token` aparece em `repr`, log ou
mensagem de erro.

## Roteiro manual contra o Google real

Os testes automatizados deste repositório usam `httpx.MockTransport`, sem rede.
O roteiro abaixo **não foi executado** contra o Google real neste repositório;
use-o ao homologar uma conta Gmail real:

1. No Google Cloud Console, ative a **Google Drive API**, configure a tela de
   consentimento como **Externo** com escopo `drive.file`, publique o app
   (**In production**) e crie um cliente OAuth **Aplicativo da Web** com URI de
   redirecionamento `http://127.0.0.1:8000/api/drive/callback`.
2. Suba um app FastAPI local com `make_google_drive_connect_router(..., cookie_secure=False)`
   e um callback `on_tokens` que salve o `refresh_token` no seu ambiente local.
3. Acesse `http://127.0.0.1:8000/api/drive/connect`, autorize com a conta Gmail
   e confirme que `on_tokens` recebeu um `refresh_token` não vazio.
4. Preencha `GOOGLE_DRIVE_AUTH=oauth` com as demais variáveis e crie a raiz
   pelo app: `ensure_folder_path(["teste-backups"])`; o `id` devolvido vai em
   `GOOGLE_DRIVE_FOLDER_ID`. Confira também que uma pasta criada à mão no Drive
   não aparece para o app (o aviso do Passo 3).
5. Chame `ensure_folder_path(["teste-backups", "teste-maquina", "teste-alvo"])`
   duas vezes seguidas e confirme no Drive que existe apenas uma árvore de pastas.
6. Envie um arquivo pequeno com `upload(..., parent_id=folder.id)` e confira com
   `list_children(folder.id)` que ele aparece dentro da subpasta correta.
7. Opcional: revogue o acesso do app em `https://myaccount.google.com/permissions`
   e rode uma chamada nova com um `OAuthRefreshTokenProvider` novo para confirmar
   que `invalid_grant` levanta `GoogleDriveAuthRevokedException`.

## Recap

- Segundo a doc do Google, service account não tem cota no Meu Drive de contas
  Gmail pessoais; use OAuth 2.0 de usuário (`GOOGLE_DRIVE_AUTH=oauth`).
- Com `drive.file`, crie a raiz de backups pelo próprio app.
- Publique o app (**In production**) na tela de consentimento para evitar a
  expiração de 7 dias dos *refresh tokens* em modo *Testing*.
- O escopo padrão é `https://www.googleapis.com/auth/drive.file`; escopo maior
  só por parâmetro explícito.
- `make_google_drive_connect_router` entrega os tokens ao callback `on_tokens`
  com validação de `state` e PKCE; o SDK não persiste o token.
- `ensure_folder_path` é idempotente e `upload(..., parent_id=...)` grava direto
  na subpasta criada.
- `invalid_grant` vira `GoogleDriveAuthRevokedException` (`502`,
  `code="GOOGLE_DRIVE_AUTH_REVOKED"`).

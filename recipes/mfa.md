# MFA / 2FA com TOTP (Authenticator)

Desde **v0.35.0** o fluxo de auth bundled suporta **autenticação de dois fatores** com apps Authenticator (Google Authenticator, 1Password, Authy, etc.) seguindo o padrão **TOTP (RFC 6238)**. Você ganha quatro endpoints prontos, códigos de recuperação single-use, e um login de dois passos — tudo controlado por um kill-switch global.

## Conteúdo da receita

1. **[Como funciona em 30 segundos](#como-funciona)** — o modelo mental do fluxo de dois passos.
2. **[Setup](#setup)** — extra `[mfa]`, colunas novas no `UserModel`, tabela de recovery codes.
3. **[Wiring](#wiring)** — passar `recovery_code_model` pro `make_auth_router`.
4. **[Os quatro endpoints](#endpoints)** — enroll / confirm / verify / disable.
5. **[Login de dois passos](#login-de-dois-passos)** — como `POST /auth/login` muda quando MFA está ativo.
6. **[Rotas que exigem MFA](#rotas-que-exigem-mfa)** — o claim `amr` e `make_mfa_required_dependency`.
7. **[Settings (`AuthSettings`)](#settings)** — flag a flag.
8. **[Limite de tentativas](#limite-de-tentativas)** — `429` depois de cinco erros, e código TOTP de uso único.
9. **[Usando só o `UserAuthService` (sem o router)](#service-direto)** — pra quem monta os próprios endpoints.
10. **[Conta que não usa link de e-mail](#email-link-refusal)** — `refuses_email_link` para operador e staff.
11. **[Segurança](#seguranca)**.
12. **[Próximos passos](#proximos-passos)**.

---

## Como funciona

TOTP é o código de 6 dígitos que rola a cada 30 segundos no seu app Authenticator. O servidor e o app compartilham um **segredo** (gerado no enrollment); ambos derivam o mesmo código do relógio atual. Nenhum SMS, nenhuma rede — pura matemática local.

O fluxo tem dois momentos:

- **Enrollment (uma vez)** — o usuário logado pede um segredo, escaneia o QR code, e confirma digitando o primeiro código. A partir daí MFA está ativo.
- **Login (toda vez)** — senha valida o passo 1, mas em vez do JWT pair o backend devolve um `mfa_token` curto. O usuário digita o código do Authenticator; o passo 2 troca `mfa_token` + código pelo JWT pair real.

!!! info "Por que dois passos e não tudo de uma vez?"
    Separar mantém a senha e o segundo fator desacoplados. O `mfa_token` (TTL de 5 min por padrão) carrega só o `sub` do usuário — interceptá-lo sozinho não basta pra logar, porque ainda falta o código do Authenticator.

---

## Setup

!!! info "Instalação e origem do código"
    Requer o extra `[mfa]` (instala `pyotp` e o `segno`, que desenha o QR code), por cima de `[auth]`. `TOTPHelper`, os QR codes de cadastro e os tokens opacos são definidos no [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/security/) e reexportados pelo SDK em `tempest_fastapi_sdk.utils`, como os mesmos objetos.

```bash
uv add "tempest-fastapi-sdk[auth,mfa]>=0.151.1"
```

### Colunas via `MFAMixin`

As colunas do MFA (`totp_secret`, `totp_enabled_at`, `totp_last_step`) **não** moram no `BaseUserModel` — elas vêm de um mixin opt-in, `MFAMixin`. Misture-o no seu `UserModel` só quando for adotar MFA, assim projetos que nunca ligam a feature não carregam colunas mortas:

```python
# src/db/models/user.py
from tempest_fastapi_sdk.db import BaseUserModel, MFAMixin


class UserModel(MFAMixin, BaseUserModel):
    """Concrete user table — MFAMixin adiciona as colunas totp_*."""

    __tablename__ = "users"
```

!!! note "Ordem do MRO"
    O mixin vem **antes** do `BaseUserModel` na lista de bases — mesmo padrão de `AuditMixin` / `SoftDeleteMixin`. O mixin também expõe a property `is_mfa_active` (`totp_enabled_at is not None`).

!!! info "O comando `tempest` pede o extra `[cli]` (ou `[cli-ops]` no servidor)"
    Sem um dos dois, `tempest` sai com código 2 e imprime como instalar. Em
    desenvolvimento: `uv add --dev "tempest-fastapi-sdk[cli]"`. Detalhes em
    [Instalação → CLI](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/installation.md#cli).

!!! warning "Migration obrigatória"
    `totp_secret`, `totp_enabled_at` e `totp_last_step` são colunas novas. Rode `uv run tempest db revision -m "mfa columns"` + `uv run tempest db upgrade` antes de ligar a flag.

### Tabela de recovery codes

Códigos de recuperação salvam o usuário que perdeu o celular. São **single-use**, mostrados **uma vez** no enrollment, e o banco guarda só o hash SHA-256 de cada um. `BaseUserRecoveryCodeModel` é abstrato — use o helper `make_user_recovery_code_model` pra criar a tabela concreta amarrada à sua tabela de users:

```python
# src/db/models/__init__.py
from tempest_fastapi_sdk.db import make_user_recovery_code_model

from src.db.models.user import UserModel
from src.db.models.user_token import UserTokenModel

UserRecoveryCodeModel = make_user_recovery_code_model(
    user_table="users",
    tablename="user_recovery_codes",
    class_name="UserRecoveryCodeModel",
)

__all__: list[str] = [
    "UserModel",
    "UserTokenModel",
    "UserRecoveryCodeModel",
]
```

??? note "Prefere subclassar à mão?"
    O helper é só açúcar. O equivalente explícito:

    ```python
    from uuid import UUID

    from sqlalchemy import ForeignKey
    from sqlalchemy.orm import Mapped, mapped_column
    from tempest_fastapi_sdk.db import BaseUserRecoveryCodeModel


    class UserRecoveryCodeModel(BaseUserRecoveryCodeModel):
        __tablename__ = "user_recovery_codes"

        user_id: Mapped[UUID] = mapped_column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    ```

---

## Wiring

Ligue a flag `AUTH_MFA_ENABLED` e passe o `recovery_code_model` pro router. Sem o modelo, o router levanta `RuntimeError` no build — é uma trava proposital:

```python
# src/api/app.py

from fastapi import FastAPI

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.auth import UserAuthService, make_auth_router

from src.core.settings import settings
from src.db.models import UserModel, UserRecoveryCodeModel, UserTokenModel

app = FastAPI()


db = AsyncDatabaseManager(settings.DATABASE_URL)

auth_service = UserAuthService(
    user_model=UserModel,
    token_model=UserTokenModel,
    auth_settings=settings,   # mistura AuthSettings (AUTH_MFA_* abaixo)
    jwt_settings=settings,
    email=None,
)

app.include_router(
    make_auth_router(
        auth_service,
        session_factory=db.session_dependency,
        recovery_code_model=UserRecoveryCodeModel,   # obrigatório quando MFA on
    ),
)
```

!!! tip "Kill-switch global"
    Com `AUTH_MFA_ENABLED=False` (default), os endpoints `/auth/mfa/*` respondem `404` e o login ignora qualquer `totp_secret` persistido — útil pra desligar MFA na emergência de um Authenticator fora do ar, sem mexer no banco.

---

## Endpoints

Os quatro só são montados quando `AUTH_MFA_ENABLED=True`:

| Método | Path | Auth | Body / Output | Comportamento |
|--------|------|------|---------------|---------------|
| POST | `/auth/mfa/enroll` | Bearer JWT + senha | `MFAEnrollSchema` → `MFAEnrollResponseSchema` | Confere a senha em `current_password` ([por quê](#trocar-o-segredo-disable-e-depois-enroll)). Gera segredo + URI do QR + o QR desenhado (`provisioning_qr`) + N recovery codes. **Mostrados só uma vez.** Não ativa MFA ainda. Com MFA já ativo, responde `409` (`MFA_ALREADY_ENROLLED`) e não muda nada. |
| POST | `/auth/mfa/confirm` | Bearer JWT | `MFAConfirmSchema` → `LoginResponseSchema` | Confirma o enrollment com o primeiro código. A partir daqui MFA está ativo. Revoga os refresh tokens do usuário e devolve um par novo com `amr` de MFA ([detalhes](#confirmar-o-mfa-encerra-as-outras-sessoes)). Com MFA já ativo responde `409` `MFA_ALREADY_ENROLLED`; códigos errados gastam o [limite de tentativas](#limite-de-tentativas). |
| POST | `/auth/mfa/verify` | — | `MFAVerifySchema` → `LoginResponseSchema` | Passo 2 do login: troca `mfa_token` + código pelo JWT pair. Cinco códigos errados por conta em 15 min dão `429` ([limite de tentativas](#limite-de-tentativas)). |
| POST | `/auth/mfa/disable` | Bearer JWT | `MFADisableSchema` | Desliga MFA. Exige senha **e** código ativo (TOTP ou recovery). Códigos errados gastam o [limite de tentativas](#limite-de-tentativas). |

### Fluxo de enrollment

```python
import httpx

BASE = "http://localhost:8000"
access = "<JWT do usuário logado>"
headers = {"Authorization": f"Bearer {access}"}

# 1. Enroll — confere a senha e devolve segredo, URI do QR e os recovery codes (uma vez!)
r = httpx.post(f"{BASE}/auth/mfa/enroll", headers=headers, json={"current_password": "<senha>"})
data = r.json()
print(data["provisioning_qr"])    # data URI SVG: use num <img src="...">
print(data["recovery_codes"])     # mostre pro usuário salvar OFFLINE

# 2. Usuário escaneia o QR no Authenticator e digita o código gerado:
code = input("Código do Authenticator: ")
httpx.post(f"{BASE}/auth/mfa/confirm", headers=headers, json={"code": code})
# 200 → MFA ativo; o corpo traz um par novo, e o refresh token antigo morreu
```

!!! danger "Os recovery codes aparecem UMA vez"
    A resposta de `enroll` é a única vez que o `secret` e os `recovery_codes` saem em plaintext. Mostre-os com destaque e instrua o usuário a guardar offline.

### QR code: no terminal e na resposta

Todo app autenticador lê QR code, e é o caminho que as pessoas conhecem. Digitar 32 caracteres de base32 à mão é lento e dá erro. Por isso a resposta do `enroll` já traz a `provisioning_uri` desenhada, e o SDK tem duas funções para você desenhar onde precisar:

| Função | Devolve | Para |
|--------|---------|------|
| `provisioning_qr_data_uri(uri, *, kind="svg")` | `data:image/svg+xml;base64,...` (ou `data:image/png;base64,...` com `kind="png"`) | um `<img>` numa página ou no app |
| `provisioning_qr_terminal(uri, *, background="dark")` | texto com meio bloco (`▀`, `▄`, `█` e espaço) | `print` / `typer.echo` numa CLI |

As duas rodam sobre o `segno`, que vem no extra `[mfa]` e é importado só na primeira chamada.

#### Na resposta da API

`POST /auth/mfa/enroll` devolve o campo `provisioning_qr`, um data URI SVG. O front coloca direto num `<img src="...">`, sem biblioteca de QR do lado dele:

```json
{
  "secret": "GGZPWWOVQ6QIXMCMDOARELP3SR7JF424",
  "provisioning_uri": "otpauth://totp/Tempest:ana%40example.com?secret=GGZPWWOVQ6QIXMCMDOARELP3SR7JF424&issuer=Tempest",
  "provisioning_qr": "data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIH...",
  "recovery_codes": ["..."]
}
```

O campo é **ligado por padrão, sem setting**: ele é opcional e só acrescenta, então quem já consome a resposta continua lendo os mesmos campos. Se o servidor não tem o `segno` instalado (por exemplo, instalou `pyotp` sem o extra `[mfa]`), `provisioning_qr` vem `null` e o resto da resposta não muda — a rota não quebra por falta de um desenho.

Montando o próprio endpoint, use a função direto. Este endpoint devolve uma página com o QR:

```python
from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.utils import provisioning_qr_data_uri

from src.api.dependencies import get_auth_service, get_current_user, get_session
from src.db.models import UserModel, UserRecoveryCodeModel

router = APIRouter()


@router.post("/mfa/enroll-page", response_class=HTMLResponse)
async def enroll_page(
    service: UserAuthService = Depends(get_auth_service),
    session: AsyncSession = Depends(get_session),
    user: UserModel = Depends(get_current_user),
) -> HTMLResponse:
    """Cadastra o TOTP e mostra o QR code uma vez."""
    secret, uri, codes = await service.mfa_enroll(
        session,
        user=user,
        recovery_code_model=UserRecoveryCodeModel,
    )
    await session.commit()
    qr = provisioning_qr_data_uri(uri)
    items = "".join(f"<li><code>{code}</code></li>" for code in codes)
    return HTMLResponse(
        f'<img src="{qr}" alt="QR code do app autenticador">'
        f"<p>Ou digite o segredo: <code>{secret}</code></p>"
        f"<ul>{items}</ul>",
        headers={"Cache-Control": "no-store"},
    )
```

O `Cache-Control: no-store` pede ao navegador e a qualquer proxy que não guardem a página: ela carrega o segredo.

#### No terminal

`provisioning_qr_terminal` desenha cada caractere com um módulo de largura e dois de altura, então o QR fica quadrado num terminal, cuja célula é mais alta que larga. Uma URI de 95 caracteres (issuer `Tempest`, `ana@example.com`, segredo de 32 caracteres) sai em **49 colunas por 25 linhas**, e uma de 159 caracteres (issuer de 22, e-mail de 41) em **61 colunas** — as duas cabem em 80 (medido com `segno` 1.6.6). Esta função cadastra e mostra o QR:

```python
import typer
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.utils import provisioning_qr_terminal

from src.db.models import UserModel, UserRecoveryCodeModel


async def enroll_in_terminal(
    service: UserAuthService,
    session: AsyncSession,
    user: UserModel,
) -> list[str]:
    """Cadastra o TOTP e desenha o QR no terminal.

    Returns:
        Os recovery codes, para mostrar uma vez.
    """
    secret, uri, codes = await service.mfa_enroll(
        session,
        user=user,
        recovery_code_model=UserRecoveryCodeModel,
    )
    typer.echo(provisioning_qr_terminal(uri))
    typer.echo(f"ou digite o segredo: {secret}")
    return codes
```

!!! tip "Terminal claro"
    Os caracteres pintam com a cor do texto. No terminal escuro (o padrão), a função desenha os módulos **claros** e a borda, e a câmera lê escuro sobre claro, como num papel. Em terminal de fundo claro, passe `background="light"`: aí ela desenha os módulos escuros.

`tempest user create --require-mfa` já faz isso: imprime o QR antes da URI ([Bootstrap da primeira conta privilegiada](#bootstrap-da-primeira-conta-privilegiada)).

!!! warning "O QR code É o segredo"
    O QR carrega a `provisioning_uri`, e a URI carrega o segredo TOTP. Quem fotografa a tela gera todos os códigos futuros da conta. Então:

    - **mostre uma vez**, na resposta do `enroll`, e não ofereça "ver de novo" — trocar o segredo é `disable` + `enroll`;
    - **nunca logue** o QR, a URI nem o segredo, nem em `DEBUG`;
    - **não guarde a imagem** — nem em disco, nem em cache, nem em storage de upload.

### Trocar o segredo: `disable` e depois `enroll`

Chamar `enroll` de novo **antes** do `confirm` substitui o segredo e os códigos pendentes: o enrollment ainda não está ativo, então não há fator a proteger. Depois do `confirm`, `enroll` recusa com `409` e não toca em nada:

```json
{"detail":"MFA is already active — disable it before enrolling again","code":"MFA_ALREADY_ENROLLED","details":{}}
```

Esse é o corpo com o `register_exception_handlers` montado. A recusa existe porque `enroll` apaga os recovery codes: aceitar um segundo `enroll` sobre MFA ativo deixava quem tem só o access token desligar o segundo fator, sem a senha e sem o código que `disable` exige. Para trocar de segredo (celular novo, segredo vazado), o usuário passa por `POST /auth/mfa/disable` com senha + código e então refaz `enroll` + `confirm`. No serviço, a mesma recusa é a exceção `MFAAlreadyEnrolledException` (subclasse de `ConflictException`), levantada por `mfa_enroll` mesmo com o kill-switch `AUTH_MFA_ENABLED` desligado. O 409 vem antes da senha: fora ele, o `enroll` confere `current_password` (`UserAuthService.reauthenticate`) antes de preparar qualquer segredo, como o `/auth/webauthn/register/begin`. Até a 1.6.1 o token bastava, e quem tinha só um access token vazado cadastrava um segredo dele, recebia do `/mfa/confirm` um par novo com refresh token, derrubava as sessões do dono e deixava o próximo login do dono esperando um código que só ele tinha. Sem senha a resposta é `401` `{"detail":"current password is required","code":"UNAUTHORIZED","details":{}}`; com a senha errada, `401` `current password is incorrect`; nada é preparado. Conta sem senha para redigitar (só login social) e front que prova o dono de outro jeito podem usar `AUTH_MFA_ENROLL_REQUIRES_PASSWORD=False` (padrão `True`), que devolve o comportamento da 1.6.1; quem chama `service.mfa_enroll` direto faz a checagem por conta própria. Uma sessão de impersonação do admin (token com `act`) recebe `403` `IMPERSONATED_SESSION` em `enroll`, `confirm` e `disable` mesmo com a senha certa ([por quê](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow/recovery.md#sessao-de-impersonacao-nao-troca-credencial)).

---

## Login de dois passos

Quando o usuário tem MFA ativo, `POST /auth/login` **não** devolve mais o JWT pair direto — devolve `mfa_required=True` + um `mfa_token` curto:

```python
import httpx

BASE = "http://localhost:8000"

# Passo 1 — senha
r1 = httpx.post(
    f"{BASE}/auth/login",
    json={"email": "ana@example.com", "password": "strong-pass-12-chars"},
)
body = r1.json()
# {
#   "user_id": "...",
#   "access_token": null,
#   "refresh_token": null,
#   "mfa_required": true,
#   "mfa_token": "eyJhbGciOi..."
# }

# Passo 2 — código do Authenticator (ou um recovery code)
code = input("Código do Authenticator: ")
r2 = httpx.post(
    f"{BASE}/auth/mfa/verify",
    json={"mfa_token": body["mfa_token"], "code": code},
)
tokens = r2.json()
# { "access_token": "...", "refresh_token": "...", "mfa_required": false }
```

Para usuários **sem** MFA (ou com o kill-switch desligado), `POST /auth/login` continua devolvendo o JWT pair direto, com `mfa_required=False` — o frontend simplesmente checa esse campo e ramifica.

```mermaid
sequenceDiagram
    participant F as Frontend
    participant API as Backend (SDK)
    participant DB as Banco

    F->>API: POST /auth/login (email + senha)
    API->>DB: valida credenciais
    alt usuário tem MFA ativo
        API->>F: 200 {mfa_required: true, mfa_token: "..."}
        F->>API: POST /auth/mfa/verify (mfa_token + código)
        API->>DB: valida código TOTP ou recovery code
        API->>F: 200 {access_token, refresh_token}
    else MFA desligado / não-inscrito
        API->>F: 200 {access_token, refresh_token, mfa_required: false}
    end
```

## Rotas que exigem MFA

Ligar o MFA protege o **login**. Uma rota sensível (criar outro staff, trocar
dado bancário) quer saber outra coisa: **esta sessão** passou pelo segundo
fator? Para isso todo access token do SDK carrega o claim `amr` (RFC 8176):

| Como a sessão começou | `amr` |
| --- | --- |
| `POST /auth/login` só com senha (e o signup com ativação automática) | `["pwd"]` |
| `POST /auth/activate/{token}` e `POST /auth/password-reset/confirm` de uma conta **sem** MFA *(v0.314.0+)* | `["email"]` (`AMR_EMAIL_LINK`) |
| `POST /auth/mfa/verify` (código TOTP ou recovery code) | o primeiro passo + `"otp"`: `["pwd", "otp"]` depois do `/auth/login`, `["ext", "otp"]` depois do login social, `["email", "otp"]` depois da ativação ou do reset |
| `POST /auth/mfa/confirm` (o par novo que ele devolve) | `["pwd", "otp"]` |
| `POST /auth/webauthn/authenticate/complete` | `["hwk"]` |
| login social (`/auth/oauth/...`) de conta **sem** MFA | `["ext"]` |

Numa conta **com MFA inscrito**, o `/auth/password-reset/confirm` e o
`/auth/activate/{token}` (de uma conta reativada) não emitem par: respondem o
desafio `mfa_required=true` + `mfa_token`, e o par só sai do
`/auth/mfa/verify`, com `amr == ["email", "otp"]`. É o mesmo tratamento do
`/auth/login` — um e-mail comprometido não pode ser atalho pro segundo fator.
Desde a v0.314.0 o login social segue a mesma regra: o callback e o
`/auth/oauth/{provider}/token` de uma conta com TOTP respondem o desafio, e o
`/auth/mfa/verify` emite `["ext", "otp"]` (veja a
[receita de login social](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/oauth.md)).

!!! info "Por que `email`, e não `pwd` nem `otp`"
    A ativação não recebe senha nenhuma, e o reset prova a caixa de e-mail
    antes de **gravar** a senha nova — `pwd` afirmaria uma checagem que não
    aconteceu. `email` fica fora do registro da RFC 8176, como o `ext`, porque
    a RFC não tem valor para "link de uso único mandado por e-mail". E não é
    `otp` de propósito: o link é **um** fator, e chamá-lo de senha de uso
    único o faria passar no `make_mfa_required_dependency`. Ele fica fora de
    `MFA_AMR_METHODS`, então o gate continua recusando.

O `refresh` repete o `amr` da família — ele fica gravado na linha do refresh
token (ou no próprio refresh JWT, no modo stateless) —, então rotacionar nunca
promove uma sessão de senha a MFA. `make_mfa_required_dependency` lê esse claim:

```python
# src/api/routers/staff.py
from typing import Any

from fastapi import APIRouter, Depends

from tempest_fastapi_sdk.api import make_mfa_required_dependency
from tempest_fastapi_sdk.utils import JWTUtils

jwt = JWTUtils("troque-por-um-segredo-de-32-bytes-ou-mais")
require_mfa = make_mfa_required_dependency(jwt)

router = APIRouter(prefix="/staff", tags=["staff"])


@router.post("/invite")
async def invite_staff(claims: dict[str, Any] = Depends(require_mfa)) -> dict[str, str]:
    """Só uma sessão que passou pelo segundo fator convida outro staff."""
    return {"invited_by": str(claims["sub"])}
```

Token só com senha recebe `403` com `code` `MFA_REQUIRED`
(`MFARequiredException`); sem token, `401`. Token **sem** `amr` — emitido antes
desta versão — também recebe `403`: a janela de rollout nunca conta sessão
desconhecida como MFA, e o usuário sai dela refazendo o login de dois passos.

!!! info "Passkey conta como MFA?"
    Por padrão, não: o default de `methods=` é `{"otp"}`. Se o seu
    `AUTH_WEBAUTHN_USER_VERIFICATION` é `"required"`, o passkey já prova posse
    **e** um fator local, e você pode aceitá-lo com
    `make_mfa_required_dependency(jwt, methods={"otp", "hwk"})`.

### Lendo o `amr` fora do gate: `token_amr`

`make_mfa_required_dependency` **bloqueia**. Às vezes você quer só
**saber**: mostrar o aviso "ative o MFA" no painel, gravar na auditoria se a
ação saiu de uma sessão forte, pedir confirmação extra em vez de recusar.
`token_amr` lê o claim de um payload já decodificado e devolve a tupla de
métodos, ou `None` quando o claim falta ou não é uma lista de strings.

Os valores têm nome, para você não espalhar `"otp"` pelo código:

| Constante | Valor |
| --- | --- |
| `AMR_CLAIM` | `"amr"` |
| `AMR_PASSWORD` | `"pwd"` |
| `AMR_OTP` | `"otp"` |
| `AMR_HARDWARE_KEY` | `"hwk"` |
| `AMR_EXTERNAL` | `"ext"` |
| `AMR_EMAIL_LINK` | `"email"` |
| `PASSWORD_AMR` | `("pwd",)` |
| `MFA_AMR` | `("pwd", "otp")` |
| `MFA_AMR_METHODS` | `frozenset({"otp"})`, o default de `methods=` |

```python
from typing import Any

from tempest_fastapi_sdk.utils import (
    AMR_CLAIM,
    MFA_AMR,
    MFA_AMR_METHODS,
    PASSWORD_AMR,
    JWTUtils,
    token_amr,
)

jwt: JWTUtils = JWTUtils("troque-por-um-segredo-de-32-bytes-ou-mais")


def second_factor_proven(claims: dict[str, Any]) -> bool:
    methods: tuple[str, ...] | None = token_amr(claims)
    return methods is not None and bool(MFA_AMR_METHODS.intersection(methods))


for label, extra in [
    ("senha", {AMR_CLAIM: list(PASSWORD_AMR)}),
    ("senha + otp", {AMR_CLAIM: list(MFA_AMR)}),
    ("sem amr", {}),
    ("amr malformado", {AMR_CLAIM: "pwd"}),
]:
    claims: dict[str, Any] = jwt.decode(jwt.encode({"sub": "42", **extra}))
    print(f"{label:15} {token_amr(claims)!r:20} {second_factor_proven(claims)}")
```

```text
senha           ('pwd',)             False
senha + otp     ('pwd', 'otp')       True
sem amr         None                 False
amr malformado  None                 False
```

`None` conta como "segundo fator não provado", a mesma regra do gate: token
emitido antes do claim existir, ou por outro emissor, nunca passa por sessão
MFA. O passkey do aviso acima fica
`methods={AMR_OTP, AMR_HARDWARE_KEY}`.

### Confirmar o MFA encerra as outras sessões

Quem liga o MFA costuma ligar porque desconfia que alguém tem a senha. Por
isso `mfa_confirm` revoga **todos** os refresh tokens do usuário na mesma
transação: uma sessão aberta só com senha, antes do fator existir, recebe `401`
no próximo `/auth/refresh`. O dispositivo que confirmou não perde nada — a rota
`/auth/mfa/confirm` responde `200` com um par novo, já com `amr` de MFA (no
corpo para quem chamou com bearer, em cookie para quem chamou pelo cookie de
acesso).

Chamando o serviço direto, o opt-out é explícito:
`mfa_confirm(session, user=user, code=code, revoke_sessions=False)`. A sessão
que sobra continua `["pwd"]`, nunca `"otp"`. Access token já emitido vive até o
TTL curto acabar, mas também é `["pwd"]`, então a dependência acima o recusa.

---

## Settings

Mixe `AuthSettings` na sua classe `Settings` (como no [recipe de auth flow](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow/settings.md)) e configure por env:

```bash
# .env — MFA
AUTH_MFA_ENABLED=true                   # kill-switch global (default false)
AUTH_MFA_ISSUER=Acme Inc.               # nome mostrado no Authenticator
AUTH_MFA_RECOVERY_CODES_COUNT=10        # quantos códigos gerar no enroll (2..50)
AUTH_MFA_TOKEN_TTL_SECONDS=300          # TTL do mfa_token entre passo 1 e 2 (30..900)
AUTH_MFA_VERIFY_WINDOW=1                # tolerância de drift, em passos de 30s (0..4)
```

| Setting | Default | O que faz |
|---------|---------|-----------|
| `AUTH_MFA_ENABLED` | `False` | Liga os endpoints `/auth/mfa/*` e o login de dois passos. |
| `AUTH_MFA_ISSUER` | `"Tempest"` | Label ao lado do email no app Authenticator. Use o nome do seu produto. |
| `AUTH_MFA_RECOVERY_CODES_COUNT` | `10` | Quantidade de recovery codes gerados no enrollment. |
| `AUTH_MFA_TOKEN_TTL_SECONDS` | `300` | Vida do `mfa_token` intermediário (5 min). |
| `AUTH_MFA_VERIFY_WINDOW` | `1` | Janela de tolerância pro relógio do usuário. `1` aceita passo anterior + atual + próximo (90s). `0` é estrito; acima de `2` enfraquece. |

## Limite de tentativas

Desde a **0.306.0** o passo 2 do login tem dois freios que você não precisa escrever.

### Cinco códigos errados, e a conta espera

`POST /auth/mfa/verify` conta os códigos errados **por conta**, não por `mfa_token`. Depois de cinco erros em quinze minutos, a sexta tentativa responde `429` sem olhar o código, **mesmo que ele esteja certo**:

```json
{"detail":"too many invalid MFA codes, try again later","code":"MFA_THROTTLED","details":{"retry_after_seconds":900}}
```

A resposta leva o header `Retry-After` com os segundos que faltam para a janela fechar. Esse é o corpo com o `register_exception_handlers` montado.

A chave é a conta porque o `mfa_token` não segura nada: quem tem a senha pede outro em `POST /auth/login` quando quiser. Um token novo continua recebendo `429` até a janela passar. Um código certo antes do limite loga normalmente e zera a contagem, então quem erra um dígito duas vezes não fica devendo nada.

O mesmo orçamento vale para `POST /auth/mfa/confirm` e `POST /auth/mfa/disable`, com a mesma chave `mfa:{user_id}`: os erros nas três rotas somam. Sem isso, quem tem o access token e a senha testava códigos no `disable` sem limite até acertar um e desligar o fator. Oito códigos errados seguidos no `disable` respondem `401` cinco vezes e `429` três vezes, com o mesmo corpo `MFA_THROTTLED` de cima. No `disable` a senha é conferida antes, então senha errada responde `401` sem gastar o orçamento do código.

O `confirm` também recusa um fator que já está ativo: responde `409` com o mesmo corpo do `enroll` ([`MFA_ALREADY_ENROLLED`](#trocar-o-segredo-disable-e-depois-enroll)) antes de olhar o código, e não emite par. Antes, um código válido num fator ativo respondia `200` com um par novo de `amr == ["pwd", "otp"]` a partir de um access token só de senha.

!!! warning "Mais de um worker? Passe o Redis"
    O limite padrão guarda o contador num `InMemoryThrottleBackend`, que vive **no processo**. Com `uvicorn --workers 4`, gunicorn ou mais de um pod, cada processo tem o seu contador, e a conta chega a `5 * processos` tentativas por janela. Nesse caso, passe um `AttemptThrottle` sobre o Redis que os processos compartilham:

    ```python
    from fastapi import FastAPI
    from redis.asyncio import Redis

    from tempest_fastapi_sdk.auth import UserAuthService, make_auth_router
    from tempest_fastapi_sdk.utils import AttemptThrottle

    from src.api.dependencies import get_session
    from src.db.models import UserRecoveryCodeModel


    def mount_auth(app: FastAPI, auth_service: UserAuthService, redis: Redis) -> None:
        """Monta o router de auth com o limite de MFA no Redis."""
        mfa_throttle = AttemptThrottle(redis, max_attempts=5, window_seconds=900)
        app.include_router(
            make_auth_router(
                auth_service,
                session_factory=get_session,
                recovery_code_model=UserRecoveryCodeModel,
                mfa_throttle=mfa_throttle,
            ),
        )
    ```

    O mesmo parâmetro serve para mudar o orçamento (`max_attempts`, `window_seconds`).

### Um código vale um login

O código TOTP fica válido pela janela de drift inteira (`AUTH_MFA_VERIFY_WINDOW=1` dá 90 segundos). Sem mais nada, quem visse o código passar por cima do ombro, num log ou num proxy, entraria com ele de novo dentro desses 90 segundos.

Agora o SDK grava o passo de 30 segundos do último código aceito na coluna `totp_last_step` e recusa qualquer código do mesmo passo ou de um anterior como se fosse um código errado (no `verify`, o mesmo `401`). Vale para `confirm`, `verify`, `disable` e a recuperação de e-mail (`request_email_recovery`): o código usado para ativar o MFA já não serve para o primeiro login, e o usuário espera o próximo aparecer no app. O desafio do painel admin (`POST /admin/mfa`) segue a mesma regra e tem o mesmo limite de tentativas: veja [Admin](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/admin.md).

A gravação é um `UPDATE` condicional: quem decide é a linha no banco, não o objeto carregado, então uma segunda sessão que leu o usuário antes do primeiro aceite também recebe a recusa (medido com SQLite, duas sessões abertas sobre a mesma linha).

!!! warning "Coluna nova: `totp_last_step`"
    Quem já usa `MFAMixin` precisa da migration antes de subir a 0.306.0 — veja o [guia de migração](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/migration/0-30x.md#03060-codigo-totp-de-uso-unico-pede-a-coluna-totp_last_step).

---

## Service direto

Se você monta os próprios endpoints (sem `make_auth_router`), os métodos do `UserAuthService` cobrem o ciclo inteiro:

```python
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.auth import UserAuthService

from src.db.models import UserModel, UserRecoveryCodeModel


async def enroll_user(service: UserAuthService, session: AsyncSession, user: UserModel) -> None:
    """Gera segredo + recovery codes e mostra ao usuário (uma vez)."""
    secret, provisioning_uri, recovery_codes = await service.mfa_enroll(
        session,
        user=user,
        recovery_code_model=UserRecoveryCodeModel,
    )
    await session.commit()
    # renderize provisioning_uri como QR; mostre recovery_codes


async def confirm_user(
    service: UserAuthService, session: AsyncSession, user: UserModel, code: str
) -> None:
    """Ativa MFA depois que o usuário prova que escaneou o QR."""
    await service.mfa_confirm(session, user=user, code=code)
    await session.commit()
```

Superfície completa:

| Método | Assinatura (resumida) | Retorno |
|--------|-----------------------|---------|
| `is_mfa_enrolled` | `(user) -> bool` | `True` se MFA ativo (e kill-switch ligado). |
| `issue_mfa_token` | `(user) -> str` | JWT curto que liga passo 1 e passo 2. |
| `mfa_enroll` | `(session, *, user, recovery_code_model) -> tuple[str, str, list[str]]` | `(secret, provisioning_uri, recovery_codes)`. Levanta `MFAAlreadyEnrolledException` com MFA ativo. |
| `mfa_confirm` | `(session, *, user, code, revoke_sessions=True, throttle=None) -> None` | Ativa MFA. Levanta `MFAAlreadyEnrolledException` com o fator já ativo. |
| `mfa_verify` | `(session, *, mfa_token, code, recovery_code_model, throttle=None) -> UserModel` | Usuário autenticado (mint o JWT depois). |
| `mfa_disable` | `(session, *, user, password, code, recovery_code_model, throttle=None) -> None` | Limpa segredo + códigos. |
| `mfa_reset` | `(session, *, user, recovery_code_model, revoke_sessions=True, revoke_passkeys=True) -> int` | Limpa segredo + códigos **sem prova**, revoga as sessões e apaga as passkeys; devolve quantas sessões caíram. Caminho de operador — veja [Conta que perdeu o segundo fator](#mfa-reset). |
| `change_password_with_mfa` | `(session, *, user, code, new_password, recovery_code_model=None, revoke_sessions=True, throttle=None) -> UserModel` | Troca a senha provando o fator. Levanta `MFANotEnrolledException` em conta sem MFA. |


### Trocar a senha provando o fator

A conta de equipe esqueceu a senha, e o link de reset por e-mail não serve — a caixa é compartilhada, ou o e-mail é justamente o que não se confia. Se a pessoa ainda tem o app Authenticator (ou um recovery code), o fator é a prova: `change_password_with_mfa` troca a senha sem a senha atual e sem link.

```python
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.auth import UserAuthService

from src.db.models import UserModel, UserRecoveryCodeModel


async def reset_staff_password(
    service: UserAuthService,
    session: AsyncSession,
    user: UserModel,
    code: str,
    new_password: str,
) -> None:
    """Troca a senha de uma conta com MFA ativo, provando o fator."""
    await service.change_password_with_mfa(
        session,
        user=user,
        code=code,
        new_password=new_password,
        recovery_code_model=UserRecoveryCodeModel,
    )
    await session.commit()
```

O que o método garante, nesta ordem:

1. **Conta sem MFA ativo é recusada** com `MFANotEnrolledException` (`422`, `code="MFA_NOT_ENROLLED"`) — inclusive com o kill-switch `AUTH_MFA_ENABLED` desligado, que faz toda conta ler como "sem MFA", igual ao login.
2. **Senha fora da política é recusada antes do código ser conferido** (`ValidationException`), então uma senha fraca não queima um recovery code.
3. **O código é conferido pela mesma rotina do `mfa_verify`**: o TOTP é de uso único e o recovery code ganha `used_at`. Código errado levanta `UnauthorizedException` (`"invalid MFA code"`).
4. **As sessões são revogadas por padrão**, na mesma transação, como no `confirm_password_reset`. `revoke_sessions=False` é a saída explícita.

Não é login: nenhum par de token é emitido e `last_login_at` não muda. Sem `recovery_code_model`, só código TOTP é aceito. Passe `throttle=` para limitar tentativas: a chave é `mfa:{user_id}`, a mesma do `mfa_verify`, então os erros aqui e no segundo passo do login gastam um orçamento só.

!!! tip "No terminal"
    `tempest user set-password` usa este método quando a conta tem MFA ativo — veja [CLI »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/cli.md).


### Bootstrap da primeira conta privilegiada

A rota que cria staff pode exigir MFA (`make_mfa_required_dependency`), mas a **primeira** conta privilegiada não tem quem a convide: nasce pelo terminal. `tempest user create --require-mfa` garante que ela nunca exista sem segundo fator:

```bash
tempest user create --email staff@example.com --admin --require-mfa \
    --audit-model src.db.models:AuditLogModel --event staff.bootstrapped
```

```text
Add this account to the authenticator app:
█████████████████████████████████████████████████
█████████████████████████████████████████████████
████ ▄▄▄▄▄ █▄ ▀ █▄█▄▄█  █  █▀  █▄▀▀ ██ ▄▄▄▄▄ ████
████ █   █ █▀  ▀▄▄▀▄▀ ▄▄▄▀▄▄▄▀▀ ▀▄█▀▀█ █   █ ████
████ █▄▄▄█ █  ▄▀▀ ▄  ▀▀ ███▄█  ▄  █▀██ █▄▄▄█ ████
████▄▄▄▄▄▄▄█ ▀ ▀▄▀ █▄▀ █ ▀ ▀ █▄█ ▀ █ █▄▄▄▄▄▄▄████
████▄▀▀▀▄▀▄▄ █ ▀█  ▄ ▄███▄▄▀██ ▀ ▄ █  ▄  ▄█▀ ████
█████▄▄ ▄▄▄▀▄▀▄ ▄▀▀█▀▀ ▀█▀▄  ▄  ▄ █▀█▄▄▄▄ ▄ ▄████
████▀▀▄▄▀█▄ ▀▀█▄█▀▄▀▀▀▀▀▄▄ ▄ █▀▀  ▀██ ▀▀▀█▀▀█████
████▄▀  █ ▄█▄██ █ ▀▀ ▀█ ▀   █▄  █ ██ █  ██▄▀ ████
████▄ ▄▀▀▄▄▄   ██ ▀▀ ▀▀█▀▄▀█▄ ▀▄▀▀▀ ▄ ▀ ▀▄▀█▀████
████▀█▀▀▀▀▄██▄ ▄  ▄███▄▀█ ▄  █  █  █▄█ ▀█ ▄▀▄████
████▄  ▀  ▄█▄█▀▀█▄▀█▀█▀▄▀█▀▀▄██ ▀▀█▄▄ ▀ ▀█ ▄▀████
████▀ ▄▀▀▀▄▄▀ ▄▀█▄ █▄ ▄█▀ █▄▄▄ ▄▄▀ █▄▄ ▀▀███ ████
████▄▄▀█ █▄ ▄▀▄▄  ▀▀ ▄▀▄▀▄ ▀▄▄█   █▄▀▀▀  ▄▀▀▀████
████▄▄▀▀█▄▄▄▀▀ ▀█▀▄ █▀ █▀▀   █ ▄█ ▄██▄▄█ ▀█  ████
████▀█▀█▀▄▄█▀▄ █▄█▀ ▄██ ▀▄▄█ ▀▄ ▀ ▀█▄ ▀▄▀█▀ █████
██████▄▀▄ ▄█▄▀ ▀▄▀▀█ ▀▄█▄▀▄ ▀█▀ █  █ ▀ ▄█▄█▀▄████
████▄▄▄▄██▄▄ ██▀▀███▄▄▄ █▀ █▄ ██▀█▀▄ ▄▄▄ █▀█ ████
████ ▄▄▄▄▄ █▄ ▀▀▄██▀█ ▀▀▄█▀▄█▄▀▄▀ ▄▀ █▄█  ▄█ ████
████ █   █ █▄█▄█▀▀ ███▄▄██▄▀█▀█▀█▄▀ ▄ ▄▄▄▄ █▀████
████ █▄▄▄█ ██▀█▀  █▄▄▀▄█ ▀▄▄ █▄ █ ▄▄▀ █▀█▀▄▀ ████
████▄▄▄▄▄▄▄█▄██████▄▄▄█▄█▄▄▄▄████▄██▄███▄▄█▄█████
█████████████████████████████████████████████████
█████████████████████████████████████████████████
  otpauth URI: otpauth://totp/Tempest:staff%40example.com?secret=GGZPWWOVQ6QIXMCMDOARELP3SR7JF424&issuer=Tempest
  secret:      GGZPWWOVQ6QIXMCMDOARELP3SR7JF424
Code from the authenticator app: 123456
Created admin: staff@example.com (id=2ced9167-4e7a-4dc5-8626-72b64ff7e4a7)
MFA active. Recovery codes (shown once, store them now):
  _MqMXAW-jzw
  ...
```

Peça a peça:

1. O usuário é inserido, o `mfa_enroll` gera segredo e recovery codes e o `mfa_confirm` confere o código — tudo **numa transação só**, que só faz commit com código válido. Três códigos errados: sai com código 1 e nada é gravado.
2. `--audit-model` grava `record_event` (`actor="cli"`, `changes` com `email`, `is_admin` e `mfa_enrolled`) nessa mesma transação. O model precisa de `AuditRequestMixin` — é a coluna `event` que guarda o nome. Sem `--audit-model`, o comando segue e avisa no stderr que nenhum evento foi gravado: projeto sem tabela de auditoria ainda consegue fazer o bootstrap.
3. A tabela de recovery codes vem de `--recovery-code-model` (default `src.db.models:UserRecoveryCodeModel`), e o `UserModel` precisa de `MFAMixin`; faltando qualquer um, o comando sai com código 2 antes de escrever.

Depois, `tempest user set-password --email staff@example.com` nessa conta pede o código (TOTP ou recovery code) e troca a senha por `change_password_with_mfa`. Com `AUTH_MFA_ENABLED` desligado, nem o login nem o `set-password` pedem o fator.

### Conta que perdeu o segundo fator { #mfa-reset }

O dono da conta perdeu o celular **e** os recovery codes. O `disable` pede senha e código; o `set-password` da CLI pede o código. Nenhum dos dois ajuda — e é assim que deve ser, porque pedir o fator é o ponto. A saída é do operador, explícita e auditada:

```bash
tempest user mfa-reset --email staff@example.com \
    --audit-model src.db.models:AuditLogModel
```

```text
Remove the second factor of staff@example.com? It will log in with the password alone until it enrolls again. [y/N]: y
MFA reset for staff@example.com (id=2ced9167-4e7a-4dc5-8626-72b64ff7e4a7)
Revoked 2 active refresh token(s).
Deleted 1 passkey(s).
```

Peça a peça:

1. **Confirmação obrigatória.** Num terminal, o comando pergunta; fora dele (CI, pipe), exige `--yes` e sai com código 1 sem ele. Recusou a pergunta, nada muda.
2. **O reset é o `UserAuthService.mfa_reset`**: limpa `totp_secret`, `totp_enabled_at` e `totp_last_step` e apaga **todos** os recovery codes do usuário — a mesma limpeza do `mfa_disable`, sem a prova.
3. **As sessões caem por padrão**, na mesma transação: quem ficou com o celular perdido pode ter uma sessão viva também. `--keep-sessions` é a saída explícita; a tabela vem de `--refresh-token-model` (default `src.db.models:UserRefreshTokenModel`).
4. **As passkeys também caem por padrão**, na mesma transação: uma passkey entra sem o segundo fator, e a que foi cadastrada por quem ficou com o celular sobreviveria ao reset. `--keep-passkeys` é a saída explícita; a tabela vem de `--webauthn-credential-model` (default `src.db.models:UserWebAuthnCredentialModel`). Veja [Reset de senha e de MFA apagam as passkeys](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/webauthn.md#reset-de-senha-e-de-mfa-apagam-as-passkeys).
5. **`--audit-model` grava `record_event` na mesma transação** (`actor="cli"`, `changes` com `mfa_enabled`, `sessions_revoked` e `passkeys_revoked`), com o nome de `--event` (default `user.mfa_reset`). Se a escrita da auditoria falha, o reset volta junto. Sem `--audit-model`, o comando segue e avisa no stderr que nenhum evento foi gravado.
6. **Conta sem MFA ativo sai com código 2** e `has no MFA active, nothing to reset.` — nada é escrito, nem o evento.

Depois do reset a conta entra só com a senha, até inscrever o fator de novo — e o `set-password` deixa de pedir código. Se a senha também se perdeu, rode os dois, nessa ordem.

Do código, sem a CLI — num painel de suporte, por exemplo, atrás da sua própria checagem de permissão:

```python
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.auth import UserAuthService

from src.db.models import UserModel, UserRecoveryCodeModel


async def support_mfa_reset(
    service: UserAuthService,
    session: AsyncSession,
    user: UserModel,
) -> int:
    """Remove o segundo fator e as passkeys de uma conta que o perdeu. Retorna as sessões revogadas."""
    revoked = await service.mfa_reset(
        session,
        user=user,
        recovery_code_model=UserRecoveryCodeModel,
    )
    await session.commit()
    return revoked
```

!!! warning "`mfa_reset` não prova nada"
    Não confere senha nem código: é um caminho de operador. Nunca o exponha numa rota que o próprio dono da conta alcança — aí ele vira o atalho que o `disable` existe para impedir. Grave o evento de auditoria na mesma transação.


---

## Conta que não usa link de e-mail *(v0.316.0+)* { #email-link-refusal }

Um operador, uma conta de staff, uma conta de serviço: quem lê a caixa de
entrada não deveria conseguir, sozinho, trocar a senha ou ativar a conta.
Com MFA inscrito o link já não *entra* (responde o desafio), mas ainda
**troca a senha** — e quem controla a caixa trava o dono para fora. O SDK
aceita um predicado por conta que fecha os dois fluxos de link:

```python
# src/api/app.py

from tempest_fastapi_sdk.auth import UserAuthService

from src.core.settings import settings
from src.db.models import UserModel, UserTokenModel


def refuses_email_link(user: UserModel) -> bool:
    """Operadores nunca usam link de e-mail."""
    return user.is_admin


auth_service = UserAuthService(
    user_model=UserModel,
    token_model=UserTokenModel,
    auth_settings=settings,
    jwt_settings=settings,
    refuses_email_link=refuses_email_link,
)
```

O predicado recebe a instância do **seu** `UserModel` (por isso pode ser
tipado contra ele) e devolve `bool` — `True` recusa. O default
`refuses_email_link=None` mantém o comportamento de sempre.

Quando o predicado casa:

- **`POST /auth/password-reset/request` e `POST /auth/activation/request`**
  respondem o mesmo `202` com o mesmo corpo de um endereço desconhecido, e
  **não** gravam token nem mandam e-mail. A recusa não é enumerável.
- **`POST /auth/password-reset/confirm` e `POST /auth/activate/{token}`**
  respondem `403` com o código `EMAIL_LINK_FORBIDDEN`. O token é consumido
  e o consumo é **commitado** antes do erro (o link não volta a valer), e a
  senha e o `is_active` ficam intactos.
- **As páginas HTML de `AUTH_BACKEND_LINKS=true`** — `GET /auth/activate/{token}`,
  `GET` e `POST /auth/password-reset/{token}` — renderizam a página de erro
  do fluxo com status `403`. O `GET` do formulário de reset nem mostra o
  formulário (e, como só espia o token, não o consome).

- **`POST /auth/signup` com `AUTH_AUTO_ACTIVATE=false`** cria a conta
  inativa e **não** grava token de ativação nem manda e-mail. A resposta é o
  mesmo `201` de um cadastro pendente comum (`activation_required=true`,
  `activation_url=null`, sem par de JWT): só o `user_id` muda. Ative essa
  conta por fora — `tempest user activate`, ou crie-a já ativa com
  `tempest user create`.

O predicado vê a linha recém-inserida, com as colunas do `signup_schema`
já preenchidas e **antes** do `on_signup`: o que ele lê precisa estar no
corpo do cadastro, não ser escrito pelo hook.

!!! note "Com `AUTH_AUTO_ACTIVATE=true` o cadastro não consulta o predicado"
    A conta já nasce ativa e não depende de link nenhum, então o `signup`
    devolve o par de JWT como sempre. Os fluxos de reset continuam fechados
    para ela.

!!! warning "No modo dev, o corpo diferencia"
    Com `AUTH_RETURN_TOKEN_IN_RESPONSE=true` (ou sem `EmailUtils`) o
    cadastro comum devolve o `activation_url` no corpo, e o recusado devolve
    `null` — o mesmo que o `POST /auth/activation/request` já faz nesse
    modo. A resposta idêntica vale quando o link vai por e-mail.

Quem chama `UserAuthService.signup` direto recebe, no segundo item da
tupla, `None` (conta nasceu ativa), um `ActivationToken` (link emitido) ou
um `ActivationWithheld` (link retido). Só o `None` autoriza emitir JWT.

!!! tip "Trocar o código"
    Como `account_inactive`, `email_link_forbidden` é um campo de
    `AuthExceptions`: passe uma subclasse com o seu `code` para o
    consumidor continuar reagindo ao que já conhece. A tradução do corpo
    (`EMAIL_LINK_FORBIDDEN`, PT-BR e EN no catálogo padrão) continua valendo.

---

## Segurança

- **Segredo TOTP persistido no `UserModel`.** Considere criptografar a coluna `totp_secret` em repouso (Postgres `pgcrypto` ou um wrapper Fernet no nível da aplicação).
- **O QR code é o segredo.** `provisioning_qr` e a URI saem só na resposta do `enroll`, e o SDK não os loga; mostre uma vez e não guarde a imagem ([QR code](#qr-code-no-terminal-e-na-resposta)).
- **Recovery codes guardados como hash SHA-256.** O plaintext sai uma única vez no enrollment; vazamento da tabela não rende códigos usáveis.
- **Recovery codes são single-use.** `used_at` é carimbado no consume por um `UPDATE ... WHERE used_at IS NULL` condicional, e o número de linhas é o veredito: duas sessões concorrentes com o mesmo código aceitam-no uma vez só; replay rejeitado.
- **`disable` exige senha + código, e `enroll` não é um atalho para ele.** Uma sessão sequestrada não consegue desligar MFA sozinha — precisa da senha **e** de um fator ativo. `enroll` sobre MFA ativo responde `409` em vez de apagar os recovery codes, então o access token sozinho não reinicia o fator.
- **`mfa_token` é curto e bound ao usuário.** TTL de 5 min por padrão; carrega `purpose: "mfa_pending"` + o `sub`. Tokens de outro propósito são rejeitados em `mfa_verify`.
- **Verificação em tempo constante.** `TOTPHelper.matching_step` (e o `verify`, que o chama) compara o código de cada passo da janela com `hmac.compare_digest`.
- **Código TOTP de uso único e limite por conta.** Veja [Limite de tentativas](#limite-de-tentativas).

---

## Recap

- TOTP é o código de 6 dígitos do app Authenticator: servidor e app
  compartilham um segredo, e o código é derivado dele mais o relógio.
- O extra é `[mfa]` (traz `pyotp` e `segno`), por cima de `[auth]`, e nada é
  montado sem `AUTH_MFA_ENABLED=True`.
- O `enroll` devolve o QR pronto (`provisioning_qr`, data URI SVG; `null` sem
  `segno`), e `provisioning_qr_terminal` desenha o mesmo QR numa CLI. O QR é
  o segredo: mostre uma vez, nunca logue, não guarde.
- O router exige `recovery_code_model`: sem ele levanta `RuntimeError` no
  wiring, não em produção — perder o telefone sem código de recuperação é
  perder a conta.
- Com MFA ativo, `POST /auth/login` deixa de devolver o par de JWT: devolve
  `mfa_required=True` e um token intermediário, e o segundo passo troca código
  por JWT.
- Quem monta os próprios endpoints usa os métodos do `UserAuthService`
  direto, sem o router. `change_password_with_mfa` troca a senha provando o
  fator, sem link de e-mail e sem emitir token.
- Quem perdeu o celular **e** os recovery codes volta pelo operador:
  `tempest user mfa-reset` (ou `mfa_reset` no código) remove o fator sem
  prova, com confirmação, auditoria na mesma transação, sessões revogadas e
  passkeys apagadas.
- O segredo TOTP fica no `UserModel` — considere criptografar a coluna em
  repouso.
- `/auth/mfa/verify`, `/auth/mfa/confirm` e `/auth/mfa/disable` respondem
  `429` depois de cinco códigos errados por conta em 15 minutos, somados entre
  as três, e cada código TOTP vale um login. Com mais de um worker,
  passe `mfa_throttle=` sobre o Redis.
- O access token diz como a sessão começou (`amr`), e
  `make_mfa_required_dependency` recusa com `403` `MFA_REQUIRED` a que não
  passou pelo segundo fator. Confirmar o MFA encerra as outras sessões.
- `refuses_email_link=` fecha o fluxo de link por e-mail para contas como
  operadores: o pedido responde igual a um endereço desconhecido, a
  confirmação devolve `403` `EMAIL_LINK_FORBIDDEN` sem trocar a senha, e o
  cadastro cria a conta inativa sem mandar link.

## Próximos passos

- **[Auth flow (signup/reset) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow.md)** — o fluxo de conta local que o MFA estende.
- **[Sessões server-side »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/sessions.md)** — alternativa ao JWT, combinável com MFA no passo 1.
- **[Segurança »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/security.md)** — CSRF, rate-limit e body-size limit pros endpoints de auth.

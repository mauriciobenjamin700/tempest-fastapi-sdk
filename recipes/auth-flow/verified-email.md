# Enviar só para e-mail confirmado

Use para enviar e-mail só a quem confirmou o endereço, exigir a confirmação no login e confirmar contas antigas ou criadas pelo admin.

Parte da receita [Bundled auth flow (signup / activate / login / reset)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow.md).

O `BaseUserModel` guarda em `email_verified_at` quando o dono da conta provou que
lê aquele endereço ([o que conta como prova](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow/email-change.md#o-que-conta-como-e-mail-verificado)).
Esta página mostra como usar essa coluna. Tudo aqui vem **desligado**:

| Env var | Default | Ligada |
| --- | --- | --- |
| `AUTH_EMAIL_VERIFIED_ONLY` | `false` | `UserMailer` e `UserEmailNotificationChannel` pulam conta sem confirmação |
| `AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL` | `false` | conta sem confirmação não entra nem renova a sessão |
| `AUTH_ALLOW_UNPROVEN_EMAIL_VERIFICATION` | `false` | permite marcar contas antigas como confirmadas sem prova |

## Enviar só para quem confirmou

O `EmailUtils` recebe um endereço e não sabe de quem ele é. O `UserMailer` recebe
o **usuário** e aplica a regra:

```python
from uuid import UUID

from tempest_fastapi_sdk.auth import UserMailer, UserMailOutcomeEnum
from tempest_fastapi_sdk.notifications import UserEmailNotificationChannel
from tempest_fastapi_sdk.utils import EmailUtils

from src.api.dependencies.resources import db
from src.core.settings import settings
from src.db.models import UserModel

mailer: UserMailer = UserMailer.from_settings(
    EmailUtils(**settings.email_kwargs()), settings
)


async def send_receipt(user: UserModel, total: str) -> bool:
    """Envia o recibo; devolve False quando o e-mail não foi confirmado."""
    outcome = await mailer.send_to_user(
        user, subject="Recibo", body=f"Total: {total}"
    )
    return outcome is UserMailOutcomeEnum.SENT


async def user_of(user_id: UUID | int) -> UserModel | None:
    """Carrega o destinatário da notificação."""
    async with db.get_session_context() as session:
        return await session.get(UserModel, user_id)


email_channel: UserEmailNotificationChannel = UserEmailNotificationChannel(
    mailer, user_of, base_url="https://app.example.com"
)
```

Com `AUTH_EMAIL_VERIFIED_ONLY=true` e a conta sem confirmação, `send_to_user` não
envia, não levanta erro e devolve `EMAIL_UNVERIFIED`. O log leva o id do usuário,
nunca o endereço. No canal de notificação, a entrega sai como `skipped` com
`error_code` `EMAIL_UNVERIFIED`.

!!! warning "`EmailUtils` direto não aplica a regra"
    Troque as chamadas de `EmailUtils.send` que escrevem para **usuários** por
    `UserMailer`, e o `EmailNotificationChannel` por
    `UserEmailNotificationChannel`. Continue com o `EmailUtils` para quem não
    tem conta, como um convidado ou a lista de administradores.

Estes e-mails do fluxo de conta saem **sempre**, porque são eles que confirmam ou
recuperam a conta: ativação, verificação, redefinição de senha, troca de e-mail e
o aviso ao endereço antigo.

## Exigir a confirmação para entrar

Com `AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL=true`, a conta sem confirmação recebe
`403` `EMAIL_NOT_VERIFIED` no login por senha, por passkey e social, e na
renovação da sessão. Senha errada continua `401`: só quem provou a credencial
fica sabendo o motivo.

A saída não exige login. `POST /auth/activation/request` manda o link de
verificação para essa conta e responde o mesmo `202` de um endereço desconhecido:

```bash
curl -X POST localhost:8000/auth/activation/request \
  -H "Content-Type: application/json" \
  -d '{"email": "ana@example.com"}'
# depois: POST /auth/email-verify/confirm  {"token": "…"}
```

- **Não combina com `AUTH_AUTO_ACTIVATE` nem `AUTH_RETURN_TOKEN_IN_RESPONSE`.**
  Com uma delas ligada nenhum link prova o endereço e ninguém entraria, então o
  settings recusa subir.
- **Precisa do `EmailUtils`.** Sem ele no `UserAuthService`, os routers recusam
  montar: nenhum link sairia.
- **O token de acesso já emitido vale até expirar.** A regra age quando um par
  novo seria emitido: login, refresh, troca de senha e conclusão de MFA.
- **Link que não prova o endereço atual não abre sessão.** É o caso do link
  enviado antes desta versão, ou antes de o e-mail da conta mudar. A senha é
  trocada, ou a conta ativada, e a resposta é `403` `EMAIL_NOT_VERIFIED`.
- **Login por sessão tem parâmetro próprio.** O `SessionAuth` não lê o
  `AuthSettings`; passe
  `SessionAuth(..., require_verified_email=settings.AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL)`.
- **Nas [páginas HTML](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-pages.md)**, a regra monta
  `GET /email-verify/{token}`. Aponte `AUTH_EMAIL_VERIFICATION_URL_TEMPLATE` para
  ela, por exemplo `https://app.example.com/email-verify/{token}`.
- **Não tire `ACTIVATION` nem `EMAIL_VERIFY`** com `exclude=` no
  `make_auth_router`: são as rotas da saída acima. O router avisa no log.
- **O login do `/admin` não muda.** Ele usa o próprio backend de autenticação.
- **Login escrito por você** chama `service.require_verified_login(user)` depois
  de conferir a credencial.

!!! tip "Confirme as contas antes de ligar"
    Toda conta com `email_verified_at` vazio fica de fora no mesmo deploy. Faça a
    etapa abaixo primeiro.

## Confirmar quem ficou para trás

Conta criada ou ativada pelo admin, e conta mais antiga que a coluna, estão sem
confirmação. Mande o link pelo terminal, sem o usuário estar logado:

```bash
# Uma conta
tempest user send-verification --email ana@example.com

# Até 100 contas ativas não confirmadas, uma mensagem por segundo
tempest user send-verification --all --limit 100 --delay 1
```

Rode o `--all` de novo para as próximas: quem já tem um link válido não recebe
outro. Endereço que o servidor recusa é pulado, e o lote para depois de 100
falhas (`--max-failures`).

O comando monta um serviço próprio, com os templates do SDK e **sem** o seu
`refuses_email_link`. Para usar o da aplicação, passe
`--service src.services.auth:auth_service` (uma instância, ou uma função que a
constrói).

Concluir uma redefinição de senha também confirma o e-mail, quando o link só saiu
por e-mail, para o endereço atual da conta, e foi enviado a partir desta versão.

No painel, uma lente mostra quem falta e uma ação envia o link:

```python
from tempest_fastapi_sdk.admin import (
    AdminModel,
    Lens,
    make_send_email_verification_action,
)
from tempest_fastapi_sdk.auth import UserAuthService

from src.db.models import UserModel


def user_admin(service: UserAuthService) -> AdminModel[UserModel]:
    """Painel de usuários com a lente e a ação de confirmação."""
    return AdminModel(
        model=UserModel,
        list_display=[UserModel.email, UserModel.email_verified_at],
        lenses=[Lens("Sem e-mail confirmado", filters={"email_verified_at": None})],
        actions=[make_send_email_verification_action(service)],
    )
```

## Confiar numa base antiga, sem prova

Se você já confia nas contas anteriores a uma data, marque de uma vez as
que estão ativas e sem confirmação:

```bash
tempest user trust-emails --created-before 2026-01-01 --without-proof
```

Sem `--without-proof` o comando recusa, a não ser com
`AUTH_ALLOW_UNPROVEN_EMAIL_VERIFICATION=true`.

!!! danger "Isso grava a mesma coluna que uma prova grava"
    Depois, nada distingue a conta marcada da conta confirmada. Quem cadastrou o
    e-mail de outra pessoa passa a tê-lo como confirmado e, com
    `AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL=true`, o primeiro login social do dono
    verdadeiro cai na conta dessa pessoa. Prefira o link.

## Recap

- `UserMailer` e `UserEmailNotificationChannel` aplicam a regra; `EmailUtils` não.
- Os e-mails que confirmam ou recuperam a conta saem sempre.
- Confirme as contas antigas **antes** de exigir a confirmação no login.

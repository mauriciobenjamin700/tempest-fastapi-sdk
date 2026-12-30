---
description: "Use antes de escrever ou revisar código de login, reset de senha, SMTP, OAuth ou migração de tabela de usuários legada; traz anti-padrões, símbolos do SDK e checklist de PR."
---

# Anti-padrões de autenticação e checklist de migração

Use este guia quando for implementar, revisar ou migrar fluxos de login,
recuperação de senha, e-mail transacional ou OAuth — tanto para revisão
humana quanto como contexto direto para agentes de IA. **Voltar ao
[índice do fluxo de auth](../auth-flow.md).**

## Erros comuns e o recurso pronto do SDK

| Erro comum (humano / IA) | Sintoma real em produção | Recurso pronto do SDK |
| --- | --- | --- |
| Dar `commit()` na nova senha ou token **antes** de enviar o e-mail | Quando o SMTP falha, o usuário fica trancado fora da conta e o link anterior já morreu | `UserAuthService` com `_issue_token_after_mail` (`auth/_service_mail.py` + `auth/_service_recovery.py`): envia o e-mail primeiro e só grava o token se o envio passar |
| Usar `smtplib` síncrono dentro de rotas `async def` | Bloqueia o event loop inteiro enquanto o servidor SMTP responde | `EmailUtils` (`[email]`): envio assíncrono via `aiosmtplib` |
| Confiar que `EmailStr` coloca o e-mail inteiro em minúsculas | `EmailStr` converte só o **domínio**; `"Joao@Gmail.COM"` vira `"Joao@gmail.com"` e quebra login/reset case-sensitive | `NormalizedEmail` (`tempest_fastapi_sdk.schemas`): aplica `.strip().lower()` antes da validação do `EmailStr` |
| Deixar `BaseSchema(str_strip_whitespace=True)` aplicar `.strip()` em senhas | JSON sofre `.strip()` silencioso enquanto path/query/form preservam espaços, causando falha intermitente de login | `PasswordStr` (`tempest_fastapi_sdk.schemas`): `Annotated[str, StringConstraints(strip_whitespace=False)]` |
| Trafegar senha, token ou e-mail em path parameter (`/recover-password/{email}`, `/user/{password}`) | Vazamento em logs de acesso do Nginx/proxy, histórico do navegador e quebra com `/`, `%`, `?` ou `#` | `check_sensitive_path_params(app.routes)` (`tempest_fastapi_sdk.checks`): sinaliza parâmetros sensíveis e `email` em rotas mutadoras |
| Reimplementar OAuth / Google Sign-In na mão e capturar `HTTPException` devolvendo `{"error": ...}` com `200` | Clientes tratam erro como sucesso e a resolução por e-mail não verificado abre takeover de conta | `login_with_oauth` / `authenticate_oauth` (`auth/_service_oauth.py`): chaveia em `(provider, subject)` e exige `email_verified is True` |
| Comparar `datetime.now()` naive com `exp` em UTC ou usar `passlib`/`crypt` | Tokens expiram 3 h antes/depois (fuso `UTC-3` vs `UTC`) e `passlib` quebra em Python/bcrypt recentes | `JWTUtils`, `PasswordUtils` e `utcnow()` (`tempest_fastapi_sdk.utils`) |
| Usar `SMTP_HOST=smtp.gmail.com` pessoal em produção | Limite diário, bloqueio automático e queda em spam sem alerta de deploy | `check_email_provider` (`tempest_fastapi_sdk.checks`, ID `email.W001`): avisa fora de modo debug |
| Migrar projeto legado sem checar `.env.example` nem env vars renomeadas | `extra="ignore"` engole typos em silêncio e deploy cai no default | `check_env_example(path, Settings)` (`tempest_fastapi_sdk.checks`) e `REMOVED_ENV_VARS` (`core/deprecation.py`) |

!!! warning "Nunca reimplemente reset de senha, SMTP ou OAuth do zero"
    Se o serviço usa `[auth]` / `[email]`, componha `UserAuthService` e
    `make_auth_router` em vez de escrever `/recover-password`, `/google-auth`
    ou chamadas `smtplib` manuais.

## Senhas e códigos temporários

1. **Nunca faça `.strip()` silencioso em senhas** — use `PasswordStr` em
   schemas de entrada e respeite o limite de **72 bytes UTF-8** do bcrypt
   (caracteres acentuados custam 2 bytes; emojis custam 4).
2. **Prefira link de uso único** (como `UserAuthService` já faz) em vez de
   enviar senha ou código temporário por e-mail. Se um fluxo legado exigir
   código digitável, use `generate_password(..., exclude_ambiguous=True)`
   (`tempest_fastapi_sdk.utils`) para omitir `I`, `l`, `1`, `O`, `0` e
   renderize o valor em fonte monoespaçada com `letter-spacing`.

## Migração de bancos legados com e-mails em mixed case

O SDK normaliza e-mails na escrita (`email.strip().lower()`). Ao adotar o
SDK sobre uma tabela `users` legada que já contém maiúsculas na parte local
(`Joao@gmail.com`), uma comparação `UserModel.email == normalized` não casa
as linhas antigas.

1. **Detecte duplicatas case-insensitive antes da migration:**

```sql
SELECT lower(trim(email)) AS normalized_email, count(*)
FROM users
GROUP BY lower(trim(email))
HAVING count(*) > 1;
```

2. **Normalize os registros existentes** após resolver eventuais duplicatas:

```sql
UPDATE users SET email = lower(trim(email))
WHERE email <> lower(trim(email));
```

3. **Adote índice único funcional** (PostgreSQL) ou consulte com
   `func.lower(UserModel.email) == normalized` durante a janela de transição:

```python
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


async def find_user_by_email(
    session: AsyncSession,
    user_model: type[object],
    email: str,
) -> object | None:
    """Exemplo de lookup case-insensitive durante migração legada."""
    normalized = email.strip().lower()
    email_col = getattr(user_model, "email")
    stmt = select(user_model).where(func.lower(email_col) == normalized)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()
```

## Checklist de revisão para PRs de autenticação

- [ ] Usa `UserAuthService` / `make_auth_router` (ou justifica o desvio no PR)?
- [ ] Nenhum segredo, senha, token ou e-mail (em rota mutadora) trafega em path parameter?
- [ ] Schemas de entrada usam `NormalizedEmail` para e-mail e `PasswordStr` para senha?
- [ ] Fluxo de recuperação envia o e-mail **antes** de gravar/invalidar o token (via `_issue_token_after_mail`)?
- [ ] Envio de e-mail usa `EmailUtils` assíncrono (sem `smtplib` bloqueante)?
- [ ] Comparações de expiração usam `utcnow()` timezone-aware (nunca `datetime.now()` naive)?
- [ ] Erros levantam subclasses de `AppException` com status HTTP correto (nunca `{"error": ...}` com `200`)?
- [ ] Em migração legada, verificou env vars renomeadas e duplicatas case-insensitive de e-mail?

## Recap

- `EmailStr` sozinho preserva maiúsculas na parte local — use `NormalizedEmail`.
- `BaseSchema` faz `.strip()` em `str` — proteja senhas com `PasswordStr`.
- `_issue_token_after_mail` evita trancar usuários quando o SMTP falha.
- Rode `check_sensitive_path_params`, `check_email_provider` e `check_env_example`
  para pegar vazamento em path, Gmail pessoal em produção e drift no `.env.example`.

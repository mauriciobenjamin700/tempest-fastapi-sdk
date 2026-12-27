---
description: "Use para listar e desbloquear chaves de throttle e rate limit no painel admin, com `BlockRegistry`, auditoria e aviso de processo único."
---

# Bloqueios — listar e desbloquear chaves ativas

Use para ver no painel quais contas, IPs ou chaves de rate limit estão bloqueadas e removê-las com CSRF, nonce de uso único e auditoria, ligando um `BlockRegistry`.

Parte da receita [Painel admin](../admin.md).

O `BlockRegistry` reúne em um só lugar os contadores de `AttemptThrottle` e de `RateLimitMiddleware` (em janela simples). Passado ao `make_admin_router`, ele monta a tela **Bloqueios** no menu lateral, com os throttles criados lá dentro já registrados.

```python
from fastapi import FastAPI

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.admin import AdminSite, UserModelAuthBackend, make_admin_router
from tempest_fastapi_sdk.api import RateLimitMiddleware
from tempest_fastapi_sdk.db import BaseAuditLogModel, BaseUserModel
from tempest_fastapi_sdk.db.audit import AuditRequestMixin
from tempest_fastapi_sdk.utils import AttemptThrottle, BlockKeyKindEnum, BlockRegistry


class UserModel(BaseUserModel):
    __tablename__ = "users"


class AuditLogModel(AuditRequestMixin, BaseAuditLogModel):
    __tablename__ = "audit_log"


def build_app(
    db: AsyncDatabaseManager,
    reset_throttle: AttemptThrottle,
    secret_key: str,
) -> FastAPI:
    app: FastAPI = FastAPI()
    blocks: BlockRegistry = BlockRegistry()
    blocks.add_throttle(
        "reset-password",
        reset_throttle,
        label="Reset de senha",
        kind=BlockKeyKindEnum.CUSTOM,
        prefix="reset:",
    )
    app.add_middleware(
        RateLimitMiddleware,
        name="public-api",
        max_requests=60,
        window_seconds=60.0,
        trusted_ip_header="x-real-ip",
        blocks=blocks,
    )
    app.include_router(
        make_admin_router(
            AdminSite(title="Ops", locale="pt-BR"),
            db=db,
            auth_backend=UserModelAuthBackend(UserModel),
            secret_key=secret_key,
            trusted_ip_header="x-real-ip",
            blocks=blocks,
            blocks_audit_model=AuditLogModel,
        )
    )
    return app
```

Sem `blocks=`, nenhuma rota nem link é montado (`GET /admin/blocks` responde `404`). Com `blocks=`, duas rotas passam a existir, protegidas por `AdminSurfaceEnum.BLOCKS`:

| Rota | O que faz |
| --- | --- |
| `GET /admin/blocks` | lista cada fonte registrada, erros de leitura e chaves bloqueadas |
| `POST /admin/blocks/release` | desbloqueia uma chave com CSRF, nonce de uso único e redireciona `303` |

## O que é registrado sozinho

Cada factory aceita `blocks: BlockRegistry | None = None` e registra os throttles **resolvidos** que estiverem ativos, sempre com o prefixo da fonte para isolar namespaces compartilhados no Redis:

| Onde | Fontes registradas | Prefixo | Tipo (`BlockKeyKindEnum`) |
| --- | --- | --- | --- |
| `make_admin_router` | `admin-login`, `admin-login-ip`, `admin-mfa` | `login:`, `admin-login-ip:`, `admin-mfa:` | `IDENTIFIER`, `IP`, `ACCOUNT` |
| `make_auth_router` | `auth-login`, `auth-login-ip`, `auth-mfa`, `auth-signup` | `login:`, `login-ip:`, `mfa:`, `signup:` | `IDENTIFIER`, `IP`, `ACCOUNT`, `IP` |
| `make_auth_pages_router` | `auth-pages-login`, `auth-pages-login-ip`, `auth-pages-mfa`, `auth-pages-signup`, `auth-pages-activation` | `login:`, `login-ip:`, `mfa:`, `signup-page:`, `activation-page:` | `IDENTIFIER`, `IP`, `ACCOUNT`, `IP`, `IP` |
| `RateLimitMiddleware` | `<name>` | `<name>:` | `IP` (ou `CUSTOM` com `key_func=`) |
| `HoneypotBanMiddleware` | `honeypot` (`blocks_name=`) | — (lista de bans) | `IP` |

Registrar o mesmo `name` de novo substitui a entrada anterior, então reconstruir a pilha de middlewares não duplica fontes.

As fontes padrão do SDK já saem com rótulo traduzido conforme o `locale` do `AdminSite` (por exemplo, `auth-login` → `"Login do app (por conta)"` em `pt-BR`). Para renomear qualquer fonte, use `BlockRegistry(labels={...})`, `blocks.set_label(name, label)`, `RateLimitMiddleware(blocks_label=...)` ou `HoneypotBanMiddleware(blocks_label=...)`.

### IPs banidos pelo honeypot

Passe `blocks=blocks` ao `HoneypotBanMiddleware` para listar e desbloquear os IPs banidos na mesma tela. O store precisa implementar o protocolo opcional `BanListingStore` (`banned(max_keys=)` e `unban(ip)`) — `MemoryBanStore` e `RedisBanStore` já implementam; stores próprios sem esses métodos continuam funcionando no middleware e aparecem com erro na listagem.

A tabela mostra o IP, o motivo (caminho sondado, com credenciais de URL redigidas e escapado como HTML) e o tempo restante; a coluna **Tentativas / limite** exibe `—`. Os bans mais novos aparecem primeiro quando o limite de 500 chaves corta a lista.

!!! warning "Operador banido não abre o painel"
    Se o painel estiver atrás do mesmo `HoneypotBanMiddleware`, um IP banido recebe `403` também em `/admin/blocks`. Para desbloquear a si mesmo, apague a chave direto no Redis (ou acesse de outro IP).

## Contas legíveis e auditoria

As chaves de login por conta guardam apenas o SHA-256 do identificador (`login:<hash>`). Quando existe ao menos uma chave `IDENTIFIER` bloqueada, a tela chama `auth_backend.resolve_login_keys(session, keys)`. O `UserModelAuthBackend` lê apenas a coluna `email` em lotes de 500 e para assim que encontra todas. Uma chave sem conta faz a leitura passar por todos os e-mails, a cada abertura da tela, e a linha exibe `"identificador sem conta (<prefixo do hash>)"`.

Com `blocks_audit_model=`, o painel grava uma linha `EVENT` (`ADMIN_BLOCK_RELEASED_EVENT`) **antes** de chamar `blocks.release(source, key)`, contendo o operador, a fonte e a chave bruta — nunca o e-mail resolvido. Se o commit da auditoria falhar, o desbloqueio não roda.

Essa linha registra o pedido, não o resultado. Se o backend falhar ou a chave continuar bloqueada, uma segunda linha `ADMIN_BLOCK_RELEASE_FAILED_EVENT` é gravada em seguida, com o motivo em `context["reason"]`. Para saber o que foi de fato liberado, leia os dois eventos.

Cada tentativa de desbloqueio também vai para o logger, com o id do operador, a fonte, a chave bruta e o resultado: `logger.info`, ou `logger.exception` quando o backend levanta.

!!! note "Até 500 chaves por fonte"
    A tela lista no máximo 500 chaves bloqueadas de cada fonte, e só desbloqueia as que lista. Para outra chave, chame `reset(key)` no próprio `AttemptThrottle` ou store.

## Aviso de processo único

!!! warning "Store em memória com mais de um worker"
    Com `InMemoryThrottleBackend` ou `MemoryRateLimitStore`, cada worker mantém os próprios contadores. A página exibe um aviso quando qualquer fonte é local ao processo: com mais de um worker, a lista e o desbloqueio valem apenas no processo que atendeu a requisição. Em Redis (`RedisRateLimitStore` ou `AttemptThrottle` com Redis), valem para todos os workers.

!!! note "Erros não viram lista vazia"
    Se uma fonte falhar ou o backend não suportar enumeração (`scan_iter` / `BlockListingStore`), o erro aparece no topo da página para aquela fonte, mesmo com `fail_open=True`. As demais fontes continuam sendo exibidas.

## Recap

- `BlockRegistry` centraliza throttles e stores de rate limit sem importar FastAPI.
- `make_admin_router(blocks=...)` monta `GET /admin/blocks` e `POST /admin/blocks/release`, com o acesso decidido pela `surface_policy` (`AdminSurfaceEnum.BLOCKS`); só com `access_policy` configurada, a tela é recusada.
- `blocks_audit_model=` grava o pedido antes do desbloqueio, e uma segunda linha se ele falhar, sempre com a chave bruta e nunca com o e-mail resolvido.
- `RateLimitMiddleware(blocks=...)` exige `name=` e recusa `policy=`.

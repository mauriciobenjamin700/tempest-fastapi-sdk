---
description: "Use para ligar e desligar funcionalidade sem redeploy com `FeatureFlags`; cobre backends em memória, env e Redis e a dependência que protege rotas."
---

# Feature flags

Ligue e desligue funcionalidades **sem redeploy**: rollouts graduais, kill-switches, beta por trás de um flag. O SDK traz um serviço `FeatureFlags` sobre backends plugáveis (env estático, Redis em runtime, ou os dois em camadas) e uma dependência FastAPI que protege rotas.

!!! info "`FeatureFlags` e os backends vêm do `tempest-common`"
    `FeatureFlags` e os backends de memória, ambiente, Redis e composto são definidos no [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/flags/) e reexportados em `tempest_fastapi_sdk.flags`. A dependência `make_flag_dependency` (FastAPI) fica no SDK.

## Começo rápido

```python
import asyncio

from tempest_fastapi_sdk.flags import FeatureFlags, MemoryFeatureFlagBackend

flags = FeatureFlags(MemoryFeatureFlagBackend({"new_checkout": True}))


async def main() -> None:
    """Run this example."""
    if await flags.is_enabled("new_checkout"):
        ...                                                       # caminho novo


asyncio.run(main())
```

`is_enabled(name)` devolve o valor do flag, ou o `default` do serviço (`False`) quando o flag não existe. Passe `default=True` por chamada para inverter isso pontualmente. Toggle com `enable` / `disable` / `set`, e liste tudo com `all()`.

## Backends

| Backend | Quando usar |
| --- | --- |
| `MemoryFeatureFlagBackend(initial=...)` | Testes e dev (em processo). |
| `EnvFeatureFlagBackend(prefix="FEATURE_")` | Config **estática** — `new_checkout` lê `FEATURE_NEW_CHECKOUT`. Read-only (`set` levanta). |
| `RedisFeatureFlagBackend(redis_client, key="feature_flags")` | Toggle em **runtime**, compartilhado entre réplicas (um hash Redis). |
| `CompositeFeatureFlagBackend([redis, env])` | Camadas: o override do Redis vence o default do env. |

!!! info "Valores aceitos como verdadeiros"
    `1`, `true`, `yes`, `on`, `t`, `y` (case-insensitive) viram `True`; qualquer outra coisa é `False`. Vale para env e Redis.

### Produção: Redis sobre env

O padrão recomendado usa o env como default estático (versionado no deploy) e o Redis como override de runtime (o time liga/desliga sem subir release):

```python
from redis.asyncio import Redis

from tempest_fastapi_sdk.flags import (
    CompositeFeatureFlagBackend,
    EnvFeatureFlagBackend,
    FeatureFlags,
    RedisFeatureFlagBackend,
)


def build_flags(redis: Redis) -> FeatureFlags:
    """Monta o serviço de flags com override Redis sobre default de env.

    Args:
        redis (Redis): Cliente async de Redis conectado.

    Returns:
        FeatureFlags: O serviço pronto para injetar.
    """
    backend = CompositeFeatureFlagBackend(
        [
            RedisFeatureFlagBackend(redis, key="feature_flags"),  # runtime
            EnvFeatureFlagBackend(prefix="FEATURE_"),             # default
        ]
    )
    return FeatureFlags(backend)
```

## Protegendo uma rota

`make_flag_dependency(flags, name)` devolve uma dependência async que deixa a rota passar só quando o flag está ligado. Caso contrário levanta `AppException` no envelope do SDK — `404` por padrão, para a feature simplesmente "não existir":

```python
from fastapi import APIRouter, Depends

from tempest_fastapi_sdk.flags import make_flag_dependency

from src.api.dependencies.resources import get_flags

router = APIRouter()
flags = get_flags()


@router.get(
    "/checkout/v2",
    dependencies=[Depends(make_flag_dependency(flags, "new_checkout"))],
)
async def checkout_v2() -> dict[str, bool]:
    """Só responde quando ``new_checkout`` está ligado."""
    return {"ok": True}
```

Para um **kill-switch** de algo legado, inverta o gate com `enabled=False` (a rota só responde enquanto o flag está desligado):

```python
from fastapi import APIRouter, Depends

from tempest_fastapi_sdk.flags import (
    EnvFeatureFlagBackend,
    FeatureFlags,
    make_flag_dependency,
)

flags = FeatureFlags(EnvFeatureFlagBackend())

router = APIRouter()


@router.get(
    "/legacy",
    dependencies=[
        Depends(make_flag_dependency(flags, "legacy_disabled", enabled=False)),
    ],
)
async def legacy() -> dict[str, bool]:
    """Para de responder no instante em que ``legacy_disabled`` é ligado."""
    return {"ok": True}
```

`status_code`, `detail` e `code` são configuráveis — use `status_code=403` quando quiser sinalizar "existe mas é proibido" em vez de esconder com `404`.

!!! note "O gate responde antes do erro do FastAPI"
    O FastAPI lê e decodifica o corpo **antes** de resolver as dependências. Sem cuidado, uma rota desligada responderia `422 json_invalid` a um JSON malformado, `400` a um multipart quebrado, `405` a um método errado e `401` a uma dependência de auth declarada antes do gate — e cada um revela que a rota existe. Com `register_exception_handlers` instalado, os handlers de `HTTPException` e de `RequestValidationError` checam os gates da rota casada primeiro e respondem o erro do gate quando ele falha: a rota desligada responde o mesmo `404` (ou o `status_code` configurado) qualquer que seja o corpo. Com o flag ligado, os erros do FastAPI saem como antes.

## Recapitulando

- `FeatureFlags(backend, default=False)` — `is_enabled` / `enable` / `disable` / `set` / `all`.
- Backends: `Memory` (dev), `Env` (estático read-only), `Redis` (runtime), `Composite` (camadas).
- `make_flag_dependency(flags, name, enabled=True, status_code=404)` protege rotas.
- Override Redis sobre default de env é o padrão de produção — toggle sem redeploy.

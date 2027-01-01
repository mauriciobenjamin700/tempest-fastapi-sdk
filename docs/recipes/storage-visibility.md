---
description: "Use para conferir se o bucket privado nega leitura anônima e o público permite; contém a CLI, a trava no startup e o check de readiness."
---

# Storage: conferir bucket privado

Use quando o bucket guarda arquivo sensível (documento, contrato) entregue só
por URL pré-assinada. Se a policy do bucket no storage libera leitura anônima,
nada falha: o upload funciona, a URL assinada abre, e basta apagar a query
string dela para ler o arquivo sem assinatura.

A sonda mede isso em cada bucket: grava um objeto pequeno em
`.tempest-probe/<uuid>`, busca **sem assinatura** no mesmo endereço das URLs
pré-assinadas e apaga o objeto, com ou sem erro no caminho.

| Bucket | `200` com o objeto | `401` / `403` | Outra resposta, ou nenhuma |
| --- | --- | --- | --- |
| privado | exposto | ok | não verificado |
| em `STORAGE_PUBLIC_BUCKETS` | ok | negado | não verificado |

A sonda cobre todo bucket que as settings nomeiam:

- `STORAGE_DEFAULT_BUCKET`;
- os de `STORAGE_BUCKET_CREDENTIALS` e de `STORAGE_PUBLIC_BUCKETS`;
- os de `STORAGE_VISIBILITY_BUCKETS`;
- `BACKUP_BUCKET`, com `BackupSettings` na mesma classe e `BACKUP_ENABLED=true`. Ele é
  sempre esperado privado.

!!! warning "Uma credencial só para todos os buckets? Liste os privados"
    Sem `STORAGE_BUCKET_CREDENTIALS`, nada conta ao SDK que o bucket `documents` existe,
    e ele fica fora da conferência sem aviso. Declare:
    `STORAGE_VISIBILITY_BUCKETS='["documents"]'`.

O bucket padrão é opcional enquanto você não o define. Se o serviço não usa `uploads`, e
a gravação nele responde `NoSuchBucket` ou `AccessDenied`, a linha sai como `skip` e não
reprova. Definido por você, ou citado em outra variável, ele volta a ser cobrado.

Um `200` com outro conteúdo (a página de um proxy, o `index.html` de um SPA)
conta como não verificado: quem respondeu não foi o bucket.

## No deploy

Use a CLI como trava. Ela sai com código 1 se algum bucket não estiver ok:

```bash
tempest storage check --visibility                        # todos os buckets das settings
tempest storage check --visibility -b documents -b images # só estes
tempest storage check --expect-private --bucket documents # ignora STORAGE_PUBLIC_BUCKETS
tempest storage check --expect-public --bucket images
```

```text
error: bucket 'documents' (declared private): unsigned GET -> 200, anyone with an object's URL can read it without a signature
ok: bucket 'images' (declared public): unsigned GET -> 200, as declared
skip: bucket 'uploads' (declared private): unsigned GET -> no answer, not in use: writing the probe object failed with StorageException (AccessDenied)
```

## No startup

Para o serviço se recusar a subir, ligue a flag e chame a conferência no
`lifespan`:

```bash
ENV=production
STORAGE_PUBLIC_BUCKETS='["images"]'
STORAGE_VISIBILITY_BUCKETS='["documents"]'
STORAGE_VERIFY_VISIBILITY=true
```

```python
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.api import make_health_router
from tempest_fastapi_sdk.settings import EnvironmentSettings, StorageSettings
from tempest_fastapi_sdk.storage import make_bucket_visibility_check


class Settings(EnvironmentSettings, StorageSettings):
    """Settings do serviço."""


settings = Settings()
storage = settings.build_storage_client()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    """Confere os buckets antes de servir tráfego."""
    await storage.ensure_bucket("documents")
    await storage.ensure_bucket("images")
    await settings.verify_storage_visibility(storage)
    yield


app = FastAPI(lifespan=lifespan)
app.include_router(
    make_health_router(
        checks={
            "storage_visibility": make_bucket_visibility_check(
                storage, **settings.visibility_kwargs()
            )
        }
    )
)
```

Com `ENV=production`, bucket privado exposto levanta `StorageVisibilityError` e
o serviço não sobe. Os outros problemas saem no log como `ERROR` e não impedem
o boot: bucket público que nega leitura, e bucket que não deu para verificar. O
projeto criado por `tempest new` com o extra `[s3]` já traz a chamada.

O check de readiness é opcional. Ele repete a sonda a cada 5 minutos
(`interval=`) e só reprova com bucket privado exposto. Passe
`**settings.visibility_kwargs()`: sem isso ele conhece só os buckets do cliente, e os de
`STORAGE_VISIBILITY_BUCKETS` e o de backup ficam de fora.

!!! warning "A flag sozinha não faz nada"
    `STORAGE_VERIFY_VISIBILITY=true` só vale se o app chamar
    `verify_storage_visibility()`. Com `STORAGE_BACKEND=local` ou
    `STORAGE_ENABLED=false` a chamada não sonda nada.

## Limites

O que a sonda exige e o que ela não vê:

- A credencial do bucket precisa gravar e apagar em `.tempest-probe/`. Se o
  apagar for recusado, o objeto fica e a chave dele sai no log.
- A sonda vê só esse prefixo. Policy que libera apenas `fotos/*` passa.
- O servidor precisa alcançar o endpoint público. Se não alcança, o bucket sai
  como não verificado.
- Um `401` ou `403` conta como bucket fechado, venha de onde vier. Se um proxy ou
  WAF na frente do storage recusou o pedido, o bucket pode estar aberto por outro
  endereço: sonde também o endereço direto.

## Recap

- Bucket privado aberto não dá erro nenhum; só um GET sem assinatura mostra.
- Com uma credencial só, `STORAGE_VISIBILITY_BUCKETS` diz quais são os buckets privados.
- No deploy, `tempest storage check --visibility` sai com código 1 em divergência.
- No startup, `STORAGE_VERIFY_VISIBILITY=true` mais a chamada no `lifespan`
  impede o boot em produção com bucket privado exposto.
- O cliente e as `STORAGE_*` estão em [Storage (S3)](storage.md).

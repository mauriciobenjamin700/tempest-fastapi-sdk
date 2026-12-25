# File store unificado — `FileStoreUtils`

Guardar um arquivo, servir de volta e assinar uma URL temporária normalmente
exige orquestrar **três** peças na mão: `UploadUtils` (validar + gravar),
`DownloadUtils` (servir bytes pela API) e o cliente de storage (URLs
presigned). `FileStoreUtils` embrulha as três atrás de **um objeto**, com
**uma configuração**, apontando pro **mesmo backend de storage**.

!!! tip "Quando usar"
    Use `FileStoreUtils` quando o serviço **grava e serve** os mesmos
    arquivos. Se você só precisa de uma metade (só upload, ou só download),
    `UploadUtils` / `DownloadUtils` avulsos continuam disponíveis — o
    `FileStoreUtils` só junta as duas com o backend compartilhado.

Requer o extra `[upload]` para disco local e `[s3]` para S3.

## O básico — disco local

O backend é escolhido **uma vez no construtor**: passe uma pasta para gravar
em disco local.

```python
from fastapi import APIRouter, UploadFile
from starlette.responses import Response

from tempest_fastapi_sdk.utils import FileStoreUtils

router = APIRouter()
store = FileStoreUtils("var/uploads", max_size_bytes=10 * 1024 * 1024)


@router.post("/files")
async def upload(file: UploadFile) -> dict[str, str]:
    """Valida e grava; devolve a key (relativa ao base dir)."""
    key = await store.save(file)
    return {"key": str(key)}


@router.get("/files/{key}")
async def download(key: str) -> Response:
    """Serve o arquivo de volta pela própria API."""
    return await store.download(key)
```

O mesmo objeto `store` grava (`save`), serve (`download`), apaga (`delete`),
checa existência (`exists`) e troca (`replace`) — sem instanciar mais nada.

## S3 — troca só o `source`

Passe um `AsyncS3Client` no lugar da pasta. Nada mais no seu código muda:

```python
import asyncio

from fastapi import UploadFile

from tempest_fastapi_sdk.storage import AsyncS3Client
from tempest_fastapi_sdk.utils import FileStoreUtils

file: UploadFile = ...  # comes from the endpoint signature


s3 = AsyncS3Client(
    endpoint="minio:9000",
    access_key="...",
    secret_key="...",
    default_bucket="avatars",
)
store = FileStoreUtils(s3, max_size_bytes=5 * 1024 * 1024)


async def main() -> None:
    """Run this example."""
    key = await store.save(file, subdir="users/42")   # grava no bucket
    url = await store.presigned_get_url(str(key))       # URL assinada de leitura


asyncio.run(main())
```

!!! info "Bucket"
    Para mirar um bucket específico, configure o `default_bucket` do
    `AsyncS3Client` — as duas metades (upload e download) leem dele.

## O backend escolhido por configuração

Use quando o serviço roda em disco local no desenvolvimento e em S3 em
produção. `FileStoreUtils` aceita qualquer `ObjectStorageClient`, então passe
direto o cliente que o `STORAGE_BACKEND` escolhe:

```python
from tempest_fastapi_sdk.utils import FileStoreUtils

from src.core.settings import settings

store: FileStoreUtils = FileStoreUtils(settings.build_storage_client())
```

Gravar, servir, apagar e assinar URL funcionam igual com o
[`LocalObjectStorageClient`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/local-storage.md) e com o `AsyncS3Client`. Crie o
bucket na partida com `ensure_bucket()`, que existe nos dois:

```python
import asyncio

from tempest_fastapi_sdk.storage import ObjectStorageClient

from src.core.settings import settings

client: ObjectStorageClient = settings.build_storage_client()


async def main() -> None:
    """Cria o bucket padrão, se ele ainda não existir."""
    await client.ensure_bucket()


asyncio.run(main())
```

!!! note "Duas diferenças entre os clientes"
    - `delete` de um arquivo que não existe devolve `False` no cliente local e
      `True` no S3, que responde igual nos dois casos.
    - No S3, `save` monta o arquivo em memória antes de enviar. Os outros
      clientes recebem o upload em stream.

`UploadUtils` e `DownloadUtils` aceitam os mesmos clientes. Arquivo que não
existe vira `404` (`STORAGE_OBJECT_NOT_FOUND`) em qualquer um deles.

## URLs presigned

Com um cliente de storage, `FileStoreUtils` expõe os dois atalhos de presign — deixe o
cliente baixar/subir direto do S3, sem passar os bytes pela sua API. Com o
`LocalObjectStorageClient`, o link abre as
[rotas assinadas](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/local-storage.md#servindo-os-links-pela-api) do próprio app:

```python
import asyncio
from datetime import timedelta

from tempest_fastapi_sdk.storage import AsyncS3Client
from tempest_fastapi_sdk.utils import FileStoreUtils

key = "users/42/ana.png"

s3 = AsyncS3Client(
    endpoint="minio:9000",
    access_key="...",
    secret_key="...",
    default_bucket="avatars",
    region="us-east-1",
)
store = FileStoreUtils(s3)


async def main() -> None:
    """Run this example."""
    get_url = await store.presigned_get_url(key, expires=timedelta(hours=1))
    put_url = await store.presigned_put_url(key, expires=timedelta(minutes=15))


asyncio.run(main())
```

!!! note "Uma pasta devolve `None`"
    Uma pasta (`FileStoreUtils("var/uploads")`) não tem quem assine, então `presigned_get_url` e
    `presigned_put_url` retornam `None` — o mesmo call site funciona pros dois
    casos, sem `if backend == ...`.

!!! tip "Muitas chaves de uma vez *(v0.133.0+)*"
    `presigned_get_url` assina **uma** chave. Para uma página inteira (uma chave
    por linha), use o cliente S3 por baixo — `store.client.presigned_get_urls([...])`
    (ver [Operações em lote](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/storage.md#operacoes-em-lote-presign-upload-download-v01330))
    — que dispara o fan-out concorrente e devolve um `dict` chave→URL. Num
    **serviço**, o atalho é o [`file_urls`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/stored-files.md#uma-pagina-inteira-file_urls-v01330)
    do `StoredFileServiceMixin`.

## Validação

A validação (tamanho, extensão, MIME, magic bytes, `content_validator`) é a do
`UploadUtils` — configurada no construtor e aplicada **antes** de qualquer byte
ir pro backend:

```python
from tempest_fastapi_sdk.utils import FileStoreUtils


store = FileStoreUtils(
    "var/uploads",
    max_size_bytes=5 * 1024 * 1024,
    allowed_extensions={"png", "jpg", "jpeg"},
    allowed_mimetypes={"image/png", "image/jpeg"},
    verify_magic_bytes=True,
)
```

!!! tip "Conjunto vazio e `0` desligam a checagem"
    `allowed_extensions=set()`, `allowed_mimetypes=set()` e `max_size_bytes=0`
    valem o mesmo que `None`: **sem restrição**. É o contrato do
    `UploadSettings` (`UPLOAD_ALLOWED_EXTENSIONS` vazio = qualquer extensão,
    `UPLOAD_MAX_SIZE_BYTES=0` desliga o limite), então os defaults do mixin
    passados por `**settings.upload_kwargs()` aceitam qualquer arquivo em vez
    de recusar tudo com 415.

## Trocar um arquivo (avatar / anexo)

`replace` grava o novo **primeiro** (um erro de validação deixa o antigo
intacto), depois apaga o antigo — pelo mesmo backend:

```python
from fastapi import UploadFile

from tempest_fastapi_sdk.utils import FileStoreUtils

from src.db.models import UserModel

store = FileStoreUtils(source="./uploads")


async def change_avatar(user: UserModel, file: UploadFile) -> None:
    """Troca o avatar: grava o novo e só então apaga o antigo.

    Args:
        user (UserModel): O usuário já carregado (ex.: `current_user`).
        file (UploadFile): O arquivo vindo da assinatura do endpoint.
    """
    new_key = await store.replace(user.avatar_key, file, filename=f"{user.id}.png")
    user.avatar_key = str(new_key)
```

## Escape hatches

As peças internas continuam acessíveis quando você precisa do controle fino:

```python
from tempest_fastapi_sdk.utils import FileStoreUtils

store = FileStoreUtils(source="./uploads")


store.uploader     # UploadUtils     — save/replace/delete/validate
store.downloader   # DownloadUtils   — download/file_response/stream/resolve
store.backend      # UploadStorage   — write_stream/delete/exists/presigned_url
store.object_client  # ObjectStorageClient | None — o cliente passado; None com pasta
store.client       # AsyncS3Client | None  — o mesmo, só quando ele é S3
```

## Recap

- `FileStoreUtils(source, ...)` — **um** objeto para gravar, servir e assinar.
- `source` é pasta, `AsyncS3Client`, `LocalObjectStorageClient` ou qualquer
  `ObjectStorageClient`; o resto do código não muda.
- Um único backend `UploadStorage` é construído e **compartilhado** com a
  metade de upload; com um cliente, o **mesmo** objeto vai pra metade de download
  (pool de conexão compartilhado).
- Presign vem do cliente de storage — com uma pasta devolve `None`, mantendo o
  call site uniforme.
- Precisa de só uma metade? `UploadUtils` / `DownloadUtils` seguem avulsos.

---
description: "Use para dizer em que bucket mora cada caminho salvo no banco, copiar arquivos entre disco e S3 e achar caminho sem arquivo; contém `StoredPathLayout` e `tempest storage copy`."
---

# Storage: copiar, migrar e auditar

O banco guarda `/documents/rg.pdf`. Esta página mostra como descobrir o bucket
e o link desse caminho sem escrever o mapeamento à mão, como levar os arquivos
do disco para o S3 (e de volta) e como achar o caminho que ficou sem arquivo.

O núcleo vem do [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/)
e funciona sobre qualquer `ObjectStorageClient`: `AsyncS3Client`,
`BucketRoutedS3Client` e `LocalObjectStorageClient`.

## Declarando os tipos de arquivo

Use quando a tabela guarda um caminho e o código precisa saber em qual bucket
ele está e se é público. Declare cada tipo uma vez:

```python
# src/core/storage.py
from tempest_fastapi_sdk.storage import StoredPathKind, StoredPathLayout

from src.core.settings import settings

layout: StoredPathLayout = StoredPathLayout(
    settings.build_storage_client(),
    {
        "images": StoredPathKind(
            path_prefix="/images/",
            bucket="images",
            public_base_url="https://cdn.example.com/images",
        ),
        "documents": StoredPathKind(path_prefix="/documents/", bucket="documents"),
    },
)
```

`path_prefix` é o começo do caminho gravado no banco. Com `public_base_url`, o
tipo é público; sem ele, é privado e só abre com link assinado.

Sem CDN, a URL pública é a do próprio storage. Liste o bucket em
`STORAGE_PUBLIC_BUCKETS` e deixe as settings montarem o layout *(v1.15.0+)*:

```python
from tempest_fastapi_sdk.settings import StorageSettings
from tempest_fastapi_sdk.storage import StoredPathKind, StoredPathLayout

settings: StorageSettings = StorageSettings(
    STORAGE_PUBLIC_ENDPOINT="https://storage.example.com",
    STORAGE_PUBLIC_BUCKETS=["images"],
)
layout: StoredPathLayout = settings.build_stored_path_layout(
    {"images": StoredPathKind(path_prefix="/images/", bucket="images")}
)
print(layout.public_url("/images/ana.png"))
```

```text
https://storage.example.com/images/ana.png
```

O endereço é o mesmo das URLs pré-assinadas. Para pedir só ele, use
`settings.storage_public_bucket_url("images")`. Com `STORAGE_BACKEND=local` a
resposta é `None` e o tipo fica privado. Um `public_base_url` declarado por você
não é trocado.

Agora o caminho responde sozinho:

```python
import asyncio
from datetime import timedelta

from src.core.storage import layout


async def main() -> None:
    """Salva um documento e pergunta por ele."""
    await layout.ensure_buckets()
    path: str = await layout.save("documents", b"%PDF-1.7", "application/pdf")
    print(path)
    print(layout.bucket_of(path), layout.key_of(path))
    print(await layout.link(path, timedelta(minutes=10)))
    print(layout.public_url("/images/ana.png"))
    print(await layout.find_missing([path, "/images/ana.png"]))


asyncio.run(main())
```

```text
/documents/b084ddcbf4824eceb800de074d00ea0c.pdf
documents b084ddcbf4824eceb800de074d00ea0c.pdf
http://127.0.0.1:9000/documents/b084ddcbf4824eceb800de074d00ea0c.pdf?X-Amz-Algorithm=...
https://cdn.example.com/images/ana.png
['/images/ana.png']
```

- `ensure_buckets()` cria os buckets que faltam. Chame na partida do serviço.
- `save()` devolve o caminho para gravar na coluna.
- `link()` é para tipo privado; `public_url()`, para tipo público. Pedir a URL
  pública de um tipo privado levanta `ValueError`.
- `find_missing()` lista cada bucket **uma vez**, com qualquer número de
  caminhos.
- Coluna que também guarda valor de fora, como a foto do provedor de login:
  `find_kind(path)` devolve `None` em vez de levantar, e
  `find_missing(paths, skip_unmatched=True)` ignora esse valor.
- Uma chave insegura, como `/documents/../x`, levanta `ValueError`.

!!! warning "`ensure_buckets()` não abre o bucket"
    Ele não configura política de acesso. Tornar público o bucket por trás do
    `public_base_url` é com quem opera o storage.

## Copiando entre disco e S3

Use quando o projeto troca de backend. O banco guarda a chave, não a URL, então
copiar os objetos e trocar `STORAGE_BACKEND` é a migração inteira.

```console
$ tempest storage copy s3:documents local:documents --dry-run
s3:documents -> local:documents
would copy 1 object(s), 8 byte(s); skipped 0 already at the target
  b084ddcbf4824eceb800de074d00ea0c.pdf
$ tempest storage copy s3:documents local:documents
s3:documents -> local:documents
copied 1 object(s), 8 byte(s); skipped 0 already at the target
  b084ddcbf4824eceb800de074d00ea0c.pdf
$ tempest storage copy s3:documents local:documents
s3:documents -> local:documents
copied 0 object(s), 0 byte(s); skipped 1 already at the target
```

Origem e destino são sempre explícitos: `s3`, `local`, `s3:<bucket>` ou
`local:<bucket>`. Sem bucket, vale o `STORAGE_DEFAULT_BUCKET`. `s3` lê as
variáveis `STORAGE_*` e `local` as `STORAGE_LOCAL_*`, qualquer que seja o
`STORAGE_BACKEND`.

!!! info "Credencial não vai na linha de comando"
    Endpoint, chave e segredo saem das settings do projeto. O comando só aceita
    o nome do backend e do bucket, então nenhum segredo fica no histórico do
    shell.

O que a cópia garante:

- a origem só é lida;
- cada objeto é lido de volta do destino e comparado por SHA-256; se divergir, o
  comando sai com código 1, dá o nome da chave e a cópia ruim é apagada;
- `Content-Type` e metadados do usuário vão junto;
- rodar de novo continua de onde parou: a chave que já está no destino com o
  mesmo tamanho é pulada;
- objeto grande não fica inteiro na memória.

| Opção | O que faz |
| --- | --- |
| `--dry-run` | compara os dois lados e não escreve nada, nem o bucket |
| `--prefix` / `-p` | só as chaves que começam com isto |
| `--compare-content` | pula só o que tem os mesmos bytes, não apenas o mesmo tamanho; lê os dois lados |

!!! tip "Um bucket por vez"
    Com vários buckets, rode uma vez para cada. Os dois lados `s3` são o mesmo
    servidor; para copiar entre dois servidores, use a função com dois
    `AsyncS3Client`.

!!! warning "Arquivo reescrito com o mesmo tamanho"
    O critério padrão é o tamanho. Se um arquivo foi trocado por outro de mesmo
    tamanho entre duas rodadas, use `--compare-content`. Faça o mesmo se o
    processo anterior foi morto no meio de um objeto.

### No código

O mesmo, sem o CLI:

```python
import asyncio

from tempest_fastapi_sdk.storage import (
    AsyncS3Client,
    LocalObjectStorageClient,
    StorageCopyReport,
    copy_storage,
)

from src.core.settings import settings


async def main() -> None:
    """Mostra o que seria copiado do disco para o S3."""
    source = LocalObjectStorageClient(**settings.local_storage_kwargs())
    async with AsyncS3Client(**settings.storage_kwargs()) as target:
        report: StorageCopyReport = await copy_storage(source, target, dry_run=True)
    print(report.render())


asyncio.run(main())
```

Uma divergência levanta `StorageIntegrityException`, com a chave em
`failed_keys`.

## Migrando uma pasta comum

Use quando os arquivos foram gravados direto no disco, sem o cliente do SDK. A
chave é o caminho relativo à pasta e o `Content-Type` sai do nome do arquivo:

```console
$ tempest storage migrate-dir legado s3:documents
legado -> s3:documents
copied 2 object(s), 5 byte(s); skipped 0 already at the target
  2026/a.txt
  b.txt
```

É a mesma cópia, com as mesmas opções e garantias. Link simbólico não é
seguido.

!!! note "A pasta do `LocalObjectStorageClient` é outra coisa"
    `STORAGE_LOCAL_DIR` tem layout próprio, com metadados e talvez cifra. Para
    ela, use `tempest storage copy local ...`. O `migrate-dir` recusa copiar o
    store para dentro dele mesmo.

## Auditando os caminhos do banco

Use depois de uma migração, ou num job periódico, para achar linha que aponta
para arquivo que não existe:

```console
$ tempest storage audit --layout src.core.storage:layout \
    --column src.db.models:UserModel.photo_path \
    --column src.db.models:UserModel.document_path
missing /images/ana.png
unmatched /avatars/x.png
s3: 2 path(s) checked, 1 missing, 1 unmatched
```

- `missing`: o objeto não está no bucket.
- `unmatched`: nenhum tipo declarado resolve o caminho.

`--layout` aceita o `StoredPathLayout`, um `dict` de `StoredPathKind` ou uma
função sem argumentos que devolva um deles. Só a declaração é usada: o comando
monta o próprio cliente. `--column` pode repetir, e `NULL` ou texto vazio não
conta. O banco é o do `DATABASE_URL`.

O comando só lê. Sai com código 1 se achou algum caminho dos dois tipos, então
serve de checagem num script.

!!! tip "Confira antes de virar a chave"
    `--store local` ou `--store s3` escolhe onde procurar. Copie, audite o
    destino e só então troque o `STORAGE_BACKEND`.

## Recap

- `StoredPathLayout` diz o bucket, a chave e o link de um caminho salvo.
- `tempest storage copy <origem> <destino>` copia um bucket, conferindo cada
  objeto; rode primeiro com `--dry-run`.
- `tempest storage migrate-dir <pasta> <destino>` faz o mesmo com uma pasta.
- `tempest storage audit` lista os caminhos do banco sem arquivo.
- Para trocar de backend sem mudar o código que grava e serve, veja o
  [File store](file-store.md); para o cliente em disco, o
  [Storage em disco local](local-storage.md).

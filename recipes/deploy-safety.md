# Deploy seguro (migrações + graceful shutdown)

Dois riscos clássicos de deploy: uma migration que **apaga dados** sem
querer, e um rollout que **corta requests no meio** quando o pod velho
morre. Esta receita cobre as duas defesas que o SDK traz.

## Migrações seguras: `safe_upgrade`

`AlembicHelper.safe_upgrade()` roda o upgrade **só se** nenhuma migration
pendente for destrutiva. Ele analisa o AST do `def upgrade()` de cada revision
pendente atrás de chamadas que apagam dados (`drop_table`, `drop_column`,
`drop_constraint` — em qualquer alias, com espaço antes de `(`, ou importadas
direto) e DDL destrutivo em `execute(...)` (`DROP TABLE`, `DROP COLUMN`,
`DROP CONSTRAINT`, `TRUNCATE`, literal ou `sa.text(...)`). Se achar alguma sem
aprovação, levanta `DestructiveMigrationError` **sem tocar no banco**, citando
a revision e o número da linha. O CLI `tempest db upgrade` usa o mesmo guard
e aceita `--force`. O `sync_schema()` também o usa, exceto num banco vazio (sem
stamp e sem tabela da aplicação), onde não há dado a perder e a árvore inteira
roda — ver [Migrações](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/migrations.md#os-tres-estados-que-ele-distingue).

```python
from tempest_fastapi_sdk.db import AlembicHelper, DestructiveMigrationError


def deploy_migrations() -> None:
    """Aplica migrations no deploy, barrando DROPs acidentais."""
    helper: AlembicHelper = AlembicHelper(db_url="postgresql+asyncpg://...")
    try:
        helper.safe_upgrade("head")
    except DestructiveMigrationError as exc:
        # CI/CD falha aqui — alguém precisa revisar e liberar com force.
        for revision, op in exc.offences:
            print(f"bloqueado: {revision} → {op}")
        raise
```

A varredura olha o **código** da migration, não o SQL gerado — então não
dá falso-positivo no rebuild de tabela que o SQLite faz em batch mode. Um
`drop_*` no `downgrade()` (o caminho normal e esperado) é ignorado.

### Liberando um DROP intencional

Quando o DROP é proposital e revisado, prefira **aprovar só aquela revision**
declarando o motivo no topo do arquivo da migration:

```python
destructive: str = (
    "linhas copiadas para new_events na a1b2c3d4e5f6; nada lê legacy_events"
)
```

O `pending_destructive_ops()` e o `safe_upgrade()` (e o `tempest db upgrade`)
liberam apenas a revision que carrega um texto não vazio em `destructive`,
mantendo o guard ativo para todas as próximas. O motivo vai para revisão de
código e sai em log `INFO` quando a revision é aplicada.

Para liberar **qualquer** operação destrutiva pendente numa única execução
(depois de backup e validação), passe `force=True` ou `--force` no CLI:

```python
from tempest_fastapi_sdk.db import AlembicHelper

helper: AlembicHelper = AlembicHelper(db_url="postgresql+asyncpg://...")
helper.safe_upgrade("head", force=True)  # eu sei o que estou fazendo
```

!!! tip "Só inspecionar"
    `helper.pending_destructive_ops("head")` devolve a lista de
    `(revision, operação)` sem rodar nada — útil pra um passo de CI que só
    reporta.

!!! danger "force=True apaga dados"
    `DROP COLUMN` / `DROP TABLE` são irreversíveis. Só use `force=True`
    depois de backup e revisão humana.

## Backup antes de migrar (`DatabaseBackup`)

`safe_upgrade` recusa a migration destrutiva, mas às vezes o DROP é proposital.
A ordem certa nesse caso é backup → `force=True` → validar. `DatabaseBackup`
faz o dump a partir da mesma `DATABASE_URL` do serviço:

```python
# scripts/deploy.py
from pathlib import Path

from tempest_fastapi_sdk.db import DatabaseBackup

from src.core.settings import settings

backup: DatabaseBackup = DatabaseBackup(settings.DATABASE_URL)
written: Path = backup.backup()
print(f"dump em {written}")
```

O sufixo `+asyncpg`/`+aiosqlite` da URL é removido sozinho — você passa a URL da
aplicação, sem manter uma segunda variável só pro backup. Sem `output=`, o
arquivo sai em `backups/<db>_<AAAAMMDD-HHMMSS>.<ext>`.

O dump é uma cópia inteira do banco, então sai só para o dono: o arquivo é
criado com modo `0600` (seja qual for o umask) e a pasta que o `backup()`
cria, com `0700`. O projeto do `tempest new` já traz `backups/`, `*.dump` e
`*.sqlite` no `.gitignore` e no `.dockerignore`; num projeto mais antigo,
acrescente essas linhas nos dois arquivos.

| Backend | `backup()` usa | Formato |
| --- | --- | --- |
| `postgresql` | `pg_dump` | custom (`-Fc`) por default; `.sql` no `output` (ou `plain=True`) faz dump texto |
| `sqlite` | cópia de arquivo | o próprio `.sqlite` |

Restaurar é o espelho — o formato sai da extensão:

```python
from pathlib import Path

from tempest_fastapi_sdk.db import DatabaseBackup

from src.core.settings import settings

backup = DatabaseBackup(settings.DATABASE_URL)


backup.restore(Path("backups/app_20260727-104500.dump"))
```

`clean=True` (default) derruba os objetos antes de recriar, então a restauração
é uma cópia fiel: `pg_restore --clean --if-exists` no formato custom, `DROP
SCHEMA public CASCADE` antes do `psql -f` no plain, sobrescrita do arquivo no
SQLite. Passe `clean=False` pra restaurar **por cima** de um banco existente.

### Banco em container: `docker_container=`

Quando o Postgres roda no container dele, instalar `postgresql-client` na imagem
da aplicação — e mantê-lo numa versão compatível com o servidor — é peso morto
só pro job noturno. A imagem do banco já tem o `pg_dump` exato da versão dela:

```python
from pathlib import Path

from tempest_fastapi_sdk.db import DatabaseBackup

from src.core.settings import settings

backup = DatabaseBackup(settings.DATABASE_URL, docker_container="app-db")

written: Path = backup.backup(Path("backups/app.dump"))
backup.restore(written)
```

Com `docker_container` setado, o `pg_dump` roda **dentro** do container e o dump
volta pelo stdout para o arquivo local; o restore faz o caminho inverso, com o
arquivo entrando pelo stdin do `pg_restore`/`psql`. Sem ele, nada muda.

!!! note "Três detalhes que fazem esse modo funcionar"
    - **`-h`/`-p` são descartados.** O host e a porta da URL descrevem como a
      *aplicação* alcança o banco de fora; dentro do container esse caminho não
      existe. Usuário e database continuam vindo da URL.
    - **A senha atravessa por nome.** O comando carrega `-e PGPASSWORD`, sem
      valor: o Docker copia do ambiente do processo que chamou. Escrever
      `-e PGPASSWORD=…` colocaria a senha na linha de comando do container, que
      qualquer `ps` no host lê.
    - **Nada é copiado para dentro.** O restore transmite pelo stdin em vez de
      `docker cp`, então não sobra arquivo temporário no container nem janela em
      que ele está pela metade.

    O que o modo exige é o `docker` no `PATH` de quem chama — e é isso que o
    `BackupToolMissingError` passa a checar aqui, no lugar do `pg_dump`.

!!! warning "Os dois erros que você vai ver primeiro"
    - `BackupToolMissingError` — `pg_dump`/`pg_restore`/`psql` (ou o `docker`,
      no modo acima) não está no `PATH`. Container de app raramente traz o
      client do Postgres; instale `postgresql-client` na imagem que roda o
      deploy, use `docker_container=`, ou rode o backup de outro lugar.
    - `UnsupportedBackupBackendError` — dialeto sem estratégia (MySQL, SQL
      Server). Só Postgres e SQLite são cobertos.

    Os dois são levantados **antes** de criar `backups/`, então uma falha nunca
    deixa um diretório vazio pra alguém confundir com backup feito.

### O job noturno: pasta de uploads e retenção

O dump guarda o banco, não os arquivos para os quais ele aponta. `backup_dir`
empacota uma pasta em `.tar.gz` ao lado dos dumps, e `prune` apaga o que passou
da retenção:

```python
# scripts/nightly_backup.py
from pathlib import Path

from tempest_fastapi_sdk.db import DatabaseBackup

from src.core.settings import settings

backup: DatabaseBackup = DatabaseBackup(settings.DATABASE_URL)
print(f"dump: {backup.backup()}")
print(f"uploads: {backup.backup_dir(Path('var/uploads'))}")
for removed in backup.prune(retention_days=14):
    print(f"removed: {removed}")
```

```text
dump: backups/app_20261224-141003.sqlite
uploads: backups/app.uploads_20261224-141003.tar.gz
removed: backups/app.uploads_20260101-030000.tar.gz
removed: backups/app_20260101-030000.sqlite
```

`prune` só olha para os nomes que esta classe escreve sozinha: os dumps do
próprio banco (`<db>_<data>`) e os arquivos do `backup_dir`
(`<db>.<pasta>_<data>.tar.gz`). Dump de um banco com outro nome na mesma pasta e
arquivo que você nomeou à mão ficam onde estão. A idade sai da data **do nome**, em
UTC, então copiar os backups para outro disco não os rejuvenesce.

O mais recente de cada tipo fica sempre, por mais velho que seja: se o job parou
de rodar há um mês, a última cópia boa continua lá. Arquivo vazio não conta como
cópia. O backup é escrito em `<nome>.partial` e só ganha o nome final quando
termina, então um processo morto no meio também não conta; o `prune` apaga essa
sobra quando ela passa da retenção e de um dia.

Duas pastas com o mesmo nome precisam de um rótulo cada. Sem ele, o `prune` as
trata como uma só, e a segunda gravada no mesmo segundo falha com
`FileExistsError`, porque `backup_dir` nunca sobrescreve:

```python
from pathlib import Path

from tempest_fastapi_sdk.db import DatabaseBackup

from src.core.settings import settings

backup: DatabaseBackup = DatabaseBackup(settings.DATABASE_URL)
backup.backup_dir(Path("clientes/uploads"), label="uploads-clientes")
backup.backup_dir(Path("motoristas/uploads"), label="uploads-motoristas")
```

!!! warning "Dois bancos com o mesmo nome, uma pasta para cada"
    O `prune` reconhece os arquivos pelo nome do banco. Dois serviços com um
    `app.db` SQLite cada, gravando na mesma pasta, apagariam os backups um do outro.

O `.tar.gz` também nasce `0600`, e `tar -xzf` recria a pasta pelo nome dela. Se um
arquivo some no meio da leitura, `backup_dir` levanta `OSError` e apaga o arquivo
parcial; rode de novo ou pause a escrita na pasta. Gravar o arquivo dentro da
própria pasta é recusado com `ValueError`, senão cada execução empacotaria as
anteriores.

!!! info "Métodos síncronos, de propósito"
    `pg_dump` é processo, cópia de arquivo é I/O de disco — nada disso ganha com
    `async`. Chame de um comando de CLI ou script de deploy; se precisar de
    dentro de código async, use `asyncio.to_thread(backup.backup)`.

### Cópia fora do servidor (`BackupSettings`)

Backup no mesmo disco do banco some junto com ele. Com um bucket configurado, o job
noturno inteiro vira uma chamada: dump, pastas, envio e retenção dos dois lados.

```python
# src/core/settings.py
from tempest_fastapi_sdk.settings import (
    BackupSettings,
    BaseAppSettings,
    DatabaseSettings,
    EnvironmentSettings,
    StorageSettings,
)


class Settings(
    EnvironmentSettings,
    DatabaseSettings,
    BackupSettings,
    StorageSettings,
    BaseAppSettings,
):
    """Banco, backup e o storage que guarda a cópia."""


settings: Settings = Settings()
```

```bash
# .env
ENV=production
BACKUP_ENABLED=true
BACKUP_BUCKET=app-backups
BACKUP_PREFIX=prod/
BACKUP_RETENTION_DAYS=7
BACKUP_REMOTE_RETENTION_DAYS=90
```

```python
# scripts/nightly_backup.py
import asyncio
from pathlib import Path

from tempest_fastapi_sdk.db import run_scheduled_backup

from src.core.settings import settings


async def main() -> None:
    """Roda o backup e falha o job se algum passo falhou."""
    summary = await run_scheduled_backup(
        settings, settings.DATABASE_URL, dirs=[Path("var/uploads")]
    )
    summary.raise_for_failures()


asyncio.run(main())
```

Agende o script na raiz do projeto, com `-m` para o `src` ser encontrado. No cron do
servidor, todo dia às 3h:

```text
0 3 * * * cd /srv/app && .venv/bin/python -m scripts.nightly_backup
```

Com PostgreSQL, o `pg_dump` precisa existir onde o script roda. Se ele só existe no
container do banco, passe `docker_container="<nome>"` a `run_scheduled_backup`.

- **`BACKUP_ENABLED` nasce `false`**: a chamada escreve uma linha de log e não faz
  nada. Ligue só onde o backup deve rodar.
- **O bucket usa as credenciais `STORAGE_*`**, inclusive a chave própria em
  `STORAGE_BUCKET_CREDENTIALS`. Use um bucket só para isso, e privado: um que esteja
  em `STORAGE_PUBLIC_BUCKETS` é recusado, porque o dump carrega hashes de senha.
- **`BACKUP_KEEP_LOCAL=false`** apaga o arquivo local depois que o bucket confirma um
  objeto do mesmo tamanho. Envio que falha mantém o arquivo.
- **Um passo que falha não para os outros.** Ele sai no log como `ERROR` e em
  `summary.failures`. Sem `raise_for_failures()`, o job termina com sucesso mesmo
  assim.
- **A retenção espera a cópia nova.** A local só roda depois de um dump que deu certo;
  falha de pasta ou de envio não a segura. A do bucket só roda quando nenhum passo
  anterior falhou. Nos dois lados valem as regras do `prune`: só nomes do SDK, e o
  mais recente de cada tipo fica.

!!! danger "Um `BACKUP_PREFIX` para cada banco"
    O SDK reconhece as cópias pelo **nome do banco**. Produção e staging com um banco
    `app` cada, no mesmo bucket e prefixo, são um só para a retenção: o job de um
    apaga as cópias do outro. Use `prod/` e `staging/`, ou um bucket para cada. Chave
    que já existe é recusada, mas dois envios no mesmo instante ainda podem se
    sobrescrever.

!!! warning "Envio que falhou não é refeito"
    A execução seguinte manda o dump novo, não o que ficou para trás. O antigo segue na
    pasta local até passar de `BACKUP_RETENTION_DAYS`.

Confira o bucket na subida do app, antes de descobrir na primeira madrugada:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from src.core.settings import settings


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Recusa subir em produção com um bucket de backup que não recebe escrita."""
    await settings.verify_backup_bucket()
    yield
```

Ela grava, lista, lê e apaga um objeto pequeno, em até 10 segundos: são as quatro
permissões de que a credencial precisa. Bucket inexistente ou sem permissão impede a
subida com `ENV=production`; fora dela, só sai no log. O `ENV` vem do
`EnvironmentSettings`: sem ele, e sem
[`is_production()`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/system-checks.md#producao-marcada-por-outra-variavel-is_production)
sobrescrito, a subida nunca é impedida. Para saber se
alguém de fora **lê** o bucket, use a
[conferência de visibilidade](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/storage-visibility.md).

O cliente S3 não interrompe uma conexão em andamento, então o processo pode
demorar mais que isso para encerrar quando o storage não responde.

Pela linha de comando:

```bash
tempest db backup --ship                # dump agora, e envia
tempest db backups --remote             # lista as cópias do bucket
tempest db restore --from-bucket prod/app_20260727-104500.dump --yes
```

`--ship` envia mesmo com `BACKUP_ENABLED=false`. Com `-o`, o arquivo pedido nunca é
apagado e vai para o bucket com o nome padrão.

!!! danger "O dump vai sem criptografia própria"
    Quem lê o bucket lê o banco, hashes de senha inclusive. Mantenha o bucket privado e
    a credencial dele restrita a este serviço.

**Recap:** componha `BackupSettings`, dê um bucket privado e um `BACKUP_PREFIX` a cada
banco, agende `run_scheduled_backup` com `raise_for_failures()` e confira o bucket na
subida. De tempos em tempos, restaure uma cópia num banco de teste com
`tempest db restore --from-bucket`.

## Graceful shutdown: drenar requests em voo

No rollout, o orquestrador manda `SIGTERM` e, depois de um tempo,
`SIGKILL`. Se uma request ainda estiver rodando quando o worker morre, ela
é cortada — vira um 502 intermitente. `GracefulShutdownMiddleware`:

1. Ao entrar em **drenagem**, responde `503` + `Retry-After` pra requests
   novas — inclusive no endpoint de health, que é o que faz o load balancer
   parar de rotear pra esse pod.
2. **Conta** as requests em voo; `wait_drained()` espera elas terminarem
   (com timeout).

### O que o uvicorn já faz sozinho no `SIGTERM`

Antes de escolher onde ligar a drenagem, veja o que acontece sob o uvicorn.
Medido com o uvicorn num subprocesso, uma request de 3 s em voo e `SIGTERM`
0,5 s depois:

```text
after SIGTERM: /health ConnectError
in-flight /slow: 200
LIFESPAN-SHUTDOWN in_flight=0
LIFESPAN-DRAINED True
```

O uvicorn **fecha o listener na hora** (a request nova nem conecta), **espera
ele mesmo** a request em voo terminar e só **depois** roda o shutdown do
lifespan. Ou seja: um `begin_drain()` no shutdown do lifespan chega quando
não há mais request nenhuma — nunca emite um `503`, e o `wait_drained()`
volta `True` na hora. A espera pelas requests em voo, sob o uvicorn, é a do
próprio uvicorn, limitada pelo `--timeout-graceful-shutdown`.

### Drenar **antes** do `SIGTERM`

O `503` só serve se sair enquanto o listener ainda aceita conexão — ou seja,
antes do `SIGTERM`. No Kubernetes, esse momento é o hook `preStop`, que roda
antes do sinal. Ligue a drenagem a um sinal que o uvicorn **não** usa
(`SIGUSR1`) e mande esse sinal do `preStop`:

```python
import signal

from fastapi import FastAPI

from tempest_fastapi_sdk.api import GracefulShutdownMiddleware

shutdown: GracefulShutdownMiddleware = GracefulShutdownMiddleware(drain_timeout=25.0)

app: FastAPI = FastAPI()
app.add_middleware(shutdown.wrap)
shutdown.install_signal_handlers((signal.SIGUSR1,))


@app.get("/health")
async def health() -> dict[str, str]:
    """Readiness: responde 503 assim que a drenagem começa."""
    return {"status": "ok"}
```

```yaml
lifecycle:
  preStop:
    exec:
      command: ["sh", "-c", "kill -USR1 1 && sleep 15"]
```

!!! info "`wrap` é ASGI puro; `dispatch` continua funcionando"
    `app.add_middleware(shutdown.wrap)` registra a camada como ASGI puro: a
    request conta como em voo até o último chunk do corpo sair, inclusive em
    resposta streamada. A fiação antiga,
    `app.add_middleware(BaseHTTPMiddleware, dispatch=shutdown.dispatch)`,
    continua aceita, mas paga o custo por request do `BaseHTTPMiddleware` e
    libera a contagem assim que os headers ficam prontos.

Medido com o mesmo app, mandando `SIGUSR1` antes do `SIGTERM`:

```text
after SIGUSR1: /health 503 Retry-After= 5
after SIGTERM: /health ConnectError
in-flight /slow: 200
```

Depois do `SIGUSR1`, toda request nova recebe `503` com `Retry-After` — a
readiness probe falha e o pod sai do balanceamento — enquanto a request em
voo termina com `200`. O `sleep` do `preStop` dá tempo pra isso acontecer; o
`SIGTERM` chega depois, e o uvicorn espera o que ainda estiver em voo.

!!! warning "Um processo por pod"
    `kill -USR1 1` alcança o processo de PID 1 do container — o seu
    `python main.py` quando o `CMD` está na forma exec. Com
    `uvicorn --workers N`, o PID 1 é o supervisor e o sinal não chega aos
    workers; nesse caso rode um worker por pod, ou mande o sinal para cada
    worker.

!!! info "`install_signal_handlers` precisa da thread principal"
    O `signal.signal` só funciona na thread principal; fora dela o método não
    faz nada. A medição acima chama o método no nível do módulo de um
    `main.py` que sobe com `uvicorn.run(app)`. Não passe `SIGTERM` nem
    `SIGINT`: esses são do uvicorn.

Configure o grace period do orquestrador (`terminationGracePeriodSeconds`)
acima da soma do `sleep` do `preStop` com o `--timeout-graceful-shutdown` do
uvicorn.

## Recap

- `AlembicHelper.safe_upgrade()` recusa migrations destrutivas
  (`DestructiveMigrationError`); `force=True` libera; `pending_destructive_ops()`
  só inspeciona.
- `DatabaseBackup(url).backup()` / `.restore(path)` — dump e restauração por
  dialeto (Postgres via `pg_dump`/`pg_restore`, SQLite por cópia), a partir da
  mesma `DATABASE_URL` do serviço.
- `.backup_dir(pasta, label=...)` empacota uploads locais e `.prune(retention_days)` apaga os
  backups velhos deste banco, mantendo sempre o mais recente de cada tipo.
- `GracefulShutdownMiddleware` responde `503` durante a drenagem e
  `wait_drained()` espera as requests em voo. Sob o uvicorn, dispare a
  drenagem **antes** do `SIGTERM` (`install_signal_handlers((signal.SIGUSR1,))`
  + `preStop`): no shutdown do lifespan o listener já fechou e não há
  request pra recusar.

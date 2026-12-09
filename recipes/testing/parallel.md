# Testes: a suíte em paralelo

Índice: [Testes](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/testing.md).

## A suíte em paralelo — o padrão do `tempest test`

Com um banco descartável por teste, os testes já não dividem estado. Rodar
em série, então, é pagar o tempo de um núcleo com a máquina inteira parada.
Por isso `tempest test` e `tempest check` espalham a suíte pelos núcleos com o
[pytest-xdist](https://pytest-xdist.readthedocs.io/) **por padrão**.

Primeiro, o que a suíte precisa — o extra `[tests]` traz `pytest`,
`pytest-asyncio` e `pytest-xdist` (o projeto do `tempest new` já declara o
`pytest-xdist` no grupo `dev`):

```bash
uv add --dev "tempest-fastapi-sdk[tests]"
```

!!! info "Os gates do `tempest` pedem o extra `[cli]`"
    `lint`, `fix`, `format`, `fmt-check`, `type`, `test`, `check` e
    `pr-prompt` vêm do `[cli]`; com só o `[cli-ops]` (o do servidor), eles
    saem com código 2 apontando o `[cli]`. Instale com
    `uv add --dev "tempest-fastapi-sdk[cli]"` — detalhes em
    [Instalação → CLI](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/installation.md#cli).

Depois, a suíte:

```bash
tempest test                     # -n auto: um worker por núcleo
tempest test -w 4                # quatro workers
tempest test tests/api           # o alvo continua sendo repassado
tempest test --serial            # em série: para --lf / --ff ou depurador
tempest check                    # o gate completo, com o passo de teste em paralelo
```

Por baixo, vira `pytest -n <workers> -p no:cacheprovider [alvo]`, e o
código de saída do pytest volta sem tradução. O cache do pytest fica
desligado porque vários workers escrevendo `.pytest_cache` ao mesmo tempo é
corrida à toa — e é esse cache que o `--lf` / `--ff` leem, então esses dois
pedem `--serial`. `--workers` com `--serial` é erro de uso (saída `2`).

!!! info "Paralelo por padrão desde o `tempest-cli` 0.6.0"
    Os comandos `test` e `check` são do
    [`tempest-cli`](https://pypi.org/project/tempest-cli/), que o SDK monta
    na CLI dele, e o extra `[cli]` declara `tempest-cli>=0.7.0`. Até o 0.5,
    o paralelo pedia `--fast`; a flag continua aceita e passou a significar
    "exija o pytest-xdist".

!!! warning "Banco por worker"
    Cada teste que monta o app roda o lifespan, que migra o banco do
    `DATABASE_URL`. Dois workers migrando o **mesmo** arquivo SQLite falharam
    com `table alembic_version already exists`. O `tests/conftest.py` que o
    `tempest new` gera aponta o `DATABASE_URL` de cada worker para um arquivo
    próprio, num diretório temporário — e, de quebra, a suíte não toca o
    `app.db` do projeto.

### Sem o pytest-xdist

O padrão pergunta ao **mesmo interpretador que vai rodar o pytest** se ele
importa o `xdist`. Faltando, avisa numa linha e roda em série (saída
medida):

```console
$ tempest test
note: pytest-xdist is not installed in the environment pytest runs in (.venv/bin/pytest), so the suite runs serially. Install it with 'uv add --dev pytest-xdist' — or a bundle that carries it, 'uv add --dev "tempest-cli[tools]"' or 'uv add --dev "tempest-fastapi-sdk[tests]"' — to run it in parallel.
```

O `--fast` explícito exige o plugin: sem ele, a mensagem nomeia o pacote e
a saída é `127`, sem rodar nada:

```console
$ tempest test --fast
error: --fast needs pytest-xdist, which is not installed in the environment pytest runs in (.venv/bin/pytest). Install it with 'uv add --dev pytest-xdist' — or a bundle that carries it, 'uv add --dev "tempest-cli[tools]"' or 'uv add --dev "tempest-fastapi-sdk[tests]"' — and retry, or pass --serial to run the suite serially.
```

### Quando usar

- **Use** na suíte que é barreira de merge — local, antes do push, e no CI.
  O ganho cresce com a suíte: um serviço de 2678 testes numa máquina de 12
  núcleos caiu de ~5 min para 1 min 28 s
  ([#328](https://github.com/mauriciobenjamin700/tempest-fastapi-sdk/issues/328)).
  A suíte deste SDK, com 10 218 testes no desenvolvimento da v0.302.0 (o
  número cresce a cada release), numa máquina de 6 núcleos físicos e 12
  threads, foi de 2127 s em série para 411 s com `--fast` — cerca de 5,2x,
  medido numa execução de cada.
- **`auto` conta núcleo físico quando o `psutil` está instalado** (regra do
  pytest-xdist): na máquina acima, `auto` subiu 6 workers. Sem `psutil`, conta
  CPU lógica. Para usar as threads, `-w logical`.
- **Não use** para rodar um arquivo ou um teste só: subir os workers custa
  mais do que o teste.

### Teste que só falha em paralelo

O paralelismo expõe teste que depende de ordem ou de máquina ociosa: dois
testes escrevendo o mesmo arquivo, a mesma porta, um global de módulo, ou um
`sleep` fixo esperando algo que, com todos os núcleos ocupados, demora mais.
Antes de tratar a falha como regressão, rode o teste **sozinho e em série**:

```bash
tempest test "tests/test_scheduler.py::test_lease_expires"
```

- **Passou sozinho**: o defeito é o isolamento do teste, não a mudança em
  revisão. Conserte o teste — arquivo em `tmp_path`, porta livre, espera por
  condição em vez de `sleep`.
- **Falhou sozinho também**: é regressão de verdade.

!!! warning "O extra carrega um teto herdado: `pytest<10`"
    O `[tests]` não declara teto nenhum, mas herda os do `requires-dist` de
    quem ele traz: o `pytest-asyncio` 1.4.0 exige `pytest<10,>=8.4`, e o
    próprio `pytest` exige `pluggy<2`. Todo serviço daqui já depende do
    `pytest-asyncio`, então o teto não é novo — só passou a estar escrito. O
    `pytest-xdist` 3.8.0 (`execnet>=2.1`, `pytest>=7.0.0`) não traz teto.

!!! check "Recapitulando"
    - Teste de rota abre o lifespan com `app.router.lifespan_context(app)` e fala com o app por `ASGITransport`; o transport sozinho não roda o lifespan.
    - O ambiente é fixado antes do import do app, e o banco é um arquivo temporário por worker, não `:memory:`.
    - `dependency_overrides` troca o gerador de LLM pelo `FakeStructuredBackend` numa rota.
    - A fixture `db` cria um SQLite em memória por teste com `create_tables()` / `drop_tables()` — **sem argumentos**, elas usam `BaseModel.metadata` internamente — para teste de repository sem HTTP.
    - Os helpers de `tempest_fastapi_sdk.testing` (`make_test_database` / `make_test_session`) dão fixtures prontas quando você não precisa de um `AsyncDatabaseManager` completo.
    - `tempest test` roda a suíte em paralelo por padrão (`--serial` para desligar), com um banco por worker; teste que só falha ali se confere rodando-o sozinho.

**Próximo passo:** veja a [receita de banco de dados](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/database.md) para os padrões de `BaseRepository` e migrations que esses testes exercitam.

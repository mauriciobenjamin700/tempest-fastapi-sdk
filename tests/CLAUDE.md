# CLAUDE.md — tests/

Regras da suíte. O `CLAUDE.md` da raiz vale também; aqui fica o que só
importa quando você está escrevendo ou consertando teste.

## Ferramentas e fixtures

- `pytest` + `pytest-asyncio`. Banco de teste é SQLite in-memory; serviço
  externo (Redis, RabbitMQ, HTTP) é mockado em teste unitário.
- Teste de logging **passa `file_output=False`**. O default escreve em disco
  desde a v0.22.0 e deixa uma pasta `logs/` no cwd de quem rodou.
- Espelhe a árvore do pacote: `tests/<subpacote>/test_<modulo>.py`. Guard
  vive na raiz de `tests/` com o nome `test_<regra>_guard.py`.

## Os guards são a autoridade das regras do repo

Todos rodam dentro do `make check`.

| Guard | Cobre | Ponto cego |
| --- | --- | --- |
| `test_docs_api_guard` | bloco `python` de doc parseia; nome de `__all__` resolve | prosa (roadmap/covers driftando) |
| `test_docs_signature_guard` | exemplo casa com assinatura real; import resolve; versão do snippet ≤ `pyproject.toml` | símbolo usado sem import; prosa |
| `test_docs_organization` | espelho `.en.md`, dois navs, ordem alfabética, índice de receitas; página partida (#877) vira seção do nav aberta por `Índice`/`Index`, com as subpáginas em `docs/<página>/`, em ordem alfabética (o guia de migração é cronológico, de propósito) e todas linkadas pelo índice nas duas línguas | âncora dos links — quem confere é o HTML buildado |
| `test_docs_page_size_guard` | nenhuma página de `docs/` (PT ou EN) passa de 800 linhas (#877: `genai.md` tinha 4 657, e um agente gastava 40–48 mil tokens para achar uma seção); as que já passavam ficam em `ALLOWED_LONG_PAGES` com motivo e teto próprio (o tamanho de 2026-11-27 arredondado para cima em 50), então podem ser editadas mas não crescer; entrada obsoleta falha; prova que dispara com página uma linha acima do teto, inclusive só no `.en.md`, e com página da allowlist acima do próprio teto | tamanho em bytes ou tokens (linha longa não conta); página que cresce dentro do próprio teto |
| `test_file_size_guard` | catraca de tamanho (#1064): nenhum `.py` escrito à mão de `tempest_fastapi_sdk/` ou `tests/` passa de 1000 linhas, salvo os listados em `OVERSIZED_FILES` com a contagem **exata** (vazio desde a 1.0.0: o último era o `__init__.py` raiz, 1094 linhas na 0.392.0 por causa do bloco `TYPE_CHECKING` dos nomes depreciados, e caiu para 143 quando eles saíram; eram 4630 em 2026-12-09; os outros 46 foram partidos nos PRs #1077–#1083; o `admin/router.py` tinha 8491 e saiu da lista ao ser partido em `admin/_router_*`/`admin/_routes_*`); arquivo novo acima do teto falha, listado que cresce falha, listado que encolhe falha pedindo o número novo (o espaço liberado não volta a ser gasto), entrada de arquivo que sumiu ou voltou ao teto falha; módulo gerado (`Do not edit by hand`) é isento; prova que dispara com as quatro formas numa árvore sintética em `tmp_path` | tamanho em bytes (linha longa não conta); arquivo fora de `tempest_fastapi_sdk/` e `tests/` (`scripts/`, `mkdocs_hooks/`) |
| `test_docs_description_guard` | toda página de `docs/` (PT e EN, referência incluída) tem front matter com `description:` não vazia, numa linha só (sem bloco `>`/`\|` nem quebra) e até 200 caracteres — é a descrição de cada link do `llms.txt` (#876: na 0.374.0 os 321 links levavam só o título); prova que dispara com página sem front matter, sem a chave, vazia, em bloco, com quebra e um caractere acima do teto, inclusive só no `.en.md` | se a descrição diz a verdade sobre a página — julgamento de redação |
| `test_measured_claim_guard` | parágrafo de `SHIPPED.md`, de `docs/**/*.md` (PT e EN) ou das seções do `CHANGELOG.md` acima da `[0.389.0]` que diz `medido`/`medida`/`medidos`/`medidas`/`measured` cita, **no mesmo parágrafo**, um arquivo de teste (`.py` sob `tests/`, ou um diretório dele terminado em `/`) ou um comando — código inline com programa conhecido e argumento (`uv run pytest ...`, `make ...`, `docker ...`) ou bloco shell logo depois (#1066: na v0.389.0 "Medido contra um servidor MinIO" shippou sem teste citado na `storage.md` nem no CHANGELOG); item de lista e linha de tabela são parágrafos próprios; idioma (`à medida que`, `sob medida`) e negação (`não medido`, `not measured`) não contam; o legado (934 parágrafos em 303 arquivos, 2026-12-09) fica em `tests/_measured_claim_allowlist.py` com a contagem **exata** por arquivo e motivo — acima falha, abaixo falha como obsoleta; prova que dispara com o parágrafo da v0.389.0 nas duas línguas, citação no parágrafo/bullet vizinho e bloco de saída que não é comando | prosa que afirma comportamento **sem** a palavra (`responde 502`, `fica legível em 390 px`); `medição`/`measurement`/`medimos`, fora de propósito; se o teste citado prova mesmo a frase; parágrafo novo sem citação num arquivo da allowlist que, na mesma mudança, ganha citação noutro (a contagem fica igual) |
| `test_llmstxt` | o `llms.txt` lista toda página do `nav`, com uma seção `##` por entrada de topo do `nav` EN, na ordem e com o rótulo dele, e cada página na seção da entrada que a contém (até o `0559053b` as entradas de página única caíam num `Overview` no topo, e `Tutorial` vinha antes de `Installation`; prova que dispara com esse `Overview` e com página de receita sob `Architecture`); cada link no formato `- [título](https://…/página.md): descrição` apontando para um `.md` que o build escreveu; `llms-core.txt` abaixo de 400 000 bytes (~100k tokens); nenhum `.md` servido (nem `llms-full`/`llms-core`) com front matter, diretiva `:::`/`include-markdown` ou o marcador cru da `reference/top` (aparecia no `llms-full.txt` da 0.374.0); prova que dispara com a linha da 0.374.0 (só título, URL HTML), com `.md` que o build não escreveu, com o tamanho do `llms-full` antigo e com a fonte das páginas que o hook resolve | content-type que o GitHub Pages dá ao `.md` (medido à parte: `text/markdown`); qualidade da descrição |
| `test_docs_examples_compile` / `test_docs_examples_names` | exemplos completos compilam e usam nomes reais; import da família Tempest (`tempest_fastapi_sdk`, `tempest_core`, `tempestweb`) resolve de verdade; o `names` **não** respeita `# docs-guard: skip`, de propósito (#892) — a marca isenta API/tipo desatualizado, não bloco que o leitor copia sem definir o que usa; `TestSkipMarkerIsNotAnExemption` prova que dispara | tipo de argumento |
| `test_docs_method_guard` | atributo lido de instância construída no exemplo existe na classe | tipo de argumento; nome reatribuído; atributo de atributo |
| `test_docs_type_guard` | mypy (config deste repo) sobre todo bloco parseável, filtrado a `arg-type`, `call-arg`, `name-defined`, `used-before-def` e `attr-defined` de classe que o bloco importa da família | prosa; linha com `...` de elisão; `attr-defined` de classe que a página só excerta ou que o Alembic registra em runtime |
| `test_reference_coverage` | todo nome do `__all__` dos `PUBLIC_MODULES` tem âncora renderizada em alguma página de `site/reference/` (uma por módulo, em `docs/reference/<tema>/`) | o link da `reference/top` para a âncora — quem cobre é o `--strict`, porque o hook `mkdocs_hooks/reference_top.py` emite link `autorefs` e alvo sem âncora vira warning |
| `test_docstring_example_guard` | linha `>>>` de docstring chamando atributo privado do pacote — o ponto cego dos guards de bloco markdown, que não leem docstring | prosa que só **cita** o nome privado; tipo e nome livre do exemplo (`embedder`), que nenhum checker resolve ali |
| `test_lazy_init_guard` | os `__init__` preguiçosos (raiz e `utils`): `import tempest_fastapi_sdk.cli.main` em subprocesso sem `sqlalchemy`/`fastapi`/`alembic`/`jinja2`/`bcrypt`; a raiz carrega um módulo só; imports do `TYPE_CHECKING`, `_LAZY_ATTRIBUTES` (na raiz, `LAZY_ATTRIBUTES` de `_root_exports.py` — só o núcleo desde a 1.0.0 —, conferido nome **e** submódulo) e `__all__` iguais; os imports da raiz passam no `I001` com `combine-as-imports` (o `pyproject.toml` isenta o arquivo do `I001` do projeto, que os separaria um por nome); todo nome resolve; submódulo continua atributo (`t.db`); o `__getattr__` fica sob `if not TYPE_CHECKING:` — visível, ele faz o checker tipar todo atributo desconhecido como `Any` (#611); prova que dispara com o hook visível, com nome fora do mapa, com os imports um por nome que shipparam até o #1085 e com mapa apontando outro submódulo | `__init__` de outro subpacote que volte a ser eager sem estar em `LAZY_INITS`; import pesado num comando do CLI que só roda dentro da função |
| `test_docs_build_isolation_guard` | o rebuild do `site/` no `built_site` (conftest) roda com `uv run --isolated`: um `uv run` simples sincroniza a venv herdada, e na `make test-matrix` com `UV_PYTHON` de outra versão recriou a venv 3.13 como 3.12 no meio da suíte (637 falhas e 2142 erros que o código não tinha) | outro `uv run` em subprocesso dentro de teste, fora do `conftest.py` |
| `test_docs_build_once` | o `built_site` builda o `site/` uma vez por suíte, não uma por worker do xdist: `scope="session"` é por worker, e cada um buildava ao mesmo tempo no mesmo `site/` — 26 testes de doc em 253 s contra o `timeout = 300`; com outro `make check` na máquina passava e o worker morria como `node down` sem mensagem (#694). Lock de `fcntl.flock` em `.site-build.lock` | Windows (sem `fcntl`, todo worker builda); fixture nova de sessão que faça trabalho caro sem o `build_once` |
| `test_kwargs_guard` | função lê chave do **próprio** `**kwargs` | splat em callable que absorve a chave |
| `test_reexport_guard` | `from x import Y as Y` + `__all__` em `__init__.py` | — |
| `test_base_http_middleware_guard` | nenhum módulo do pacote importa `starlette.middleware.base` (nem `BaseHTTPMiddleware` de `starlette.middleware`): a base roda a app numa task filha e remonta a resposta, ~70 µs/req a mais (#948, o `RequestIDMiddleware` sozinho levava o teto de 1 worker a ~25% do FastAPI puro); prova que dispara com o import que o `request_id.py` tinha | import dinâmico; middleware de terceiro reexportado |
| `test_factory_param_exports_guard` | todo tipo definido pelo SDK que aparece na assinatura de `make_rate_limit_dependency` e `make_auth_router` sai do `__all__` do topo, de um nome que a raiz da 0.x exportava (`tests/_root_names.py`, #1085) ou do subpacote da factory (#494; a raiz congelou na 0.390.0); prova que dispara com o formato que shippou (`RateLimitKeyFunc` fora do topo) | factory pública que não está em `PUBLIC_FACTORIES`; tipo citado só no retorno |
| `test_vacuous_guard` | teste afirma cruzar processo/réplica e não cruza | — |
| `test_alias_guard` | `Field(alias=...)` voltando | — |
| `test_enum_schema_guard` | todo enum anotado num campo de `BaseSchema` do pacote é `str`-based — sob `use_enum_values` o campo guarda o **valor**, então `Enum` comum faz `== Member` responder `False` e o branch nunca roda (com `StrEnum` só o `is` falha) | enum de consumidor; comparação escrita com `is` no código que o guard não lê |
| `test_i18n_coverage_guard` | todo `code` de exceção do SDK tem entrada no catálogo, nas duas línguas, e nenhuma entrada órfã; o namespace `VALIDATION.` fica de fora das duas checagens de propósito (é PT-BR só, e quem o cobre é o `test_pydantic_error_types_guard`) | code definido fora de `tempest_fastapi_sdk/exceptions/`; qualidade da tradução |
| `test_route_docs_coverage_guard` | o catálogo de texto OpenAPI das rotas (`api/route_docs`, #643) tem as mesmas chaves de rota e de texto nas duas línguas; toda entrada `pt-BR` preenche `summary` **e** `description` (um `None` em inglês cai no nome da função e na docstring, que são inglês); toda chave lida pelo pacote (`route_docs.summary/description/text("...")`) existe e toda chave do catálogo é lida; o conjunto de `{placeholder}` bate entre as línguas; prova que dispara com entrada faltando, texto faltando, órfã, leitura sem entrada, `pt-BR` dependendo do fallback e placeholder perdido | chave montada dinamicamente (o scan lê só literal); qualidade da tradução; router fora de `tests/api/route_docs_apps.py`, que o `test_route_docs` não renderiza |
| `test_settings_passthrough_guard` | todo knob keyword-only de `TaskQueue.redis`/`rabbitmq` é expressável via `from_settings` sem `TypeError` de colisão; knob novo sem valor de amostra falha em vez de ser pulado | keyword que o callee absorve no `**kwargs` dele — foi assim que `result_ex_time` passou pela construção e só quebrou no `connect()` |
| `test_settings_kwargs_typeddict_guard` | todo método público `*_kwargs()` nos mixins de `tempest_fastapi_sdk.settings` devolve um `TypedDict` re-exportado em `settings.__all__` (e nenhum retorno público de `settings/` declara `Any`), com cada chave batendo contra `inspect.signature` do construtor/callable alvo e cada chave `NotRequired` com default no alvo; roda `mypy` sobre todos os 27 splats válidos (`Target(**settings.xxx_kwargs())`) e prova que splat incompatível e mutação com chave desconhecida falham; confere que `import tempest_fastapi_sdk.settings` não puxa extras pesados; prova que dispara com chave renomeada, chave opcional sem default no alvo, parâmetro posicional e `-> dict[str, Any]` | mutação de `TypedDict` feita por consumidor que não roda type-checker; chaves absorvidas por `**options` quando o extra alvo (`faststream`) não está instalado |
| `test_settings_mixin_clash_guard` | dois mixins públicos de `tempest_fastapi_sdk.settings` (subclasses de `BaseAppSettings`) não definem o mesmo nome público (método, property, classmethod), com assinatura igual ou não, fora os nomes que o `BaseAppSettings` já tem (`production_violations` é cadeia de `super()` de propósito) e os listados em `ALLOWED_SHARED_NAMES` com o motivo: composto, o MRO esconde um deles sem aviso. Até a 0.352.0 o `HostedGenAISettings.google_kwargs()` tapava o `OAuthSettings.google_kwargs(prefix=...)` (`TypeError` no login Google), e o `enabled` de `WebPushSettings` e `FirebaseSettings`, mesma assinatura e sentido diferente, respondia pelo canal errado (#742); prova que dispara com os dois formatos | mixin fora do `__all__` de `settings`; atributo de dado (campo), que o pydantic-settings já unifica por nome |
| `test_settings_secret_type_guard` | todo campo de mixin exportado por `tempest_fastapi_sdk.settings` cujo nome marca segredo (`SECRET`, `PASSWORD`, `PRIVATE_KEY`, `API_KEY`, `_TOKEN`, `CREDENTIALS_JSON`, `APP_ID`, `ENCRYPTION_KEYS`) é `SecretStr`, `SecretStr \| None` ou container de `SecretStr` — até a 0.385.0, 27 eram `str` e saíam em claro no `repr`/`model_dump` (#993); campos `AUTH_*` (TTL, template, flag) ficam de fora, e exceção vive em `NOT_SECRETS` com motivo (hoje `SMTP_PASSWORD`), entrada velha falha; prova que dispara com o formato que shippou | segredo cujo nome não tem marcador (`DATABASE_URL` com senha na URL); mixin fora do `__all__` de `settings` |
| `test_engine_configuration_guard` | todo `create_async_engine` / `create_engine` / `async_engine_from_config` do pacote (e do `env.py.template`) está numa função que chama `_configure_sqlite_engine`, ou numa allowlist **com motivo** — os engines de migration ficam de fora porque FK ligada no batch do Alembic apaga os filhos (#395); entrada velha na allowlist também falha | engine montado por função auxiliar que recebe a URL de outro lugar e chama o configurador fora do mesmo corpo de função |
| `test_alembic_env_lint_guard` | o `env.py` que o `tempest db init` gera passa em `ruff check --select E,W,F,I` sob o `[tool.ruff]` do `tempest new` (e na config inteira dele) e sob os defaults do ruff, onde o diretório `alembic/` vira first-party — por isso o arquivo não importa `alembic`; nenhum comentário fora de marcador de máquina; prova que dispara com a cabeça do template da 0.308.0 (`E402` + `I001`) (#451) | `env.py` já copiado para o repositório de um serviço; regra fora de `E,W,F,I` sob os defaults; `metadata_module` que a config do serviço classifica como third-party |
| `test_schedule_projection_guard` | a linha do painel de tasks modela toda chave de schedule que o TaskIQ lê, derivada do `ScheduledTask.model_fields` dele — chave nova upstream falha aqui em vez de evaporar na tela; chave que não pertence à linha é isentada **com motivo** | o que o template renderiza |
| `test_pydantic_error_types_guard` | a tabela de mensagens de validação cobre exatamente os tipos de erro do `pydantic_core.ErrorType` instalado, nas duas direções, e todo placeholder usado é um que o `ctx` entrega (`{expected_plural}` não é) | qualidade da tradução |
| `test_protocol_shape_guard` | membro de `Protocol` cujo retorno resolve para `Any` (`Any` pelado, `Awaitable[Any]`, `Coroutine[..., Any]`, iterador de `Any`); e parâmetro obrigatório não-posicional em protocolo de cliente de terceiro, que impõe o **nome** ao implementador; e o mesmo em **todo** protocolo de callback (`__call__`) do pacote, sem lista — o implementador é uma função do consumidor e mypy e basedpyright comparam o nome (`DeadLetterSink` e `AgentRunSink` shipparam assim, #555); prova que dispara com as duas formas que shipparam e roda mypy sobre um sink renomeado | a atribuição no call site, que exigiria `disallow_any_expr`; protocolo de terceiro fora da lista `THIRD_PARTY_CLIENT_PROTOCOLS`; protocolo de método (não `__call__`) implementado pelo consumidor; o lado basedpyright do snippet, medido à mão porque basedpyright não é dependência de dev |
| `test_public_any_return_guard` | nenhum `def`/`async def` público (nome sem `_`, fora de módulo gerado com `Do not edit by hand`) declara retorno `-> Any` fora de `ALLOWED_ANY_RETURNS` (allowlist com motivo apenas para overrides de upstream que devolvem `Any`); entrada velha na allowlist falha; prova que dispara nas formas históricas de #839 e verifica com mypy (`reveal_type`) o tipo inferido nas superfícies de consumidor (`from_value`, `Agent.run_structured`, `BaseJobModel.new_job`, `HardenedStaticFiles`) | retorno que resolve para `Any` indiretamente via import de terceiro sem `py.typed`; `Any` aninhado em container (`dict[str, Any]`), que é do `test_public_nested_any_return_guard` |
| `test_public_nested_any_return_guard` | nenhum `def`/`async def` público (nome sem `_`, fora de módulo gerado com `Do not edit by hand`) tem `Any` aninhado na anotação de retorno (`dict[str, Any]`, `list[dict[str, Any]]`, `Coroutine[Any, Any, X]`, `AdminModel[Any]`, inclusive dentro de forward reference em string) fora de `ALLOWED_NESTED_ANY_RETURNS`, catraca com motivo definitivo por entrada (144: override de upstream, payload de provedor, JSON livre, Protocol implementado pelo consumidor, tipo do consumidor desconhecido estaticamente — `current_user_dependency`, cujo serviço não é genérico no model do usuário); entrada velha falha; prova que dispara nas formas inventariadas em #843 e ignora `Any` pelado, nome privado, módulo gerado e `Literal["Any ..."]`. Até a 0.x os 52 retornos já publicados ficavam sob `_BREAKS_CONSUMER`; a 1.0.0 estreitou todos (#843, #1073) e o `mypy --strict` roda duas sondas de consumidor: a migrada como o guia manda (rota `-> OffsetPageDict[...]`/`RoomSnapshotDict`/`SystemMetricsDict`, `ensure_future(dep())`, `isinstance` sobre `schema_of`/`decode_cursor`, handler de `subscribe` chamado com o schema, usuário de `make_jwt_user_dependency` com o tipo do loader e `None` só no `soft`) passa, e a escrita contra as anotações da 0.x é recusada função por função (`REFUSED_0X_FUNCTIONS`) — se um estreitamento voltar atrás, ou vazar para um retorno mantido solto de propósito (`JWTUtils.decode`, `current_user_dependency`, os três privados `session_provider_for`/`parse_arguments`/`parse_text_tool_calls`), a sonda falha | apelido que esconde `Any` atrás de um nome (`JsonDict = dict[str, Any]`), lido como escrito; retorno que resolve para `Any` via import de terceiro sem `py.typed` |
| `test_public_any_param_guard` | nenhum `def`/`async def` público (nome sem `_`, fora de módulo gerado com `Do not edit by hand`) anota parâmetro posicional-only, normal ou keyword-only como `Any` pelado fora de `ALLOWED_ANY_PARAMS` (`*args: Any, **kwargs: Any` de passthrough puro ficam fora do guard); entrada velha na allowlist falha; prova que dispara em parâmetro posicional-only, normal, keyword-only e forward-ref `"Any"`, e verifica com mypy superfícies de consumidor em `vision`/`genai`/`modelops` (#842) | parâmetro que resolve para `Any` indiretamente via import de terceiro sem `py.typed`; `Any` aninhado em container (`dict[str, Any]`) |
| `test_constraint_shape_guard` | bound numérico em campo `str`, e bound de tamanho em campo numérico — pydantic levanta `TypeError` na construção, então o campo fica inalcançável | anotação que o guard não resolve (alias do projeto, forward reference) é pulada, não adivinhada |
| `test_pydantic_mypy_guard` | `plugins = ["pydantic.mypy"]` sem `init_typed = true` (aqui e no template do `tempest new`) | serviço já scaffoldado, que nenhum arquivo daqui alcança |
| `test_agent_docs_guard` | roster desta tabela bate com o disco; link e caminho citado em arquivo de agente existem | conteúdo da prosa |
| `test_version_agreement` | `pyproject.toml` e `__version__` concordam | `uv.lock`, que `uv run` conserta em disco antes de qualquer teste ler |
| `test_lock_version_guard` | versão **commitada** em `uv.lock` bate com a do `pyproject.toml`, lida por `git show HEAD:` | commit que ainda não existe (drift aparece na próxima execução) |
| `test_timeout_method_guard` | a configuração do `pytest-timeout` deste repo **encerra** um teardown cujo primeiro abort é engolido (finalizer que come o `Failed`, depois outro que trava), e o `timeout_method = "signal"` que ela substituiu não encerra | hang fora de um item (coleta, `sessionfinish`, join de thread não-daemon no fim do interpretador), que nenhum timer por item cobre |
| `test_testclient_httpx2_guard` | dev group deste repo **e** do template do `tempest new` pinam `httpx2`, sem o qual `fastapi.testclient` importa avisando um `UserWarning` que derruba quem roda `filterwarnings = ["error"]` | outro projeto que copie o template antes deste bump |
| `test_wallet_concurrency_guard` | dois créditos, dois débitos, débito contra saldo retido, crédito retido em voo contra débito e liquidação duplicada via `claim_once`, com a intercalação **forçada** (a primeira requisição segura a transação aberta; a segunda só começa depois do sinal), 50 corridas por cenário, em SQLite (arquivo) e PostgreSQL; prova que dispara rodando o mesmo harness contra o read-modify-write (perde 50/50) e fixa que `FOR UPDATE` só protege no PostgreSQL | PostgreSQL só roda com docker ou `TEST_POSTGRES_URL` (a CI não tem); no PostgreSQL o cenário do crédito retido em voo é recusado pelo snapshot sem exercitar a retenção — quem pega lá é o de dois débitos contra saldo retido |
| `test_wallet_update_shape_guard` | todo método do `WalletService` que move saldo decide com o **primeiro** statement sendo o único `UPDATE` da tabela de saldo, com `WHERE`, seguido de um `INSERT` no extrato; `claim_once` é um `UPDATE ... WHERE` e nada mais; método público novo sem classificação falha | o `withdraw`, que compõe métodos já checados com a chamada ao provedor; escrita em outra classe |
| `test_session_factory_guard` | toda função `make_*` do pacote que recebe `session_factory` chama `session_provider_for(session_factory)` e não chama `session_factory()` nem registra `Depends(session_factory)` direto; o conjunto das nove factories conhecidas precisa aparecer no scan; prova que dispara com o wrapper que o `make_push_router` shippou e com o `Depends` direto do `make_app_error_router` (#524) | parâmetro de sessão com outro nome; chamada por alias (`f = session_factory; f()`) |
| `test_mfa_token_paths_guard` | toda função aninhada no `make_auth_router` (desde #1064, também nos instaladores `install_*` dos `auth/_routes_*.py` e nos métodos do `AuthRouterContext`, onde mora o helper `issue_pair` que as rotas chamam como `_issue_pair`) que chama um emissor de par (`issue_token_pair`, `_issue_pair`, `login_with_oauth`, `refresh_tokens`, …) está na allowlist com categoria: `gated` exige `if service.is_mfa_enrolled(...)` com `return` **antes** da primeira emissão, `completes-mfa` exige emitir por `_issue_pair`; entrada velha falha; prova que dispara com o `/activate` e o `/password-reset/confirm` da 0.312.0 e com uma rota nova fora da lista (#543) | emissor fora de `auth/router.py`, `auth/_router_context.py` e `auth/_routes_*.py` (outro router chamando `issue_token_pair`); emissor chamado por alias; desvio de MFA que retorna sem recusar de fato |
| `test_admin_i18n_guard` | o catálogo de interface do admin (`admin/i18n.py`): toda chave lida pelos templates (`t`/`tn`) e pelo código (`_t`/`_tn`/`admin_text`/`admin_plural`) existe nas duas línguas, nenhuma órfã, mesmos `{placeholders}`, nenhuma chave montada em runtime; e nenhum template com texto visível fora do catálogo (texto de nó, `placeholder`/`title`/`aria-label`/`alt`/`data-label`/`data-confirm`, literal de `confirm('...')`) — sobre os 19 templates da 0.369.1 o heurístico acusa os 19 (250 achados); prova que dispara com trechos do `list.html`/`detail.html` que shipparam e com catálogo sem chave, com órfã e com placeholder trocado | literal de string dentro de expressão Jinja (`{{ "x" if a else "y" }}`); texto em `<code>`/`<pre>` (tratado como código); texto que vem do serviço (mensagem de `AdminAuthError`, de `StorageBrowserError`, da política de senha); qualidade da tradução |
| `test_admin_principal_guard` | toda rota do `APIRouter` de `make_admin_router` que depende de `_require_session` (desde #1064 o método `AdminRouterContext.require_session`, ligado ao local `_require_session` nos módulos `_routes_*`) chama `_resolve_principal` (lido nas variáveis livres do endpoint), e as quatro rotas que shipparam sem isso estão montadas no router que ele lê | rota que chama o `_resolve_principal` e ignora a exceção; rota autenticada que não usa `_require_session` |
| `test_spreadsheet_event_loop_guard` | toda corrotina de `spreadsheet` que parseia ou valida (`read_xlsx_async`, `read_xlsx_as_async`, `read_xlsx_sheets_async`, o parse CSV de `read_google_sheet`, a validação de `read_google_sheet_as`, o parse de `read_google_sheet_xlsx`) roda o trabalho fora do loop: o parser vira uma sonda que só uma task do loop libera, então chamada inline fica presa até o timeout de 1 s em vez de depender de cronômetro; sonda nunca chamada falha (não passa por vacuidade); prova que dispara com `asyncio.to_thread` trocado por chamada direta e com o corpo pré-#432 do `.xlsx` | corrotina nova de `spreadsheet` que não entrou em `CASES`; parse síncrono em outro módulo |
| `test_cli_extra_guard` | `tempest-cli` / `typer` / `click` fora de `dependencies` e dentro de `[cli]` e `[all]`; o script `tempest` aponta para `cli.entrypoint`; nenhum módulo fora de `cli/` — nem `cli/__init__`, `cli/entrypoint` ou módulo de `cli/` que o resto do pacote importa (`src_layers`) — importa um deles em nível de módulo (v0.308.0: o `tempest-cli` no base levava `ruff` à produção e travava o lock de quem fixa `ruff<0.8`) | import transitivo: módulo permitido de `cli/` que importa outro módulo de `cli/` que importa `typer` não é seguido — quem cobre os caminhos existentes é o subprocess de `tests/cli/test_entrypoint.py` |
| `test_cli_hide_parameters_guard` | nenhum módulo de `tempest_fastapi_sdk/cli/` chama `AsyncDatabaseManager(...)` direto — todo manager do CLI sai de `cli_database_manager`, que passa `hide_parameters=True`; sem isso, o `user create` imprimia o hash bcrypt no `[parameters: ...]` do erro do driver (#718); prova que dispara com a forma que shippou | engine criado por `create_async_engine` direto dentro de `cli/` (hoje nenhum); manager que algum comando passe a importar pronto do código do serviço |
| `test_supply_chain_guard` | o `make publish` (`scripts/publish.py`) roda `uv lock --check` e `make audit` **antes** do `uv build`; o `make audit` exporta do lock com `--locked --all-extras`; `hatchling` com piso e teto no `[build-system]` (#436) | a lista de `--ignore-vuln` do Makefile, cujo motivo de cada ID é julgamento, não checagem; advisory novo só aparece no próximo `make release`/`make publish` (o audit diário saiu com os workflows em 2026-11-09) |
| `test_release_flow_guard` | `make release` roda `make check` **antes** do `git tag` (nenhuma CI testa, então é o único gate antes de uma tag); nenhum workflow do GitHub Actions nem `dependabot.yml` (o repo não depende de GitHub Actions desde 2026-11-09); `make publish` e `make docs-deploy` chamam os scripts, com `--dry-run` só por `DRY_RUN` | tag criada à mão com `git tag`, upload à mão com `uv publish`, fora dos targets |
| `test_publish_guard` | ordem dos passos do `scripts/publish.py`: tag, versões (tag × `pyproject` × `__version__` × `uv.lock`), CHANGELOG, lock e audit antes do build; build, `twine check`, conteúdo da wheel e smoke antes do upload; upload e GitHub Release por último; recusa sem `UV_PUBLISH_TOKEN` antes de qualquer comando; o `docs-deploy` builda com `--strict` sobre o lock e exige os dois locales; prova que dispara com o audit depois do build, o smoke depois do upload, o lock drift da v0.247.0 e a wheel vazia | o `uv publish` e o `gh release` em si, que só o dry-run de uma tag real (e a publicação) exercitam |
| `test_site_page_size_guard` | nenhuma página de `reference/` (nos dois locales) passa de 3 MB e nenhuma outra de 5 MB — a referência numa página só chegou a 76 676 573 bytes (#820) e, por tema, a 22 819 038 (#878); depois da divisão por módulo a maior mediu 1 843 002 e o changelog, maior página fora dela, 2 196 516 (2026-11-27); a referência tem de ter mais de 50 páginas de módulo; prova que dispara com página um byte acima do teto e com página de referência acima de 3 MB ao lado de um changelog do mesmo tamanho, que passa | página que cresce entre o build local e o deploy (o guard mede o build da suíte) |
| `test_sdist_payload` | entrada com ponto na raiz do **sdist** é allowlist com motivo — o sdist leva o repo inteiro menos um `exclude`, então diretório que uma ferramenta deixa na raiz shippa até alguém notar (`.claude/` custou 12 938 bytes, `.playwright-mcp/` custou 2 623 bytes e shippou até a 0.284.0) | arquivo não-dotted na raiz |
| `test_aiosqlite_thread_guard` | o fixture `autouse` `_no_leaked_aiosqlite_threads` (`tests/conftest.py`) reprova teste que deixa thread do `aiosqlite` viva depois do teardown (#650); prova que dispara com o engine sem `dispose()` que o `test_auth_pages` shippou | fixture de escopo de módulo/sessão marcado `keeps_aiosqlite_threads` (confere no próprio teardown); thread de outra biblioteca |
| `test_root_logging_guard` | o fixture `autouse` `_restore_root_logging` (`tests/conftest.py`) devolve o logger root como o teste o achou: nível, `disabled`, `propagate`, remove e fecha todo handler não-pytest que o teste acrescentou e devolve a trava do `configure_root_once` (sem ela, o `LogUtils` do teste seguinte achava a trava ligada, não reconfigurava, e logava num root em `WARNING` sem handler) (#1020). Projeto scaffoldado importado em processo chama `configure_logging` no root; dentro do `CliRunner.invoke` o `StreamHandler` fica no stream do runner, fechado na volta, e o próximo `INFO` do worker imprimia `--- Logging error ---` na saída de outro comando — medido com `-p no:randomly -n0`, `test_schema_metadata::TestCommand::test_the_scaffold_passes` seguido do repro do `test_db_alembic_errors` falhava 3 de 3. Os casos reconstroem essa forma; medido com o helper trocado por `nullcontext`, 2 dos 3 falham (o nível fica em `INFO` e o `Logging error` chega ao `stderr` seguinte) | estado deixado por fixture de escopo de módulo/sessão (o snapshot é por teste); logger que não é o root; handler pré-existente que o teste fechou |
| `test_table_name_guard` | `__tablename__` declarado em classe de nível de módulo de teste é único na suíte, e nenhum model semeado como string (`__tablename__ = "x"` dentro de literal) repete um desses nomes: a coleta registra a tabela no `BaseModel.metadata` em todo worker, e o CLI importa o model semeado no mesmo processo, então o nome repetido vira `Table 'x' is already defined` conforme a distribuição do xdist (#669, #677); prova que dispara com o `widget` do outbox contra o semeado do `test_db` | nome semeado montado em runtime (f-string, argumento de helper), que o `test_db` usa com nome único por teste; model declarado dentro de função de teste |
| `test_enum_suffix_guard` | toda classe enum do pacote (base `Enum`/`StrEnum`/`IntEnum`/`Flag`/`IntFlag`, ou transitivamente um enum do próprio pacote como `BaseStrEnum`) termina em `Enum`; módulo com `Do not edit by hand` na docstring (código gerado da spec de um provedor) é isento; prova que dispara com o `PdfExtractor(BaseStrEnum)` que shippou, com enum direto da stdlib, e que o gerado passa | enum criado pela API funcional (`Enum("Nome", [...])`), que não é `class` |
| `test_storage_client_signature_guard` | todo método de `DownloadableStore`, `SubjectStorageClient` e `AdminStorageClient` é aceito por `AsyncS3Client`, `LocalObjectStorageClient` e `FakeObjectStorageClient`: posicionais na ordem, keyword-only por nome, mesmo kind e default, extra só com default, `async` e retorno iguais; protocolos concordam nos parâmetros que compartilham; prova que dispara com o `stream_object` sem `chunk_size` que o fake shippou (#757) e com um extra obrigatório | comportamento (quem cobre é `tests/storage/test_download_contract.py`); cliente de storage novo fora de `CLIENTS`; protocolo de storage novo fora de `PROTOCOLS` |
| `test_sqlite_memory_overlap_guard` | módulo de teste com URL SQLite em memória (literal com `sqlite` e `:memory:`) cuja função dispara concorrência (`gather`, `create_task`, `ensure_future`, `TaskGroup`) sem usar `tmp_path` falha, salvo allowlist com motivo; entrada obsoleta falha. Em memória toda sessão divide uma conexão: o segundo writer intercalado leva `cannot start a transaction within a transaction` no `create_test_engine` e some sem erro num `create_async_engine` puro (`tests/testing/test_database_sessions.py`); prova que dispara com o harness do #810 antes do #1059 e com as duas rajadas migradas no #1061 | URL em memória montada em outro módulo (conftest, helper); concorrência iniciada por código que o teste chama, não pelo corpo; função da allowlist que depois passa a gravar de duas sessões |
| `test_deprecation_registry_guard` | nenhuma entrada de `DEPRECATIONS` (`core/deprecation.py`; desde a 1.0.0 só o rename MinIO → S3, `since="1.0.0"`, `removed_in="1.10.0"`) com `removed_in` ≤ `__version__` — a release que alcança a versão apaga o nome e a entrada juntos; janela de pelo menos `MIN_DEPRECATION_MINORS` (10) minors entre `since` e `removed_in` (major conta como janela inteira), que volta a valer depois da 1.0 (`TestPostOneWindow`: 1.2.0 → 1.5.0 falha, 1.2.0 → 1.12.0 passa); `since` não passa da próxima minor; enquanto a versão é 0.x, nenhum `removed_in` é 0.x; nenhum alias de env do SDK (`sdk_declared_env_aliases`) sobrevive a `SDK_ENV_ALIASES_REMOVED_IN`; nome antigo e novo resolvem (caminho pontilhado também: `StorageSettings.minio_kwargs`, e atributo de instância declarado na classe, `ArtifactRegistry.s3`); o `since` é medido contra `RELEASE_UNDER_PREPARATION`, porque o `__version__` só sobe no bump; `RELEASE_UNDER_PREPARATION` (1.0.0) roda as mesmas checagens na versão que o branch vai cortar, antes do bump (`TestReadyForTheRelease`); prova que dispara com versão igual e acima do `removed_in`, janela de 5 minors, `since` no futuro, nome antigo inexistente e parâmetro novo ausente, remoção na 0.400.0, alias de env na versão de remoção (#1065) e sobra na 1.0.0; a superfície da raiz (#1085, `TestRootSurface`): todo caminho do `LAZY_ATTRIBUTES` é subpacote público com o nome no `__all__`, o núcleo resolve pelo `__getattr__` sem aviso e para o mesmo objeto do subpacote, e nenhum dos ~890 nomes que a raiz da 0.x exportava (`tests/_root_names.py`, lido do mapa da 0.392.0 congelado em `mkdocs_hooks/former_root_exports.json`) resolve — cada um levanta `AttributeError` com o ponteiro para o guia de migração; prova que dispara com caminho privado/fora do `__all__`, núcleo que avisa, objeto diferente, o hook da 0.x e erro sem o ponteiro | depreciação que não ganhou entrada (`warnings.warn` à mão num módulo do SDK) |
| `test_root_exports_frozen_guard` | catraca sobre `len(tempest_fastapi_sdk.__all__)` (908 na 0.390.0, 17 desde a 0.392.0): o `__all__` raiz é exatamente o núcleo (`CORE_NAMES` de `_root_exports.py`) mais `__version__` (#1085); nome público novo sai do `__all__` do subpacote do domínio; perder nome sem baixar `ROOT_EXPORT_CEILING` também falha; prova que dispara com 18 e 16 | trocar um nome do núcleo por outro mantém a contagem, mas não a igualdade com `CORE_NAMES` — e mexer em `CORE_NAMES` é decisão de major, que a revisão confere |
| `test_root_import_guard` | nenhum `.py` do SDK (docstring e string que o CLI escreve no projeto do usuário inclusive), template ou `.md` do pacote, teste, página de `docs/`, `README.md`, `mkdocs_hooks/` ou `scripts/` importa da raiz um nome fora do núcleo (`from tempest_fastapi_sdk import X`, em uma linha ou entre parênteses, em prosa, doctest ou string) nem o referencia como `tempest_fastapi_sdk.X` (#1085: depreciado na 0.392.0, `ImportError` desde a 1.0.0); o conjunto de nomes vem de `tests/_root_names.py`; arquivo que mostra o import antigo de propósito (o guia de migração 1.0, a política de depreciação, `tests/core/test_root_surface.py`) fica em `ALLOWED_FILES` com motivo, entrada obsoleta falha; prova que dispara com import de uma linha, entre parênteses, entre parênteses com marcadores `@@if extra@@` de template (o `resources.py.tmpl` do `tempest new` importava `EmailUtils`/`AsyncMinIOClient` da raiz assim e o guard lia `if` como nome — achado pelo `make check` da 1.0.0, com o scaffold quebrando no `ImportError`), em prosa, em doctest, na string do `HELPER_IMPORT` do `openapi fix` e em string multilinha, e com o alvo de `monkeypatch.setattr` | `import tempest_fastapi_sdk as sdk` seguido de `sdk.X` (o apelido não é resolvido); `getattr` com nome calculado — os dois falham em runtime desde a 1.0.0 |
| `test_s3_naming_guard` | nenhum nome com `minio`/`MinIO` volta à superfície pública do pacote (1.0.0: `AsyncMinIOClient` → `AsyncS3Client`, `storage.minio_client` → `storage.s3_client`, `[minio]` → `[s3]`): lê por AST todo `.py` de `tempest_fastapi_sdk/` — arquivo de módulo com `minio` no nome (fora o shim `storage/minio_client.py`, que tem de existir enquanto a entrada dele está registrada), string do `__all__`, função/classe pública de topo, método público e parâmetro de função/método público; passa o nome antigo registrado em `DEPRECATIONS` e o par de `ALLOWED` com motivo (`MINIO_IMAGE`/`MINIO_MC_IMAGE`, imagens do servidor MinIO do compose), entrada obsoleta falha; prova que dispara com o `AsyncMinIOClient` exportado que shippou, com parâmetro e método `minio`, e com módulo `minio_*.py` | prosa (docstring, doc, mensagem de erro) e nome privado; atributo de instância atribuído no corpo (`self.minio = ...`) |
| `test_changelog_migration_guard` | entrada (bullet de topo com as linhas indentadas, ou parágrafo solto) de `[Unreleased]` ou de release depois da 0.389.0 cuja prosa tem `**Quebra` traz uma linha que começa com `**Migração:**` seguida de texto; o marcador dentro de código inline (`` `**Quebra` ``) é menção, não quebra; histórico anterior não é reescrito; prova que dispara com a entrada do `S3Error` da 0.389.0 posta em `[Unreleased]` e numa release futura, com `**Migração:**` vazio e com a linha de migração caída na entrada seguinte (#1065) | quebra escrita sem o marcador `**Quebra`; migração que não diz nada útil |
| `test_wheel_payload` | payload não-`.py` da wheel é exatamente a allowlist | — |

Marcadores de escape: `# docs-guard: skip` (fragmento não-parseável de
propósito, **ou** bloco que é o erro descrito pela seção — é como
`recipes/typing.md` demonstra chamada recusada sem derrubar o guard de tipo),
`# kwargs-guard: skip` (caso que genuinamente não é isso, com docstring
dizendo por quê).

## Timeout: `thread`, não `signal`

`pyproject.toml` configura `timeout = 300` **e** `timeout_method = "thread"`
(#337). Não volte para `signal` para "salvar o resto da suíte":

- **O `signal` é um tiro só, e o tiro pode ser engolido.** Ele arma um
  `SIGALRM` de disparo único e aborta levantando `Failed` (um
  `BaseException`) na thread principal. Levantado dentro de um finalizer
  (`del sys.modules[x]` derrubando o último ref de um recurso), vira
  `Exception ignored in: ... Failed: Timeout`; dentro de um callback do
  `asyncio`, o `Handle._run` loga e segue; dentro de um `with` cujo
  `__exit__` espera o mesmo recurso preso, o cleanup trava de novo. Nada
  rearma o alarme. Medido com teste artificial (timeout de 2 s, prazo de
  15 s, N=10 por cenário): os três cenários ficaram **pendurados 10/10** sob
  `signal` e **encerraram 10/10** sob `thread`, em ≤2,4 s. É o formato do
  que o gate do #336 relatou — o handler disparou dentro do teardown do
  `scaffolded` e o pytest seguiu preso por mais de 40 min —, embora aquele
  travamento específico não tenha se repetido aqui (0 em 40 execuções de
  `tests/agents` + `tests/cli` sob load ~11–22, 0 na suíte inteira).
- **O `thread` mata o processo inteiro** (`os._exit(1)`): os testes
  seguintes não rodam, não sai relatório de cobertura, e o `make check`
  falha no primeiro hang. É a troca certa para o gate — um hang é defeito,
  e 300 s por item está muito acima do item mais lento medido sob carga
  (18,66 s, `test_generic_bounds`, num `make check` de 33 min com load
  entre ~3 e ~17). Em troca, o dump sai de uma thread de timer e
  **inclui a thread principal** (`Stack of MainThread`); o do `signal` pula
  a thread corrente e só mostra a principal pelo traceback do `Failed` — o
  que se perde justamente quando ele é engolido.
- **Custo medido:** 10 000 testes vazios levaram 4,8–5,2 s com `signal` e
  8,5–8,8 s com `thread` (3 execuções de cada, load ~11) — ~0,36 ms por
  item, alguns segundos numa suíte de ~10 200 testes.
- **O que nenhum dos dois cobre:** hang fora de um item. Thread
  **não-daemon** viva no fim da sessão segura o interpretador no
  `threading._shutdown` depois que todo timer já foi cancelado — medido,
  pendurado 3/3 sob os dois métodos. Hoje nenhuma sobra: as que sobrevivem
  à sessão são daemon (workers do `aiosqlite`, `OtelBatchSpanRecordProcessor`,
  `tqdm_monitor`).
- **`faulthandler_timeout` não substitui:** ele só despeja as stacks, uma
  vez, e deixa o processo seguir — medido, o teardown artificial continuou
  pendurado depois do dump. Serve para diagnóstico, não para abortar.

Guard: `test_timeout_method_guard.py` roda a configuração deste repo contra
um teardown que engole o primeiro abort e assere as duas metades — o método
configurado encerra, o `signal` fica preso.

Fixture que abre recurso com thread própria **fecha no teardown**. O
`scaffolded` conectava o `resources.db` do projeto gerado e nunca
desconectava: o worker do `aiosqlite` sobrevivia ao módulo e à sessão, e
quem finalizava a conexão depois era um passe de `gc` no meio de outro
teardown. Hoje ele faz `disconnect()` antes de esquecer os módulos e falha
se alguma thread iniciada pelo módulo ainda estiver viva.

Desde o #650 isso vale para **todo teste**, com guard: o fixture `autouse`
`_no_leaked_aiosqlite_threads` do `tests/conftest.py` reprova o teste que
deixa thread do `aiosqlite` nova viva depois do teardown (lógica em
`tests/_thread_guard.py`, com 1 s de tolerância para a thread que já está
encerrando). Medido antes do fix, com um plugin que conta as threads do
`aiosqlite` vivas depois de cada teardown, rodado antes e depois: 61 dos 94
testes de `test_auth_pages`,
`test_refresh_db` e `test_activation_resend` deixavam engine sem `dispose()`,
e o sintoma era um `RuntimeError: Event loop is closed` intermitente noutro
teste, onde o `gc` resolvia rodar. Fixture de escopo de módulo ou sessão que
é dona da conexão e confere as threads no próprio teardown marca o módulo com
`pytestmark = pytest.mark.keeps_aiosqlite_threads` — hoje só o
`test_scaffold_runtime`.

## Matriz de versão de dependência: `uv run --with`, num subprocess

O lock resolve o **piso** de uma dependência; o consumidor resolve a mais
nova. O `parse_integrity_error` passou verde no lock (SQLAlchemy 2.0.52) e
devolvia `columns=()` para toda unique no 2.1.1 (#367). Não havia mecanismo de
matriz de dependência no repo — a matriz de Python é `make test-matrix`, local, e os testes `docker`
só rodam com daemon —, então o primeiro é o de
`tests/db/test_integrity_sqlalchemy_matrix.py`: um teste `docker`,
parametrizado pelas versões, que reroda o módulo live num subprocess com
`uv run --no-sync --with sqlalchemy==<versão> python -m pytest <módulo>`.

- **Por que subprocess, e não parametrizar no processo:** a versão de um
  pacote já importado não troca dentro do interpretador. Um job de CI por
  versão exigiria docker na CI, que ela não tem.
- **`python -m pytest`, nunca `pytest`.** Medido: o shebang do script
  `.venv/bin/pytest` é o Python do `.venv`, então
  `uv run --with sqlalchemy==2.1.1 pytest ...` importa o 2.0.52 e passa — a
  reprodução do #367 escrita desse jeito deu 7/7 verde no código quebrado;
  com `python -m pytest`, 3 falhas.
- **Premissa conferida.** O teste imprime `sqlalchemy.__version__` pelo mesmo
  `uv run` e compara com a versão pedida antes de rodar a suíte, e falha se o
  subprocess reportar `skipped` — docker ausente no filho não vira verde.
- **`--no-sync`** para o filho não re-sincronizar o `.venv` com os grupos
  default e derrubar os extras do `uv sync --all-extras`.
- **Piso lido do `pyproject.toml`**, não copiado: subir o piso move a matriz.
  A outra ponta é uma versão fixa (a primeira medida com o defeito), não
  "a mais nova" — o teste precisa reproduzir, e resolver a mais nova a cada
  execução troca a medição sem ninguém ver.
- **Container e porta por execução** (`TEMPEST_INTEGRITY_CONTAINER`,
  `TEMPEST_INTEGRITY_PORT`), para o filho não derrubar o container do módulo
  live rodando no processo pai.

Copie o molde para a próxima dependência cujo comportamento o SDK parseia.

## Ao adicionar guard novo

1. **Ele precisa provar que dispara** na forma que de fato shippou. Guard que
   não pode falhar é guard em que ninguém deveria confiar. O padrão da casa é
   um teste que alimenta o guard com o código exato do defeito histórico e
   assere a falha.
2. **Escopo estreito, medido.** Guard largo demais sinaliza teste correto e
   perde credibilidade — foi o que aconteceu na primeira versão do
   `test_vacuous_guard`:
   [`LESSONS.md`](../LESSONS.md#prosa-deduzida-shippa-errada-v02180).
3. **Entre nesta tabela.** `test_agent_docs_guard` falha se um
   `test_*_guard.py` novo não aparecer aqui, ou se uma linha daqui apontar um
   arquivo que não existe.

## Escrevendo o teste

- **Teste que afirma travessia precisa atravessar.** `test_vacuous_guard`
  falha quando o nome ou a docstring afirma ter cruzado processo, réplica ou
  restart ("across processes", "survives a restart") e o corpo não sai do
  lugar. Duas chamadas no mesmo processo não medem nada sobre o que sobrevive
  a ele. Afirmação sobre container ou pacote de sistema é testada
  construindo e rodando o ambiente.
- **Assere o modo de falha real**, não o que a biblioteca deveria fazer:
  status code e mensagem que o usuário vê. O FastAPI não converte
  `ValidationError` levantado dentro do corpo da rota
  ([`LESSONS.md`](../LESSONS.md#prosa-deduzida-shippa-errada-v02180)).
- **`app.routes` não é a lista de rotas do router incluído.** No FastAPI
  0.141.1 o `include_router` guarda uma entrada `_IncludedRouter` em vez de
  achatar as rotas na aplicação, então `{r.path for r in app.routes}` não
  contém nenhum `/auth/*` — e todo `assert "/auth/x" not in paths` passa por
  vacuidade, inclusive com a feature ligada. Asere sobre o `APIRouter` que a
  factory devolveu (`router.routes`) ou sobre `app.openapi()["paths"]`. Achado
  ao montar o kill-switch de signup (v0.272.0), quando 4 testes passavam
  provando nada.
- **Estado de task em background se espera, não se dorme.** `sleep` fixo
  antes de contar o que outra task fez mede a velocidade do runner: o
  `test_scheduler_lease` contava loops aos 200 ms e falhava com `got 0` no CI
  (#322). Faça polling com prazo sobre o próprio estado (ou sobre um
  `asyncio.Event`/`threading.Event` que o código sinaliza), leia tudo que a
  mensagem de erro cita **no mesmo instante** da asserção, e dimensione o
  prazo para limitar a falha, não o sucesso. E o `fakeredis` expira chave
  contra `time.time()`: num host WSL2 o relógio de parede deu salto de
  3,585 s duas vezes em 60 s de amostragem, o que vence um lease de 2 s sem
  stall nenhum — o `leases` do `test_scheduler_lease` fixa esse relógio. Sem
  guard: distinguir `sleep` que espera estado de `sleep` que simula trabalho
  exige ler a intenção do teste.
- **Fake não substitui o artefato real.** Suíte de fake esconde gap de
  design: dois defeitos do caminho de modelo só apareceram rodando peso de
  verdade, e quatro do caminho OO de fila só com broker real. Para superfície
  nova que fala com mundo externo, rode uma vez contra o real
  (`make test-model`, broker local) antes de confiar na suíte.

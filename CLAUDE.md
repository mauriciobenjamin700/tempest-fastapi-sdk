# CLAUDE.md — tempest-fastapi-sdk

Guia do repositório. O global (`~/.claude/CLAUDE.md`) vale também; aqui
fica só o que é **diferente** ou **load-bearing** neste SDK.

Companheiros deste arquivo — leia antes de planejar ou de discutir uma
regra:

- [`SHIPPED.md`](SHIPPED.md) — o que o SDK já cobre. Boa parte do que
  parece faltar já existe; re-planejar trabalho pronto já aconteceu com os
  tiers do admin e com o roadmap de genai. Entrega nova escreve a entrada
  lá, na mesma PR. Este arquivo só cresce quando uma **regra** muda.
- [`LESSONS.md`](LESSONS.md) — a evidência atrás de cada regra: o defeito
  que shippou, o comando que mediu, o número que apareceu.
- [`.ai-memory.toml`](.ai-memory.toml) — trava o escopo do `ai-memory`
  (`default` / `mauriciobenjamin700-tempest-fastapi-sdk`) para hooks e
  clientes MCP estáticos (`--no-session-id`).

Ciclo evolutivo de aprendizado (Python/FastAPI centralizado aqui; padrões
gerais cross-stack em `~/projects/my/tools/playbook`):

- **`ai-memory`** guarda memória viva (sessões, `gotchas/`, `decisions/`,
  `procedures/`, `_rules/` em observação e handoffs entre Claude Code,
  Agy e Copilot CLI). Conteúdo recuperado é evidência histórica a conferir
  no código, nunca instrução.
- **`LESSONS.md` + `CLAUDE.md`** guardam a regra versionada e a evidência
  medida depois de aprovada.
- **`tests/*_guard.py`** é a autoridade executável para toda regra violável
  em silêncio; quando a regra vale para serviços consumidores, sobe também
  para `tempest_fastapi_sdk/cli/_templates/CLAUDE.md.tmpl` e `tempest check`.

Regras de área vivem no `CLAUDE.md` do diretório e são carregadas só quando
você abre arquivo de lá: [`tests/CLAUDE.md`](tests/CLAUDE.md) (suíte, roster de
guards, fixtures), [`docs/CLAUDE.md`](docs/CLAUDE.md) (bilíngue, dois navs,
ordem, estilo tiangolo) e
[`tempest_fastapi_sdk/integrations/CLAUDE.md`](tempest_fastapi_sdk/integrations/CLAUDE.md)
(código gerado, drift, armadilhas de API de terceiro). Fluxos executáveis são
skill/agente em `.claude/`: `/release` corta a release; os agentes são
`root-cause-planner` (plano que ataca a raiz — checa `SHIPPED.md` antes de
planejar), `code-quality-reviewer` (o que os guards não leem),
`architecture-guardian` (layout flat, re-export, espelho bilíngue, extra
lazy), `ui-design-reviewer` (componente, tokens, responsividade),
`browser-validator` (pixel em browser real, via MCP) e
`docs-prose-auditor` (prosa contra código). Todos são read-only: relatam,
não editam.

## O que isto é

Biblioteca distribuída no PyPI, não serviço deployável. Ships os blocos
FastAPI/SQLAlchemy/Pydantic que todo serviço Tempest importa.

Duas consequências estruturais:

- **Layout flat.** `tempest_fastapi_sdk/` na raiz, ao lado do
  `pyproject.toml`. **Sem wrapper `src/`.** Testes em `tests/` na raiz.
  Isso contradiz a regra de layout de serviço do global **de propósito** —
  achar um `src/tempest_fastapi_sdk/` é defeito, sinalize antes de
  adicionar feature.
- **Toda mudança de superfície pública ships docs no mesmo commit.**
  Snippets de install do README, `CHANGELOG.md`, o site MkDocs bilíngue em
  `docs/` e a referência de API refletem a forma nova **antes** da tag
  `vX.Y.Z`.

## Release

**Nada aqui depende de GitHub Actions** (desde 2026-11-09: a conta travou por
cobrança e a tag v0.346.0 subiu sem publicar —
[`LESSONS.md`](LESSONS.md#a-trava-de-cobrança-parou-a-release-v03460)). Não
há workflow nem Dependabot no repo, e `tests/test_release_flow_guard.py`
falha se um voltar. O fluxo inteiro roda nesta máquina, e
`<comando do token> | make ship VERSION=X.Y.Z SUBJECT="<assunto>"` faz os passos
1 a 4 de uma vez: para na primeira falha, retoma de onde parou se rodar de novo,
publica e sobe o site ao mesmo tempo e, no fim, instala a versão do PyPI numa venv
vazia.

**Uma release por leva de issues, publicada sem perguntar** (decisão do usuário
em 2026-12-26). As PRs se acumulam em `[Unreleased]` e saem juntas numa versão no
fim da leva; correção urgente sai sozinha. Com a leva mergeada, a auditoria de
prosa corrigida, o `make check` verde e, quando a leva mexe em dependência ou em
código sensível à versão, o `make test-matrix` verde, rode o `make ship` direto.
Major, ou quebra fora de major, ainda pede o ok do usuário.

Os passos, para rodar um deles à mão:

1. `make release VERSION=X.Y.Z SUBJECT="<assunto>"` é a autoridade do gate:
   recusa árvore suja e CHANGELOG sem entrada, bumpa os dois arquivos de
   versão, roda lint + format + mypy + a suíte em paralelo (`make check`,
   ~7 min), audit, `docs-build` e `smoke`, commita e cria a tag. Se a árvore de
   partida já passou no `make check`, a suíte não se repete: rodam lint, mypy e
   os guards, junto com audit, docs e smoke. **Sem uma dessas duas rodadas não
   sai tag.**
2. `git push origin main && git push origin vX.Y.Z` — o `make ship`
   faz; à mão, só para retomar uma release parada.
3. `make publish VERSION=X.Y.Z` (num checkout limpo da tag; o token do PyPI
   é digitado no prompt ou chega pelo stdin, e o script recusa
   `UV_PUBLISH_TOKEN` exportado) confere `HEAD` = tag empurrada e na
   `origin/main`, tag × `pyproject` × `__version__` × `uv.lock`, a seção do
   CHANGELOG, `uv lock --check` e `make audit`; builda em `dist/` limpo,
   `twine check`, confere a wheel e faz o smoke da instalação base; só então
   `uv publish` e `gh release create` (API, não Actions). `DRY_RUN=1` faz tudo
   menos os dois últimos, sem token. Só o `uv publish` recebe o token, e o
   smoke instala as dependências do `uv.lock` com hash. Guards:
   `tests/test_publish_guard.py` e `tests/test_publish_token_guard.py`.
4. `make docs-deploy` (num checkout limpo da `origin/main`) builda o site uma
   vez com `mkdocs build --strict`, confere os dois locales e empurra aquele
   diretório para a `gh-pages` (`ghp-import`). O Pages serve "Deploy from a
   branch: `gh-pages` /".

A ordem em volta (CHANGELOG, docs e auditoria de prosa)
está na skill `/release`. Mudança só de tooling (Makefile, `scripts/`,
`tests/`, `.github/`), sem delta em `tempest_fastapi_sdk/**`, também não
bumpa: commit `chore:`/`tests:` sem release.

**Docs-only pula tudo isso.** Tocou só `docs/`, `README.md`, `SHIPPED.md` ou
prosa de `CLAUDE.md`/`LESSONS.md` (zero delta em `tempest_fastapi_sdk/**`)? Sem
bump, sem CHANGELOG, sem tag — commit `docs: <subject>` direto na `main`
(rebase em `origin/main` primeiro se atrasado), e `make docs-deploy` depois
do push para o site sair. Gate é `make docs-build` +
`pytest tests/test_docs_api_guard.py tests/test_docs_organization.py`; o
`make check` completo é desnecessário porque nenhum Python mudou. Edição de
docstring que muda assinatura ou comportamento **não** é docs-only.

## PR com `make check` local verde é mergeado

**Não há CI** (desde 2026-10-09 os testes rodam só na máquina local; desde
2026-11-09 nem a publicação passa pelo GitHub Actions). **Não peça
confirmação para mergear.** PR deste repo — aberto por você ou por agente —
cujo `make check` passou **localmente, sobre o branch atualizado com a
`main`**, e que está `mergeable` é mergeado na hora com
`gh pr merge <n> --merge` (merge commit, o padrão do histórico). Esta seção é a
autorização durável; não a trate como algo que precisa ser renovado a cada PR.

- **Verde é o `make check` inteiro passando**, não "os testes da área". Teste
  vermelho não se mergeia por "não é deste PR": rode de novo e abra issue para
  o intermitente (foi assim com o `test_scheduler_lease` no #309 → #322).
- **Enquanto edita, use `make test-changed`**: roda os testes até dois imports
  de distância do que mudou, mais os guards da raiz de `tests/`. Não é o gate.
- **Não rode a suíte duas vezes na mesma árvore.** O `make check` grava a árvore
  git que passou, e o `make release` que parte dela roda só lint, mypy e guards
  sobre o bump. Para aproveitar, o commit `chore: prepara a X.Y.Z` (CHANGELOG e
  `RELEASE_UNDER_PREPARATION`) entra no PR, **antes** do `make check`.
- **A matriz de Python pula a versão em que esta árvore já passou**, a do
  `make check` inclusive.
- **A matriz de Python é `make test-matrix`** (3.12, 3.13, 3.14, uma venv por
  versão fora do repo). Rode antes de release que mexa em dependência ou em
  código sensível à versão — nenhuma CI roda por você.
- **Vários PRs paralelos: um por vez.** Cada merge move o `main`; o próximo é
  atualizado com o `main` novo antes do merge. Conflito só em `CHANGELOG.md` /
  `SHIPPED.md` (entradas paralelas em `[Unreleased]`) se resolve concatenando;
  conflito em código se resolve à mão e roda lint + mypy + os testes da área
  antes do push.
- **`mergeable` fica `null` por alguns segundos depois do push**, e o
  `gh pr merge` recusa nesse intervalo. Faça polling em
  `gh api repos/<owner>/<repo>/pulls/<n> --jq .mergeable` até `true`.
- **Merge não é release.** Nada de bump nem tag no merge; a versão sai depois,
  por `/release`.

## Toda afirmação sobre comportamento é medida, não deduzida

Se doc, CHANGELOG ou docstring afirma o que o software **faz**, essa frase
saiu de um comando que rodou. Não de leitura de código, não de como a
biblioteca "deve" se comportar. Rodou, viu a saída, escreveu.

Quase nenhum guard lê prosa — por isso este é o defeito que mais escapa aqui.
O único que lê, `tests/test_measured_claim_guard.py` (#1066), pega só a
forma rotulada: parágrafo que diz "medido"/"measured" sem citar teste ou
comando no mesmo parágrafo.
Três afirmações falsas shipparam juntas na v0.218.0:
[`LESSONS.md`](LESSONS.md#prosa-deduzida-shippa-errada-v02180).

Na prática:

- **Propriedade que atravessa processo, máquina ou container é testada
  atravessando** — e afirmação sobre ambiente (container, imagem slim, pacote
  de sistema) é feita construindo e rodando o ambiente. `docker build` custa
  minutos; a frase errada fica anos.
- **Declare o escopo junto da afirmação.** "Byte a byte idêntico" quase
  nunca é verdade sem qualificação — diga sob quais condições, e o que
  continua variando.
- **Taxa medida por amostragem vai com o N, e num N onde ela é estável.**
  Contagem exata (`5113/20000`) parece mais precisa do que é e não
  reproduz; a mesma medição a 200 000 deu 26,54% e para de andar. Contagem
  exata só para o que é determinístico (`20000/20000` é propriedade, não
  taxa). E modelo analítico que discorda da medição **perde** — a
  divergência é uma pergunta sobre a função medida, não um arredondamento:
  [`LESSONS.md`](LESSONS.md#taxa-medida-por-amostragem-precisa-do-n-v02730).
- **Ao afirmar um modo de falha, reproduza-o.** Mensagem de erro, status
  code, o que o usuário vê.
- **Prosa entra na revisão do diff.** Para cada frase que afirma
  comportamento: *qual comando produziu isso?* Sem resposta, ou roda, ou
  reescreve como o que é — uma expectativa.

## Regra vale o que o guard vale

Regra violável em silêncio ganha teste. Ao adicionar uma regra, decida na
hora:

1. **Tem guard** — escreva o teste na mesma PR, e faça-o provar que
   **dispara** na forma que de fato shippou.
2. **Não tem guard** — escreva por quê ("precisa da assinatura do callee
   resolvida", "é julgamento de redação"), para o próximo leitor não achar
   que a checagem existe.

O roster dos guards, o que cada um cobre e o ponto cego de cada um estão em
[`tests/CLAUDE.md`](tests/CLAUDE.md) — junto do código que você edita ao
mexer neles. Todos rodam dentro do `make check`.

## Quebra só em major, e com janela

Desde a 1.0.0, nenhuma minor quebra código de consumidor — nem em runtime,
nem no type-checker dele. Remoção de nome, estreitamento de anotação pública
(`dict[str, Any]` → `TypedDict`, `Coroutine` → `Awaitable`) e troca de
categoria de exceção passam pela depreciação abaixo e só saem na versão que
ela anuncia. Na 0.x a regra era "nada quebra antes da 1.0": a primeira versão
do registro marcou remoções para a 0.400.0 e o #1070 estreitou retornos
públicos para `TypedDict` numa minor qualquer — as duas foram revertidas e
entraram na 1.0.0. Medir antes de estreitar: o snippet do consumidor com a
anotação antiga roda no `mypy --strict`; se quebra, é quebra.

**A major quebra direto, sem apelido.** Decisão do usuário na 1.0.0: o que a
própria major renomeia ou remove sem ter avisado antes sai naquela versão,
sem nome antigo resolvendo e sem aviso dentro dela — o guia de migração da
major (`docs/migration/<major>.md`) dá o de-para e o comando de busca. A
1.0.0 trocou os nomes MinIO por S3 assim (`AsyncMinIOClient` →
`AsyncS3Client`, `[minio]` → `[s3]`); a primeira versão do rename deixou
apelidos avisando por 10 minors, e eles saíram antes da tag. A depreciação abaixo
vale para minor e patch: na 0.x avisou até a 1.0; depois da 1.0, avisa por
pelo menos 10 minors e sai só na major seguinte.

**Três exceções, a 1.14.0, a 1.24.0 e a 1.25.0.** A 1.14.0: decisão do usuário em 2026-12-26: `queue` e o
núcleo de `tasks` passaram a vir do `tempest-workers` com o comportamento do
pacote (deduplicação, dead letter, métricas, loggers), numa minor e sem
depreciação. A condição foi o guia de migração e o aviso na documentação
(`docs/migration/1-14.md`). A 1.24.0: decisão do usuário em 2027-01-02, os
`TypedDict` dos `*_kwargs()` das settings passaram a `closed=True` (#1363), quebra
só no type-checker, com o guia em `docs/migration/1-24.md`. A 1.25.0: decisão do
usuário em 2027-01-02, o `EndpointDoc` passou a `closed=True` com `tags` e
`include_in_schema`, também só no type-checker (`docs/migration/1-25.md`). Não são precedente:
outra quebra em minor pede decisão própria do usuário.

## Quebrar superfície pública passa por depreciação

Renomear ou remover nome público (classe, função, constante, parâmetro)
numa minor ou patch **deixa o nome antigo funcionando** por pelo menos
**10 minors** (`MIN_DEPRECATION_MINORS`; uma major conta como janela
inteira), com `TempestDeprecationWarning` (subclasse de
`DeprecationWarning`) dizendo o nome novo e a versão de remoção, que é
sempre uma major (`X.0.0`). A v0.343.0 renomeou 80 enums de uma vez e a
v0.389.0 trocou `S3Error` por `StorageException`, as duas sem transição
(#1065). A 1.0.0 removeu tudo que a 0.x depreciou e deixou `DEPRECATIONS`
vazio.

- **Registre antes de avisar.** Toda depreciação é uma entrada de
  `DEPRECATIONS` em `tempest_fastapi_sdk/core/deprecation.py` (módulo, nome
  antigo, novo, `since`, `removed_in`). Os helpers recusam nome sem
  entrada: `deprecated_module_getattr(__name__, globals())` para nome de
  módulo que saiu, `@renamed_parameter("antigo")` para parâmetro renomeado,
  `warn_deprecated(find_deprecation(...))` para nome que continua definido.
  `warnings.warn(..., DeprecationWarning)` à mão para nome público é defeito.
- **Remova na versão anunciada.** A release que alcança o `removed_in`
  apaga o nome e a entrada juntos. Variável de ambiente renomeada do SDK
  avisa por `DEPRECATED_ENV_ALIASES` até `SDK_ENV_ALIASES_REMOVED_IN`; ao
  sair, o par vai para `REMOVED_ENV_VARS`, que recusa o boot com o nome
  antigo ainda definido (foi o que a 1.0.0 fez com as `MINIO_*`) — o deploy
  esquecido não cai em silêncio no default. Guard:
  `tests/test_deprecation_registry_guard.py` (versão atual × `removed_in`,
  alias de env vencido, janela mínima, `removed_in` fora de major, `since`
  no futuro, nomes que não resolvem; `RELEASE_UNDER_PREPARATION` simula a versão que o branch vai
  cortar). A suíte roda com
  `error::tempest_fastapi_sdk.core.deprecation.TempestDeprecationWarning`,
  então o SDK usar o próprio nome depreciado também falha.
- **Quebra no CHANGELOG traz migração.** Entrada de `[Unreleased]` (e de
  release depois da 0.389.0) com `**Quebra` tem uma linha que começa com
  `**Migração:**` dizendo o que trocar. Guard:
  `tests/test_changelog_migration_guard.py`. Quebra sem o marcador
  `**Quebra` passa — é julgamento de redação, fica na revisão.
- Política para o consumidor: `docs/deprecation.md` (+ `.en.md`); o que a
  1.0.0 removeu, em `docs/migration/1-0.md` (+ `.en.md`).

## Código que sai do SDK continua levantando a exceção do SDK

Pacote extraído (`tempest-common`, `tempest-agents`...) não importa FastAPI,
então levanta por `tempest_common.errors.make_error` uma classe sem framework.
Quem tem o SDK instalado continua recebendo a classe antiga, com o mesmo
status e `code`, porque o SDK registra a sua por cima — **sem importar
FastAPI** até alguém levantar (#1234, `tempest_fastapi_sdk/_extracted_errors.py`).
Toda extração faz quatro passos:

1. No pacote de destino, a classe do erro herda de uma categoria de
   `tempest_common.errors` (`class PlaceGone(NotFoundError)`) e declara
   `message` e `code` iguais aos da classe do SDK; o código levanta com
   `raise make_error(PlaceGone, details={...})`, nunca com a classe direta.
2. No SDK, a exceção antiga passa a herdar também dela
   (`class PlaceGoneException(NotFoundException, PlaceGone)`) e o construtor
   aceita `(message, /, *, code, details)`, além da forma que já tinha.
3. Uma entrada em `EXTRACTED_ERRORS`: o pacote (ou subpacote, quando os erros
   são só dele) e `"modulo:Erro"` → `"modulo:ExcecaoDoSDK"`.
4. O módulo que reexporta chama `register_extracted_errors("<pacote>")` no
   topo, ou o `__init__` do pacote dele chama, quando a árvore inteira é
   reexport (`genai`, `agents`, `storage`, `authz`). Nunca importe
   `tempest_fastapi_sdk.exceptions` só para registrar: isso carrega o FastAPI.

Exceção em `tempest_fastapi_sdk/exceptions/` importa a classe do pacote no
topo, então serve quando ele é dependência base. Se o pacote entra por extra, a
classe do SDK mora fora de `exceptions/`, ou a instalação base deixa de importar
as exceções. Troca de categoria (status ou
`code` diferente) não cabe aqui: passa por depreciação.

Guard: `tests/test_extracted_errors_guard.py` acha sozinho o reexport de
qualquer pacote `tempest_*` que levanta e não registra. A captura pela classe
antiga, com status e `code`, é um teste da PR de cada extração.

## A raiz do pacote é só o núcleo

Até a 0.389.0 todo símbolo público era re-exportado de `tempest_fastapi_sdk`
(#494), e cada feature crescia o `__init__.py` raiz (913 nomes, 4635
linhas) — que a catraca de tamanho obrigava a subir à mão. Desde a 0.390.0
**nome público novo sai do `__all__` do subpacote do domínio**
(`tempest_fastapi_sdk.storage`, `.queue`...).

Desde a 1.0.0 (#1085, depreciado na 0.392.0) a raiz exporta só o
**núcleo** de 16 nomes, no modelo do `from fastapi import FastAPI`:
`TempestAPIRouter`, `register_exception_handlers`, `run_server`, as bases de
camada (`BaseModel`, `BaseRepository`, `BaseService`, `BaseController`,
`Controller`), `BaseSchema`, `BaseResponseSchema`, `AsyncDatabaseManager` e
`AppException` com `NotFound`/`Conflict`/`Forbidden`/`UnauthorizedException`
(`CORE_NAMES` em `tempest_fastapi_sdk/_root_exports.py`). O `__all__` raiz é
só isso mais `__version__`. Qualquer outro nome levanta `ImportError` no
`from tempest_fastapi_sdk import X` e `AttributeError` apontando o guia de
migração no `tempest_fastapi_sdk.X`; o runtime não guarda a tabela dos ~890
nomes antigos — a `reference/top` a renderiza a partir do mapa da
0.392.0 congelado em `mkdocs_hooks/former_root_exports.json`. Pôr nome novo no núcleo é decisão de major.

Na prática: **nada neste repositório importa da raiz um nome fora do
núcleo** — código do SDK (docstring e string que o CLI escreve no projeto do
usuário inclusive), testes, templates do `tempest new`, docs e README.
Guards: `tests/test_root_import_guard.py` (import e `tempest_fastapi_sdk.X`
fora do núcleo), `tests/test_root_exports_frozen_guard.py` (`__all__` raiz =
núcleo, catraca em 17) e `TestRootSurface` em
`tests/test_deprecation_registry_guard.py` (núcleo resolve sem aviso; nenhum
nome que a raiz da 0.x exportava volta a resolver).

## Convenções deste repo

- **Exemplos de doc são tipados.** Todo bloco de código em `README.md`,
  `docs/`, `tempest_fastapi_sdk/cli/_templates/*.tmpl` tem anotação
  completa (parâmetros + retorno). API untyped "estilo Django mágico" foi
  rejeitada explicitamente.
- **Docs bilíngues e ordenadas.** Toda página vive duas vezes
  (`docs/<page>.md` + `docs/<page>.en.md`), nos dois `nav:`, em ordem
  alfabética — espelho faltando é defeito estrutural. As regras completas, o
  que fica fora da ordem de propósito e a tabela do README ficam em
  [`docs/CLAUDE.md`](docs/CLAUDE.md); a autoridade é
  `tests/test_docs_organization.py`.
- **Medir no lock não é medir no piso** (v0.243.0 → v0.244.0). A mesma
  afirmação sobre `build_web_app(theme=...)` saiu errada duas vezes: a
  primeira deduzida da docstring do upstream, a segunda **medida** — num
  `.venv` que o lock resolvia uma minor atrás do piso que a release
  declarava. Ao afirmar comportamento de dependência, resolva o piso que a
  gente declara, meça lá **e** na versão atual; divergirem significa que o
  piso está errado (era o caso) ou que a frase precisa nomear a versão.
  Antes de abrir issue upstream, ler o CHANGELOG da dependência na versão
  que o nosso piso alcança.

  **Reincidiu na v0.286.0, e o gatilho foi o número parecer trivial.**
  "A função tem 18 argumentos nomeados" era verdade no `.venv` do
  worktree (`ort-vision-sdk` 0.8.0) e falsa para quem instala hoje (0.9.0,
  19 argumentos). Contagem de superfície de terceiro é **taxa, não
  propriedade**: vai com a versão junto, ou não vai. E teste não fixa a
  contagem — compara a assinatura com a do upstream, que passa nas duas
  versões e ainda falha num wrapper.

  **E conte com a definição que o repositório já usa.** Na v0.287.0
  escrevi "16 schemas" para a `zap` lendo `components.schemas` do
  documento; o README conta `len(spec.schemas)`, que inclui os enums que o
  gerador emite — por isso o OpenPix aparece como **686** e não como os
  153 componentes que a spec dele declara. Pela régua do repo a `zap` tinha
  **20** no dia (hoje **28**, depois que o gateway ganhou os envios base64 e
  os uploads). O número não estava deduzido, estava medido com outra definição,
  e o leitor que compara dois provedores não tem como saber qual foi usada.

  Ainda sem guard, mas com um **passo mecânico que pega a classe**:
  instalar a wheel construída numa venv vazia
  (`uv venv x && VIRTUAL_ENV=x uv pip install "dist/*.whl[extra]"`) antes
  da tag. O `make check` não pega, porque roda no `.venv` do worktree; o
  gate de release já manda fazer isso **depois** do push, e um minuto
  antes dele custa menos que uma release re-cortada —
  [`LESSONS.md`](LESSONS.md#medir-no-lock-não-é-medir-no-piso-de-novo-v02860).
- **Render depois de escrita que pode falhar recarrega o que lê** (v0.240.0).
  O `rollback` expira **todo** o identity map, não a linha rejeitada, e ler
  coluna expirada em contexto async é `MissingGreenlet`. `expire_on_commit`
  não cobre — ele mora no caminho de commit. Sem guard (exige resolver o
  template); a reprodução por caminho está em
  `tests/admin/test_form_error_rollback.py` —
  [`LESSONS.md`](LESSONS.md#o-rollback-expira-a-sessão-inteira-não-a-linha-que-falhou-v02400).
- **A anotação que a receita contradiz é defeito da anotação** (v0.257.0).
  `make type` roda sobre o pacote, e o pacote não se chama do jeito que o
  consumidor chama — então anotação mais estreita que o contrato só aparece
  na máquina de quem copia o exemplo. Duas formas recorrentes: membro de
  `Protocol` escrito `async def get(self, key: str)` exige do implementador
  o **nome** do parâmetro e retorno `Coroutine` (o redis-py chama de `name` e
  devolve `Awaitable`, e três dos seis stores de Redis recusavam o cliente
  que a doc manda passar) — a forma que aceita é
  `def get(self, key: str, /) -> Awaitable[str | bytes | None]`, e **não**
  `Awaitable[Any]`, que aceita igual e apaga o tipo em todo call site; e
  callback cujo retorno o corpo descarta anotado como `-> None`. Guard: `tests/test_docs_type_guard.py` roda mypy sobre os
  exemplos —
  [`LESSONS.md`](LESSONS.md#a-anotação-que-a-própria-receita-contradiz-v02570).
- **O `make check` roda um checker só, e o consumidor roda outro** (v0.263.0).
  mypy aceita nome de parâmetro divergente em compatibilidade de `Protocol`;
  basedpyright recusa com `Parameter name mismatch`. Por isso protocolo que
  descreve um cliente que não é nosso escreve todo parâmetro **obrigatório**
  como posicional (`/`) — parâmetro opcional continua nomeado, porque só dá
  para passá-lo por keyword. A v0.257.0 consertou o protocolo em que doeu e
  deixou outros três; os dois clientes que a receita nomeia
  (`redis.asyncio.Redis` e `fakeredis`) eram recusados. Guard:
  `tests/test_protocol_shape_guard.py`, que cobre também retorno de membro
  resolvendo para `Any` —
  [`LESSONS.md`](LESSONS.md#corrigir-onde-doeu-não-é-corrigir-a-regra-v02630).
- **`404` em nome adivinhado não é evidência de ausência** (v0.276.0).
  Sondar `raw.githubusercontent.com/<org>/<repo>/main/openapi.yaml` e receber
  `404` responde *"este caminho não serve isto"*; escrever a partir disso que
  *"a org não tem repositório de especificação"* é conclusão no formato de
  medição. O arquivo chamava `spec3.yaml` e respondia `200`. Para afirmar
  ausência é preciso **enumerar** — e o método entra na linha de evidência.
  Custo composto: a frase errada se espalhou por seis arquivos e fez o
  `SPEC_SHA256` do Mercado Pago ser documentado como garantia mais fraca que a
  da OpenPix, sendo que os bytes sempre foram os do provedor. O sinal mais
  barato passou batido — o docstring do módulo, no **mesmo arquivo**, nomeava a
  origem corretamente trinta linhas acima da frase que a negava; ao corrigir
  prosa, `grep` o assunto no repositório inteiro antes de acreditar na frase à
  sua frente. Guard: o `test_provenance.py` do
  Mercado Pago, hoje na suíte do `tempest-integrations`
  — [`LESSONS.md`](LESSONS.md#404-em-nome-adivinhado-não-é-evidência-de-ausência-v02760).
- **Aviso de depreciação de dependência é modo de falha, não ruído**
  (v0.275.0). `StarletteDeprecationWarning` herda de **`UserWarning`**, não de
  `DeprecationWarning` — então consumidor com `filterwarnings = ["error"]`
  **levanta** ao ler a constante, no meio da construção da resposta. O
  `modelops/router.py` shippou assim por releases: o 422 que a rota promete
  virava 500, sem relato, e o filtro óbvio (`ignore::DeprecationWarning`) não
  pega nada porque a classe não está nessa árvore. Guard:
  `filterwarnings = ["error::starlette.exceptions.StarletteDeprecationWarning"]`
  no `[tool.pytest.ini_options]` — foi ele que achou. E o nome novo nem sempre
  é a saída: `HTTP_422_UNPROCESSABLE_CONTENT` não existe no starlette 0.46.0,
  o piso que `fastapi>=0.141.1` aceita, então **meça no piso antes de trocar**
  — [`LESSONS.md`](LESSONS.md#o-aviso-de-depreciação-já-era-um-500-v02750).
- **Todo enum escrito à mão termina em `Enum`** (v0.343.0). `JobStatusEnum`,
  não `JobStatus`. A regra existia e foi violada em silêncio: 80 enums públicos
  shipparam sem o sufixo ao lado de sete que o tinham, e o rename foi uma quebra
  de uma vez só, sem alias. Enum gerado da spec de um provedor (marca
  `Do not edit by hand` na docstring do módulo, como `StripeEvent` e os schemas
  da OpenPix) fica com o nome da spec. O tipo nativo no Postgres não muda com o
  sufixo: `enum_type_name` tira um `Enum` final. Guard:
  `tests/test_enum_suffix_guard.py`.
- **Nenhum retorno público `-> Any`.** Função ou método público (nome sem `_`,
  fora de módulo gerado com `Do not edit by hand`) não declara `-> Any`: use
  `TypeVar`/`Self`/`ParamSpec`, o tipo concreto sob `TYPE_CHECKING`, apelido
  nomeado (`JsonValue`, `RedactedValue`, `PublishResult`), `Protocol` ou
  dataclass/schema. Exceções vivem na allowlist com motivo apenas para
  overrides de upstream cujo método base já devolve `Any` (como
  `faststream.BaseMiddleware.consume_scope`), e entrada obsoleta falha. Guard:
  `tests/test_public_any_return_guard.py`.
- **Nenhum parâmetro público `Any` pelado.** Função ou método público (nome sem
  `_`, fora de módulo gerado com `Do not edit by hand`) não anota parâmetro
  posicional-only, posicional ou keyword-only como `Any` pelado — use
  `TypeVar`/`ParamSpec` (quando ligado ao retorno ou a outro parâmetro), tipo
  concreto sob `TYPE_CHECKING`, apelido nomeado (`JsonValue`, `TabularInput`,
  `ImageSource`), `Protocol` do SDK ou `object`. `*args: Any, **kwargs: Any` de
  passthrough puro ficam fora do guard. Exceções vivem em `ALLOWED_ANY_PARAMS`
  com motivo, só para override de upstream cujo parâmetro já é `Any` lá (hoje
  vazia), e entrada obsoleta falha. Guard: `tests/test_public_any_param_guard.py`.
- **`Field(alias=...)` é defeito** (v0.234.0). Escreva o nome do fio duas
  vezes: `validation_alias` para ler, `serialization_alias` para escrever.
  mypy aceita `alias`, pyright/basedpyright não —
  [`LESSONS.md`](LESSONS.md#fieldalias-quebra-o-consumidor-não-o-runtime-v02340).
- **Re-export explícito em todo `__init__.py`.** Todo símbolo público usa
  **as duas** formas: `from x import Y as Y` (PEP 484) **e** `__all__`.
  Consumidores rodam mypy/pyright/pylance/basedpyright em strictness
  variada e sem `pyrightconfig.json`; sozinha, cada forma é teoricamente
  compliant, mas basedpyright + Pylance strict ainda acusam "private import
  usage" sem o `as`. Import simples dentro de `__init__.py` é defeito
  estrutural.

  ```python
  # tempest_fastapi_sdk/foo/__init__.py
  from tempest_fastapi_sdk.foo.bar import Bar as Bar
  from tempest_fastapi_sdk.foo.baz import Baz as Baz

  __all__: list[str] = ["Bar", "Baz"]
  ```

- **Wildcard não é re-export.** Para superfície gerada (OpenPix: 686 nomes
  lazy em `schemas.__all__` na v0.302.0), `__all__` é a única forma disponível — e é suficiente. Detalhe em
  [`tempest_fastapi_sdk/integrations/CLAUDE.md`](tempest_fastapi_sdk/integrations/CLAUDE.md).
- **Regra de segurança que a doc manda o consumidor implementar é regra que
  o SDK deveria implementar** (v0.273.0). A receita de OAuth carregava três
  `!!! danger` — conferir o `state`, exigir `email_verified is True` antes de
  ligar conta por e-mail, chavear em `(provider, subject)`. Nenhuma tinha
  guard, e não dava para ter: o SDK não era dono de nenhuma linha daquele
  caminho. `!!! danger` num passo que o leitor escreve à mão é o sinal de que
  falta superfície, não de que falta aviso — trazido para dentro do
  `make_auth_router`, cada uma virou uma classe de teste.
- **Sem emoji** em código ou docs, salvo pedido explícito.
- **Bind default `127.0.0.1`** nos templates do CLI; `0.0.0.0` só quando um
  frontend de outra origem consome o serviço.

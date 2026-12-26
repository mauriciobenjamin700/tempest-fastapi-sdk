# LESSONS.md — as evidências por trás das regras

`CLAUDE.md` enuncia as regras. Este arquivo guarda **por que** cada uma
existe: o defeito que shippou, o comando que mediu, o número que apareceu.
Consulte quando a regra parecer exagerada — ela quase sempre é a cicatriz
de algo que passou por revisão manual e escapou.

## A trava de cobrança parou a release (v0.346.0)

Em 2026-11-09 a conta do GitHub foi travada por cobrança. A tag v0.346.0
(`e7f449d2`) chegou ao remoto e nada publicou: o `release-pypi.yml` era o
único caminho até o PyPI, e um job que não começa não falha em lugar nenhum
que alguém esteja olhando. A regra desde então é custo zero no GitHub fora da
org `7rc`, e este repo deixou de depender de GitHub Actions em tudo.

O que cada workflow fazia virou target local: a publicação é `make publish`
(os mesmos passos, na mesma ordem, com `uv publish` e um token do PyPI no
lugar do trusted publishing por OIDC, que só existe dentro do Actions), o
site é `make docs-deploy` (empurra o build para a branch `gh-pages`), e o
audit continua dentro do `make release` e do `make publish`. Os arquivos
foram **apagados**, não desativados: workflow desativado no repo é um clique
de voltar a rodar, e o guard (`tests/test_release_flow_guard.py`) recusa
qualquer um que reapareça.

**O que se perdeu, de propósito:** o audit diário. Advisory novo agora
aparece no próximo `make release`/`make publish`, ou num `make audit` à mão
— não na manhã seguinte.

## O timeout disparou, foi engolido, e nada rearmou (#337)

Com load ~20, o gate do #336 ficou mais de 40 min parado no teardown do
`scaffolded` (`tests/cli/test_scaffold_runtime.py`): o handler do
`pytest-timeout` tinha disparado **lá dentro** e o teste não acabou. A
primeira hipótese da issue era um lock de import disputado; medido, não é
o que impede o abort — um lock comum e um lock de import presos por outra
thread foram abortados pelo `signal` (uma execução de cada, os dois em
~3 s com timeout de 3 s).

O que o `signal` não aborta é o hang em que o **único** `Failed` que ele
levanta cai num lugar que o come. Ele arma um `SIGALRM` de disparo único;
se o `BaseException` nasce dentro de um finalizer (`del sys.modules[x]`
derrubando o último ref de um recurso), vira `Exception ignored in:
... Failed: Timeout` e o teardown segue para o próximo finalizer; dentro de
um callback do loop, o `Handle._run` loga e segue; dentro de um `with`, o
`__exit__` espera o mesmo recurso preso. Nos três cenários artificiais o
`signal` ficou pendurado 10/10 e o `thread` encerrou 10/10.

A fixture tinha um recurso exatamente desse tipo: conectava o
`resources.db` do projeto gerado e nunca desconectava, e o worker do
`aiosqlite` sobrevivia ao módulo e à sessão inteira (o levantamento de
threads na suíte completa achou worker do `aiosqlite` vivo depois do item
em mais treze arquivos de teste e três workers ainda vivos no fim da
sessão, todos daemon). O travamento original não se
repetiu — 0 em 40 execuções de `tests/agents` + `tests/cli` sob load
~11–22 antes da correção, 0 na suíte inteira —, então a correção não
depende de ter achado qual finalizer travou: o teardown agora fecha o
banco e falha se sobrar thread, e o timeout passou a um método que nada
dentro do teste consegue engolir (`os._exit`).

**A lição:** um timeout cooperativo é tão forte quanto o lugar mais fraco
por onde a exceção dele passa. Mecanismo de abort em gate precisa ser
preemptivo; o graceful só vale quando o hang coopera, e hang não coopera.

## O cancel que a dependência engoliu segurou o CI por 2h20 (v0.299.0)

O job de Python 3.11 do PR #301 ficou 2h20 em "Run tests" até
`force-cancel`; 3.12 e 3.13 do mesmo commit passaram em ~20 min. O
palpite na hora foi "os testes de genai são pesados" — o log dizia outra
coisa: `tests/genai` inteiro levou 30s (14:43:01 → 14:43:31), e a última
linha antes do silêncio foi `tests/tasks/test_scheduler.py`. O arquivo
seguinte, `test_scheduler_lease.py`, nunca terminou.

Isolado, o arquivo passou 15/15; `tests/tasks` preso a um núcleo, 5/5. A
reprodução veio de um probe que abre e fecha o `lifespan` com lease em
instantes aleatórios: em 3.11 o exit ficava preso a cada ~20 runs, em
3.12 zero em 200. A causa é do CPython 3.11: `asyncio.wait_for` devolve o
resultado quando o futuro interno completa no mesmo tick do cancel de
fora, e o `fakeredis` espera cada resposta por ele. Instrumentado, o
`redis.asyncio.lock.Lock.do_extend` retornou com a task em
`cancelling()` 156 vezes em 1000 runs.

O defeito do SDK era depender do `CancelledError` chegar: o supervisor
do lease continuava renovando, e o `lifespan` esperava por ele para
sempre. Um segundo defeito morava junto: o `suppress(CancelledError)` em
volta do `await supervisor` engolia também o cancel do **próprio**
shutdown — medido, o `wait_for(timeout=5)` em volta do exit retornava
normal em 5,0s, sem `TimeoutError`.

Três correções, uma por camada: o loop checa `current_task().cancelling()`
a cada volta; o exit só absorve o cancel do supervisor; e o CI ganhou
`timeout-minutes: 45` no job e `pytest-timeout` (`timeout = 300`), porque
um hang tem que virar falha em minutos. O teste que reproduz o hang usa um
lock que engole só o **primeiro** cancel — engolir todos fazia o código
antigo pendurar a suíte em vez de falhar nela.

## O número que ninguém pode reproduzir não é medição (v0.292.3)

Três lugares deste repositório relatavam a separação do reconhecimento
facial, nominalmente "a mesma medição", com três séries diferentes:
0,877/0,180 na receita, 0,904-0,960/0,225 no `recognizer.py`, e
0,920-0,971/0,208 mais "15 ms versus 54 ms" no `models.py`. As listas de
transformações também divergiam.

Não dava para dizer qual estava certa, porque **a foto de grupo por trás
de todas elas nunca entrou no repositório**. Uma medição cuja entrada mora
no disco de quem mediu não é verificável por ninguém — nem pelo próprio
autor, seis meses depois. Ela tem a forma de evidência e a função de
folclore.

A saída não foi escolher uma das três: foi tornar a medição possível.
O `face_separation.py` (hoje em `scripts/` do repositório do `tempest-faces`)
gera as seis faces com `sdxl-turbo` em seeds fixas, mede os dois packs e imprime as duas pontas. Entrada versionada,
saída reproduzível, e de quebra nenhuma biometria de pessoa real
distribuída no pacote. O custo entra declarado na prosa — retrato gerado é
o extremo fácil da faixa.

**A regra que faltava:** ao afirmar um número medido, pergunte onde mora a
entrada. Se a resposta não for "no repositório", o número não é
reproduzível e a frase precisa ou da entrada junto, ou de um gerador
versionado, ou de uma declaração explícita de que é um caso privado.

### E o número reproduzível ainda pode ter a causa errada

A mesma varredura mediu a outra afirmação: "0 itens com a instrução
concatenada, 20 com ela no turno `system`". O documento também não estava
versionado, então reconstruí um equivalente — 24.086 caracteres, 20 itens
plantados — e a primeira medição não reproduziu nada parecido: **os dois
modos falhavam igual**.

Só que a explicação não era "a doc está errada". Era `num_ctx`. O Ollama
trunca em 4096 tokens por default, **em silêncio**, e 24 mil caracteres
não cabem:

| `num_ctx` | em `system` | concatenada |
| --- | --- | --- |
| 4096 | 0, 6, 5 | erro, 2, 1 |
| 16384 | 20, 20, 20 | 20, 20, 20 |

Com a janela certa, as duas formas acertam tudo. A afirmação original
tinha capturado um efeito **real** — sob truncamento, a instrução no turno
`system` sobrevive porque não disputa espaço com o documento — e o
atribuído à causa errada, comparando dois regimes como se fosse um.

Duas lições em cima disso. Uma: medir uma variável exige fixar as outras,
e "o default da dependência" é uma variável, não uma constante. Outra: a
primeira reprodução que discorda da doc é uma **pergunta**, não um
veredito — aqui, três iterações separaram "a doc está errada" de "a doc
descreve o regime truncado sem dizer que é o regime truncado".

## O guard lia a cerca, e a referência de API renderiza a docstring (v0.292.2)

A v0.257.0 rodou o `test_docs_type_guard` pela primeira vez — mypy sobre
**1999 blocos** de código em 226 arquivos — e colheu 162 achados. Um
deles era `emb._embed_many` passado ao `BatchScheduler`: método privado
e **síncrono**, num scheduler que faz `await handler(batch)`.

Três releases depois, a mesma chamada seguia em dois lugares:

1. **A docstring do próprio `BatchScheduler`**, que é o que a página de
   referência renderiza via `mkdocstrings`.
2. **Um bullet de prosa** em `genai-examples.md`, escrito com crases em
   vez de cerca.

O guard leu os 1999 blocos cercados e nenhum dos dois. Quem copiasse da
referência de API recebia
`TypeError: object list can't be used in 'await' expression` na primeira
chamada.

A lição não é "o guard falhou" — ele fez exatamente o que diz fazer. É
que **a superfície que o leitor lê é maior que a superfície que o guard
lê**, e a diferença é invisível: as duas renderizam igual no site. Ao
escrever um guard de exemplo, escreva junto de onde ele **não** olha; e
ao corrigir um exemplo, procure a mesma chamada nas três formas em que
este repo a escreve — bloco cercado, docstring e crase inline.

O guard novo (`tests/test_docstring_example_guard.py`) fecha a fatia
barata e sem falso positivo: linha `>>>` de docstring não chama atributo
privado. 139 docstrings com exemplo, zero violações depois da correção.
Tipar exemplo de docstring é outro trabalho, bem maior — eles nomeiam
variáveis livres (`embedder`) que só a prosa define, então nenhum checker
resolve o snippet isolado.

## A correção da prosa parou onde o grep parou (v0.292.1)

A v0.292.0 corrigiu o código, corrigiu a receita de banco nas duas
línguas — e deixou a tabela "Filter dict conventions" do `README.md`
dizendo ``| `{"col": None}` | filter is skipped (omit-when-None
semantics) |``. O README é o que o PyPI renderiza, então a página mais
lida do pacote ficou a única ensinando o comportamento removido, numa
release cujo próprio CHANGELOG reclama de doc que ensina o que o
código descarta.

Junto veio a docstring de `Q.resolve`, imediatamente acima do laço que
chama `build_filter_condition`: afirmava o descarte que aquela mesma
release tinha tirado. `TestQTree` já fixava o comportamento certo, ou
seja, **a docstring vinha sendo contradita por um teste verde** — o que
mostra o limite do que a suíte cobre: nenhum guard lê prosa, nem a que
está encostada no código que ele testa.

O método que teria pego: ao corrigir uma afirmação de comportamento,
`grep` o **assunto** no repositório inteiro, não o arquivo em que ele
apareceu. O eco é a lição da v0.263.0 — corrigir onde doeu não é
corrigir a regra.

### E o grep do assunto também para, se for grep da redação

A primeira varredura desta release achou duas passagens e declarou o
repositório limpo. Havia uma terceira:
`docs/recipes/offline-sync.md:275` e `.en.md:275` fechavam a seção de
operadores com "um valor `None` ignora a condição, igual a qualquer
outro filtro" — errado em duas dimensões, porque `__ne` com `None`
virou `IS NOT NULL` e os outros quatro passaram a avisar.

Ela escapou porque o grep procurou a **redação** que o README usava
(`filter is skipped`, `omit-when-None`), e esta passagem é uma
paráfrase que não contém nenhuma das duas. Quem a achou foi o
`docs-prose-auditor`, lendo por significado.

O corolário prático: para prosa, `grep` de string é busca por
*sinônimo conhecido*, e sinônimo desconhecido é justamente o que
escapa. A varredura de uma afirmação de comportamento tem duas
passadas de naturezas diferentes — uma mecânica pelo símbolo
(`__ne`, `None`, o nome da função) e uma semântica que lê as páginas
onde o símbolo aparece. A mecânica sozinha mede o que você já sabe
dizer.

### E a quarta estava no Recap da página já corrigida

Rodada a passada mecânica pelo símbolo, apareceu uma quarta:
`docs/recipes/database.md:1948` e `.en.md:1949` fechavam com "filtro é
um dict com convenção previsível, e `None` pula em vez de virar
`IS NULL` por acidente" — na página cujas linhas 1083, 1198 e 1210 a
v0.292.0 tinha corrigido para o oposto. A contradição interna da
v0.292.0 nunca foi resolvida; ela foi **movida** do corpo para o
resumo, oitocentas linhas abaixo, nas duas línguas.

Duas coisas que isso ensina, além da anterior:

1. **O Recap é onde a correção morre.** Ele reafirma o que a página
   acabou de ensinar, com outras palavras e sem os símbolos que o grep
   procura — e por ser resumo, é o trecho que o leitor apressado lê.
   Toda correção de comportamento numa receita deve terminar relendo o
   `## Recap` daquela página.
2. **O sinal estava no primeiro `grep` e passou batido.** A linha
   `database.en.md:1949: skips instead of turning into an accidental
   IS NULL` saiu na primeira varredura desta release, no meio de vinte
   outras linhas que estavam certas, e foi lida como mais uma
   confirmação. Grep amplo produz resultado que parece confirmação;
   ler `IS NULL` num grep de `IS NULL` não diz nada sobre a frase estar
   certa. O que decide é a leitura da frase inteira, e o custo de pular
   isso é uma release a mais.

### O corolário: nem toda assimetria é defeito

A mesma auditoria reportou um segundo "defeito": `build_filter_condition`
está no `__all__` de `expressions.py` e não é re-exportado em
`db/__init__.py` nem no topo, enquanto `Q` e `DroppedFilterWarning`, do
mesmo módulo, são. Parecia violação da regra das duas formas.

Medido antes de consertado, e a conclusão inverteu:

- **251 símbolos em 71 módulos** estão nessa mesma situação
  (`openapi/naming.py` tem 11, `queue/topology.py` tem 12). Uma
  "violação" com 251 ocorrências é uma convenção, não um defeito.
- A régua certa não é o `__all__` do submódulo, é **o import que a doc
  ensina**. Extraídos e resolvidos todos os imports de
  `tempest_fastapi_sdk` escritos em bloco de código de `README.md`,
  `CLAUDE.md` e `docs/**`: **3974 conferidos, 0 quebrados** (os 2 hits
  são `tempest_fastapi_sdk.foo.bar`, o exemplo fictício do próprio
  `CLAUDE.md`). Ninguém que segue a doc bate em `ImportError`.
- O guard que eu ia escrever **já existia**: `test_docs_examples_compile.py`
  checa "import only names the SDK actually exports". A medição deu
  zero porque a regra já estava mecanizada.

A regra das duas formas fala de `__init__.py`; `expressions.py` não é
um. Antes de propor re-export "por consistência", conte quantos
símbolos estão no mesmo padrão e pergunte que import a doc ensina — a
resposta muda de defeito para convenção.

## A doc ensinava o que o código descartava (v0.292.0)

`_apply_filters` descartava qualquer valor `None`, e a receita de banco
do próprio SDK dizia, na seção de soft delete:

> Esconda linhas soft-deleted passando `deleted_at=None`.

Isso **nunca funcionou**. Trinta linhas adiante, na mesma página, o
exemplo `list_alive` escrevia a query crua com a justificativa correta —
"`_apply_filters` pula `None`". Duas frases contraditórias na mesma
página, e a que o leitor copia é a curta.

O defeito de código foi consertado (`None` agora é `IS NULL`), mas a
lição é sobre a prosa:

1. **Contradição interna é sinal barato e ninguém procura.** As duas
   frases estavam a trinta linhas uma da outra, versionadas juntas,
   revisadas juntas. `grep` do símbolo (`deleted_at=None`) numa página
   teria achado as duas em um segundo.
2. **Uma justificativa técnica dentro de um exemplo é uma afirmação
   sobre o comportamento** — e, como toda afirmação, precisa ser medida
   ou sair. A docstring de `list_alive` estava certa sobre o código e
   errada sobre a recomendação ao lado.
3. **O modo de falha decide a urgência.** Um filtro que erra para menos
   vira tela vazia no primeiro teste manual; um que erra para mais vira
   dado a mais que parece plausível em toda tela. Ao escolher o
   comportamento de um caso ambíguo, prefira o que falha visível.

## Trocar o tipo da coluna quebrou o codegen da migration (v0.291.0)

`UtcDateTime` era um `TypeDecorator` sobre `TIMESTAMP(timezone=True)`,
com DDL **idêntico** ao que as 19 colunas do SDK já emitiam. Nenhuma
migration nova, nenhum diff de schema — e mesmo assim o
`tempest db squash` do consumidor passou a gerar arquivo quebrado:

```text
F821 Undefined name `tempest_fastapi_sdk`
  --> alembic/versions/2026_09_11_1819-ff7333e931d1_init.py:37:13
   |
37 |             tempest_fastapi_sdk.db.datetime_type.UtcDateTime(timezone=True),
```

O Alembic renderiza **todo tipo que não conhece** como caminho pontilhado
para o pacote que o define, e o arquivo gerado nunca importa esse pacote.
O `TempestEnum` já tinha exatamente essa cicatriz, e o hook que a curou
(`render_item=render_enum_types`) estava a uma linha de cobrir a segunda:
renderizar `sa.TIMESTAMP(timezone=True)`, que é o DDL real. A
normalização em Python é comportamento do model, não do schema — uma
migration não tem por que carregá-la.

Três coisas para levar:

1. **DDL idêntico não significa codegen idêntico.** A pergunta "isso
   exige migration?" foi respondida certo (não exige) e mesmo assim o
   consumidor quebrou, porque o autogenerate lê o *objeto Python*, não o
   DDL.
2. **Quem achou foi um teste de outra área.** A classe `TestDbSquash`, em
   `tests/cli/test_db.py`, roda o squash de verdade e passa o ruff no
   arquivo gerado — não havia
   nada sobre datetime nele. Teste que exercita o caminho completo pega o
   que o teste da unidade não tem como ver.
3. **A cicatriz antiga já nomeava a classe do defeito.** A docstring de
   `render_enum_types` descrevia o problema em geral ("caminho pontilhado
   que a migration nunca importa") e ainda assim o tipo novo nasceu sem
   passar por ela. Ao adicionar um tipo de coluna próprio, procure o hook
   antes de procurar o sintoma.

## O teste fixou o byte errado com a justificativa deduzida do spec (v0.288.0)

`ServerSentEvent.encode` escrevia uma linha `data:` em **todo** frame,
inclusive no que só carrega `comment`. O batimento ocioso do `EventStream`
saía assim:

```
: keepalive
data:

```

E chegava ao browser como um evento real no nome default `message`, a cada
15 s (`gaps: [15, 18, 15]` segundos, medido com timestamp no cliente do
`alofans-api`, SDK 0.284.0).

Três coisas apontavam para a correção e nenhuma pegou o defeito:

- a docstring do `EventStream` afirmava, em dois lugares, "which the browser
  never surfaces to JavaScript";
- a receita `docs/recipes/sse.md` afirmava "**invisível** ao `EventSource`:
  não dispara listener nenhum";
- e um teste **fixava o byte errado** — `assert frame == b": keepalive\ndata:
  \n\n"` — com a justificativa escrita na docstring dele: *"a `data:` final
  é vazia, e o spec SSE não despacha nada quando o buffer de dados está
  vazio"*.

A frase do spec existe, e é essa mesma:

> If the data buffer is an empty string, set the data buffer and the event
> type buffer to the empty string and return.

O erro está um passo antes, na regra de campo:

> If the field name is "data": Append the field value to the data buffer, then
> append a single U+000A LINE FEED (LF) character to the data buffer.

Ou seja: `data: ` deixa o buffer valendo `"\n"`, **não** `""`. O passo de
despacho não retorna cedo; ele tira o line feed final e entrega `""` como um
evento `message`. A dedução casou a conclusão com a frase certa do documento
errado.

Medido antes de escrever a correção, com dois endpoints servindo os bytes
crus e uma página que conta `onmessage` em Chromium via `EventSource`:

| Frame | `onmessage` em 3 frames |
| --- | --- |
| `: keepalive\ndata: \n\n` | **3**, com `data === ""` |
| `: keepalive\n\n` | **0** |

O que isto acrescenta às regras que já existiam:

- **Teste byte a byte não é guard se o byte veio de dedução.** Este era o
  formato mais forte disponível (igualdade exata sobre o que o browser lê) e
  ainda assim fixou o defeito, porque a expectativa nunca atravessou um
  browser. A regra "propriedade que atravessa processo é testada atravessando"
  vale para o *valor esperado* do assert, não só para o caminho de execução.
- **Docstring que descreve o comportamento de outro programa é afirmação
  medida ou não é nada.** "The browser never surfaces this" fala do Chromium,
  não do nosso código; nenhuma leitura do nosso código pode produzi-la.
- **Citação de spec precisa do passo anterior.** Recortar a cláusula que
  confirma a conclusão e não checar o que alimenta a variável dela é a forma
  que sobrevive à revisão — a citação está correta, o encadeamento não.

Guard: `TestControlFrames` em `tests/sse/test_event_stream.py`, byte a byte
nos três frames de controle (`comment`, `id`, `retry`), com o par do evento
nomeado com corpo vazio (`event: NOTIFY\ndata: \n\n`) e o
`ServerSentEvent()` cru para a correção não virar regressão no que já
despachava.

## O guard verde que não checava nada, e o teste que o pegou (v0.285.0)

`tests/test_docs_type_guard.py` roda o mypy sobre todo bloco de código da
doc e parseia a saída com

```python
ERROR_RE = re.compile(r"^(?P<file>.+?):(?P<line>\d+): error: ...")
```

O mypy honra `FORCE_COLOR`, que está setado em muitos terminais e imagens
de CI. Com cor, a linha vira `": \x1b[1m\x1b[31merror:\x1b[m "`, o regex
não casa, e o guard reporta **zero achados**.

A direção da vacuidade é o que importa: **230 dos 233 casos do arquivo
afirmam a ausência de achado** — `assert not problems` —, e ausência é
exatamente o que uma saída não-parseável produz. Medido com
`FORCE_COLOR=3`:

```text
3 failed, 230 passed
```

Os três que falharam são os `test_guard_fires_*`: o controle negativo,
que alimenta o guard com um defeito histórico e exige que ele apareça.
**Eles são a única razão pela qual isso foi percebido.** Sem eles, um
contribuidor com cor forçada teria gate de tipo verde checando nada, e o
sintoma seria indistinguível de "a doc está limpa".

Duas regras que saem daqui:

- **Guard que afirma ausência precisa de um caso que afirme presença.** A
  regra do repo ("ele precisa provar que dispara") já pedia isso, e é
  literalmente o que salvou. O valor do controle negativo não é achar o
  defeito histórico de novo — é detectar que o mecanismo parou de
  funcionar.
- **Ferramenta invocada por API ainda lê o ambiente.** `mypy_api.run()`
  parece hermético e não é: `FORCE_COLOR` atravessa. Toda invocação de
  ferramenta cuja **saída** é parseada passa o flag que desliga
  formatação. Já tínhamos a cicatriz do Rich pintando `--opt` sob
  `GITHUB_ACTIONS`; é a mesma família, e o primeiro conserto não
  generalizou.

## Medir no lock não é medir no piso, de novo (v0.286.0)

A regra já estava no `CLAUDE.md` desde a v0.243.0/v0.244.0, e mordeu
mesmo assim — porque desta vez o número parecia trivial demais para
merecer uma segunda medição.

Ao justificar por que `fuse_detect_classify` é re-export e não wrapper,
escrevi que a função tem **18 argumentos nomeados**. Medido no `.venv` do
worktree, verdade. Medido numa venv limpa instalando a wheel construída:

```console
$ ./ort080/bin/python -c "...len(signature(f).parameters)"
ort-vision-sdk 0.8.0 -> 18 parametros
$ ./composecheck/bin/python -c "...len(signature(f).parameters)"
ort-vision-sdk 0.9.0 -> 19 parametros
```

`normalization` entrou entre as duas. O lock do worktree resolvia 0.8.0;
o consumidor que instala hoje pega 0.9.0.

**A ironia é o conteúdo da lição.** A frase errada era a justificativa
para não escrever wrapper — e o argumento estava certo *por um motivo
mais forte do que eu tinha escrito*. Um wrapper contra 0.8.0 teria
engolido `normalization` em silêncio para todo mundo na 0.9.0. Eu tratei
a contagem como propriedade estável da função, que é exatamente a
suposição que o desenho recusa.

Duas consequências práticas:

- **Contagem de superfície de terceiro é taxa, não propriedade.** Vai com
  a versão junto, ou não vai. `18` sozinho é uma afirmação sem escopo;
  `18 na 0.8.0, 19 na 0.9.0` é a informação de verdade, e explica melhor
  o desenho.
- **Teste não deve fixar a contagem.** `test_signature_is_upstreams_own`
  compara `inspect.signature(nosso) == inspect.signature(upstream)`, que
  passa nas duas versões e falharia num wrapper. Um `assert len(...) ==
  18` teria codificado o drift em vez de pegá-lo.

E o método que achou: **`make check` não acha isto**, porque roda no
`.venv` do worktree. Quem achou foi instalar a wheel construída numa venv
vazia, que é o passo que a regra de release já manda fazer *depois* do
push. Fazê-lo antes custa um minuto e pega a classe inteira — foi o mesmo
passo que o gate de release já manda fazer para empacotamento.

## O mesmo nome de argumento, dois comportamentos (v0.286.0)

`exempt_paths` existia em cinco middlewares. Era **igualdade** em três
(`ResponseCacheMiddleware`, `RateLimitMiddleware`,
`GracefulShutdownMiddleware`) e **prefixo** em dois (`AccessLogMiddleware`,
`HoneypotBanMiddleware`).

A divergência era **deliberada e documentada** — no docstring do
`AccessLogMiddleware`:

> ``which is why this matches by prefix where
> :class:`RateLimitMiddleware` matches exactly.``

Uma frase, num arquivo, explicando uma decisão que os outros quatro
arquivos não mencionam. Quem lia o `response_cache.py` não tinha como
saber que existia. A issue que chegou do consumidor viu **dois** dos
cinco.

O custo real: a `alofans-api` passou a mesma tupla `("/api/sse",)` para os
dois middlewares, isentando a rota de log e **não** de cache. O path real
era `/api/sse/stream`. E como a falha do cache era *drenar um stream que
não acaba*, o preço não foi um cache ruim — foi `504` no produto inteiro.

**A lição não é "escolha um".** É que documentar uma inconsistência no
lugar onde ela é a exceção não informa ninguém: o leitor está no outro
arquivo. Ou o comportamento converge, ou os nomes divergem.

**E a direção da convergência não é simétrica.** Alargar tudo para prefixo
era a proposta da issue, e teria feito `exempt_paths=("/health",)` no
`RateLimitMiddleware` isentar `/health-admin` — um buraco no rate limit que
ninguém pediu. Isenção é uma exceção de segurança: estreitar falha para o
lado seguro (mais log, mais checagem), alargar não. Por isso
`exempt_paths` virou igualdade nos cinco e prefixo ganhou nome próprio.

Guard: `tests/api/test_middleware_exempt_semantics.py`, incluindo o
estrutural — todo middleware que aceita isenção tem de rotear por
`PathExemption`, então um sexto não consegue reintroduzir um significado
privado.

### O corolário: a correção óbvia não rodava

O caminho de conserto que a issue propunha para o dreno era
`response.media_type == "text/event-stream"`. Medido no caminho ASGI real,
starlette 1.6.0: `BaseHTTPMiddleware` **reconstrói** a resposta a partir
das mensagens ASGI, e o `_StreamingResponse` que chega ao `dispatch` não
carrega `media_type` — é `None` para toda resposta.

```text
GET /sse   -> _StreamingResponse  media_type=None
              content-type='text/event-stream; charset=utf-8'  content-length=None
GET /json  -> _StreamingResponse  media_type=None
              content-type='application/json'                  content-length='11'
```

O que torna isso perigoso é que `sse_response(...)` inspecionado **direto**
reporta `media_type='text/event-stream'`. Um teste de unidade sobre o
objeto do handler passa; o ramo nunca roda em produção. O objeto que o
handler devolve não é o objeto que o middleware recebe — e essa distinção
não aparece em nenhum type hint.

## Nomear o diretório não é enunciar a regra (v0.285.0)

O sdist é o repositório inteiro menos um `exclude`, então tudo que uma
ferramenta deixa na raiz shippa para o PyPI. Aconteceu duas vezes:

| Artefato | Custo no tarball | Conserto |
| --- | --- | --- |
| `.claude/` | 12 938 bytes em 4 arquivos de skill, agent e settings | `exclude = [".claude"]` |
| `.playwright-mcp/` | 2 623 bytes em 14 arquivos de console log e page snapshot, de **uma** sessão | `.gitignore` + `git rm -r --cached` |

O segundo shippou em todo sdist até a 0.284.0, medido no tarball
publicado. O primeiro conserto **nomeou um diretório**; por isso não
preveniu o segundo.

`tests/test_sdist_payload.py` enuncia a regra: entrada com ponto na raiz
do sdist está numa allowlist **com o motivo pelo qual pertence a uma
distribuição de fonte**, ou o teste falha nomeando-a. Construir o artefato
e inspecioná-lo é o que o `test_wheel_payload` já fazia para o wheel — o
lado do sdist simplesmente não existia.

Detalhe medido, não deduzido: é o **`.gitignore`** que o hatchling lê para
montar o sdist. Comentando a regra e reconstruindo, os 14 arquivos voltam
ao tarball; com ela, zero. `exclude` no `pyproject.toml` é o segundo
mecanismo, não o único.

### Medir com o instrumento errado é medir errado (v0.285.0)

As duas linhas da tabela acima shipparam com o número errado — `60 kB` e
`33,7 kB` — e o defeito **não** foi deduzir em vez de medir. Foi medir com
`du -sh`, que reporta espaço **ocupado em disco**, arredondando cada
arquivo para o bloco de 4 kB do filesystem. Com 14 arquivos de poucas
centenas de bytes, isso infla o número 23x:

```console
$ du -sb .playwright-mcp   # bytes de verdade
2623    .playwright-mcp
$ du -sh .playwright-mcp   # blocos de 4 kB, 14 arquivos
60K     .playwright-mcp
```

O que interessa num tarball é o byte, não o bloco: o `.tar.gz` não leva o
padding do filesystem junto. O `60 kB` se espalhou por cinco arquivos
(`CHANGELOG.md`, `LESSONS.md`, `tests/CLAUDE.md`,
`tests/test_sdist_payload.py`, `.gitignore`) e pelo assunto do commit,
porque cada um copiou o vizinho em vez de repetir a medição.

A regra do repo — *toda afirmação sobre comportamento é medida* — passa
por cima deste caso, e é o buraco que ele expõe: **o comando rodou, a
saída foi lida, e a frase saiu errada mesmo assim.** A pergunta na revisão
de prosa não é só *qual comando produziu isso?*, é também **o comando
mede a grandeza que a frase afirma?** Tamanho em tarball é `du -sb` ou a
soma de `%s`; `du -sh` responde outra pergunta.

Corolário barato: quando um número aparece em mais de um arquivo, ele tem
**uma** origem. Ao corrigi-lo, `grep` o valor no repositório inteiro — o
`33,7 kB` do `.claude/` estava errado pelo mesmo motivo, na mesma tabela,
e ninguém tinha olhado porque a linha não era a que estava sendo editada.

## O teste fixava o rótulo e o runtime morria no primeiro tick (v0.284.0)

`CronOffset.BRASILIA` é a string `"-03:00"`. O TaskIQ lê `cron_offset`
**string** como chave IANA (`taskiq/cli/scheduler/run.py:102` →
`now.astimezone(ZoneInfo(offset))`) e **`timedelta`** como soma. Então o
valor que a receita `recipes/queue-tasks/` ensinava não era um fuso — era
uma chave que não existe:

```pycon
>>> is_cron_task_now("0 2 * * *", _utc(5), offset="-03:00")
ZoneInfoNotFoundError: 'No time zone found with key -03:00'
>>> is_cron_task_now("0 2 * * *", _utc(5), offset=timedelta(hours=-3))
True
```

O loop guarda o tick com `except CronValueError` apenas, então a exceção
escapava de `_is_schedule_ready_to_send` e encerrava o `while True`.
Medido ponta a ponta, duas tasks `* * * * *`, uma com offset e uma sem:

| | `loop_done` | `exc` | `health_check()` | `fired` |
| --- | --- | --- | --- | --- |
| 0.283.1 | `True` | `ZoneInfoNotFoundError` | `False` | `[]` |
| 0.284.0 | `False` | `None` | `True` | as duas |

`fired=[]` inclui a task **sem** offset: uma declaração como a doc ensina
silenciava o agendamento do processo inteiro, 0,363 s depois do startup.

**Por que escapou:** três testes fixavam o rótulo
(`tests/tasks/test_cron.py` chegava a assertar
`type(sched["cron_offset"]) is str`) e nenhum media o efeito. O rótulo
estava exatamente como o autor pretendia; o que ninguém rodou foi o
scheduler com aquele valor. A regra que sai daqui é estreita e barata:
**quando o SDK entrega um valor para uma biblioteca consumir, o teste
chama a função que a biblioteca chama** — aqui `is_cron_task_now`, que é
o predicado do `SchedulerLoop`. Asserção sobre o dicionário que a gente
mesmo montou mede a nossa intenção, não o comportamento dela.

Sem guard mecânico: exigiria resolver como o callee interpreta cada
valor. O que existe é um teste de sobrevivência do loop
(`tests/tasks/test_scheduler.py`), com orçamento cinco vezes o tempo
medido de morte.

## Duas chaves escolhidas a dedo falharam três vezes no mesmo arquivo (v0.284.0)

`TaskPanelService.schedule()` lia `cron` e `interval` das entradas de
schedule do registro. Terceira vez que a projeção perdeu uma declaração:

| Release | O que evaporou | Como aparecia na tela |
| --- | --- | --- |
| v0.268.0 | `interval` | `on demand` |
| v0.284.0 | `time` (disparo único) | `on demand` |
| v0.284.0 | `cron_offset` | expressão nua, três horas errada |
| v0.284.0 | segundo gatilho de uma task com dois crons | só um aparecia |

O `cron_offset` é o pior porque uma expressão cron sem fuso **parece
completa** — nada convida o leitor a conferir, ao contrário de uma coluna
vazia.

A correção que interessa não é ler a terceira chave: é parar de projetar.
`TaskTrigger` carrega a entrada como o registro a declara, com `extra`
para o que o SDK ainda não modela, e
`tests/test_schedule_projection_guard.py` deriva o conjunto autoritativo
do `ScheduledTask.model_fields` do próprio TaskIQ — chave nova upstream
falha o teste em vez de evaporar na tela. Alimentado com a projeção da
0.283.1, o guard reporta `{'cron_offset', 'time'}`.

**Corolário sobre fake:** os testes do painel usavam um `_FakeTask` cujos
dicts de schedule o próprio teste escrevia. Com isso, o painel podia ler
uma chave com nome diferente do que o decorator grava e nenhum teste
notaria. Passaram a atravessar `TaskQueue(InMemoryBroker())` + `@tq.cron`.

## A issue descreve o sintoma; a consequência precisa ser medida (v0.284.0)

Quatro issues de um consumidor, todas com bloco "Medido — 0.283.1". Duas
descreviam a consequência errada, e em ambos os casos a medição mudou o
desenho, não só a prosa:

| Issue afirmava | Medido |
| --- | --- |
| "o painel mostra o horário errado" (#264) | o painel mostrava errado **e** a task não disparava; o loop do scheduler morria |
| "o marcador não é aplicado e o `500.log` fica vazio" (#267) | o marcador **é** aplicado nos três caminhos de 5xx; com `LogUtils(scope="root")`, o default, o arquivo recebe a linha (1 e 1). O furo é de roteamento: com `scope="logger"` o registro não chega a **nenhum** arquivo (0 e 0) |
| "reaproveita o `Protocol` que o `async_retry` já usa" (#267) | `RetryLogger` tem dois membros e nenhum `extra=`/`exc_info=`; nenhum tipo único cobre `LogUtils` e `logging.Logger` para estas chamadas |

O sinal mais barato apareceu de novo: o docstring do `LogUtils.error_500`,
**no mesmo repositório**, já dizia que os handlers do SDK setam o marcador.
Como na v0.276.0, a frase certa estava a poucas linhas da que a negava —
`grep` o assunto antes de acreditar na afirmação à sua frente, mesmo
quando ela vem com um bloco "medido".

E o inverso também: duas issues **subestimavam** o problema.

- O 422 (#266) era descrito como fora do envelope. Também **devolve o
  valor submetido**: medido, uma `password` que reprova em `min_length`
  põe a senha no corpo, e `SecretStr` não protege — a validação roda
  antes de o wrapper de segredo existir.
- O result backend sem TTL (#265) era descrito como um toggle que faltava.
  Não havia caminho nenhum para result com TTL: `result_ex_time` pelo
  `**options` é **aceito na construção** (o `RedisStreamBroker` engole a
  chave nos `**connection_kwargs`) e explode depois, no `connect()`.

## Prosa deduzida shippa errada (v0.218.0)

Três afirmações escritas por leitura de código, todas falsas quando
alguém rodou:

| Escrito | Medido |
| --- | --- |
| "mesma entrada, mesmos bytes, inclusive entre processos" | 3 execuções do mesmo container → **3 hashes**; o subset de fonte grava timestamp na tabela `head` |
| "sem `fonts-dejavu-core` todo glifo vira retângulo" | o pacote chega **transitivamente** com o Pango; o texto sai legível sem pedir |
| "precisa de Pango — o erro aparece no primeiro render" | o erro aparece no primeiro render, mas nomeia **`libgobject-2.0-0`**, que é o que a pessoa vai pesquisar |

O primeiro tinha teste. O teste comparava dois renders **no mesmo
processo**, onde bater é trivial — provava uma propriedade que ninguém
precisa, com a redação de uma que ninguém tinha. Daí
`tests/test_vacuous_guard.py`: ele falha quando o nome ou a docstring de
um teste **afirma** ter cruzado processo/réplica/restart e o corpo não sai
do lugar. Ele **não** policia "determinístico" nem "idempotente" — a
primeira versão fazia isso, sinalizou 22 testes, uns 20 corretos
(idempotência é `f(f(x)) == f(x)`, propriedade do mesmo processo) e um
deles afirmava o **oposto**.

Outro caso da mesma família: errei o 500-vs-422 do router de PDF porque
deduzi que o FastAPI converteria um `ValidationError` levantado dentro do
corpo da rota. Ele não converte.

## A anotação que a própria receita contradiz (v0.257.0)

O guard novo (`tests/test_docs_type_guard.py`) roda mypy sobre os exemplos.
Achou 162 defeitos; quatro deles não eram da doc, eram do SDK — a anotação
recusava o argumento que a receita mandava passar:

| Escrito na receita | O que a anotação pedia |
| --- | --- |
| `stream.response(on_disconnect=task.cancel)` | `Callable[[], Awaitable[None] \| None]` — `Task.cancel` devolve `bool` |
| `RedisIdempotencyStore(Redis.from_url(...))` | membro `async def get(self, key: str)` — o redis-py chama de `name` e devolve `Awaitable`, não `Coroutine` |
| `require_authenticated(firebase_identity)` | `TypeVar` preso a `BaseUserModel` |

Nos três, o **código** aceitava: `on_disconnect` só aguarda se o retorno for
awaitable e descarta o resto; o store só chama `get`/`set`; o guard só rejeita
`None`. A anotação era mais estreita que o contrato, e o único lugar onde isso
aparecia era a máquina de quem copiava a receita para um serviço com mypy
ligado — nunca aqui, porque `make type` roda sobre o pacote, e o pacote não
chama a si mesmo desse jeito.

Duas consequências práticas:

- **Protocolo que promete aceitar um cliente de terceiro é medido contra ele.**
  Escrever `async def get(self, key: str)` num `Protocol` exige do
  implementador o nome do parâmetro **e** retorno `Coroutine`. A forma que
  funciona é `def get(self, key: str, /) -> Awaitable[str | bytes | None]`:
  posicional resolve o nome, e `Awaitable` no lugar de `async def` resolve o
  `Coroutine`. Devolver `Awaitable[Any]` também aceita o cliente — e joga fora
  o tipo do valor lido em todo call site do SDK, o que é trocar um defeito de
  tipagem por outro. Dos seis stores de
  Redis exportados, três recusavam o `redis.asyncio.Redis` que a doc manda
  passar — e o `RedisLike` do rate limiter, que já usava a forma certa,
  aceitava. A diferença estava no repo desde sempre; ninguém tinha comparado.
- **Fake que finge um protocolo é checado contra o protocolo.**
  `ScriptedBackend` chamava o parâmetro de `specs`, o protocolo de `tools`:
  `Agent(ScriptedBackend([...]))` — a primeira linha da receita de teste — era
  `arg-type`.

E o achado que nenhum type-checker teria pego sozinho, mas que a leitura
disparada por ele pegou: a paginação por cursor do `README.md` comparava
`(created_at, id) > (valor, id)` como tupla do **Python**. Isso compara o
primeiro elemento e devolve a expressão dele — SQL válido, desempate perdido em
silêncio, linha repetida ou pulada na virada de página. `tuple_()` é o que
emite row-value comparison. O `~cmp` da página descendente tinha o mesmo tipo
de erro: `NOT (a > b)` é `<=`, então a página seguinte repetia a linha do
cursor.

## O teste que olha só para a resposta não vê o corpo (v0.265.0)

`create_pix_charge` shippou quebrado: **400 em toda chamada**, contra a
sandbox da Woovi. A suíte tinha teste de `create_charge` no cliente gerado e
no adapter, e os dois passavam — porque os dois afirmam sobre a **resposta**.
O defeito estava no corpo enviado, e nenhum teste o lia.

O corpo, capturado depois num `httpx.MockTransport`:

```text
{"correlationID": "probe-0001", "value": 1190, "additionalInfo": [], "splits": []}
→ 400 {"error": "O array de split precisa ter ao menos um item"}
```

Duas decisões certas isoladamente produziram a errada: o codegen materializa
array opcional como `default_factory=list` (correto para resposta — "nada
casou" é `[]`), e o `_dump` gerado descarta `None` (correto, e inútil aqui:
`[]` não é `None`). O resultado é um cliente que **afirma** o que o chamador
não afirmou, num campo em que afirmar vazio é erro de configuração.

O que levar:

- **Cliente de terceiro precisa de teste que leia o request, não só a
  resposta.** Stub de cliente e asserção sobre o retorno não alcançam o
  ponto em que a integração de fato falha. `httpx.MockTransport` custa dez
  linhas.
- **Default que "não faz mal" faz, quando atravessa a fronteira.** Dentro do
  processo, `[]` e ausente são quase a mesma coisa; no fio, são duas
  mensagens diferentes, e quem julga é o outro lado.
- **A direção do dado muda a regra.** A convenção "coleção vazia é sucesso"
  é de leitura. Na escrita, a pergunta é outra: o chamador disse isso? O
  gerador já tinha o fechamento request-vs-response (usado desde a v0.260.0
  para `extra="allow"`); a regra nova reusa ele em vez de inventar outro.

## Corrigir onde doeu não é corrigir a regra (v0.263.0)

A v0.257.0 achou que `Awaitable[Any]` e nome de parâmetro imposto recusavam
o `redis.asyncio.Redis` que a doc manda passar, e consertou **o protocolo em
que doeu**. Seis releases depois, uma vistoria de `Any` achou a mesma forma
intocada em outros três: `ThrottleBackend`, `_RedisHashClient` e o `RedisLike`
dos dois middlewares — oito membros `Awaitable[Any]` e dezesseis parâmetros
obrigatórios nomeados.

Medido com basedpyright contra redis-py 8.1.0, antes da correção:

```text
error: Type "Redis" is not assignable to declared type "ThrottleBackend"
error: Type "FakeRedis" is not assignable to declared type "ThrottleBackend"
```

O basedpyright trunca a explicação antes da causa; ela aparece isolando o
membro culpado num protocolo de um membro só:

```text
"expire" is an incompatible type
  Type "(name: KeyT, time: ExpiryT, nx: bool = False, xx: bool = False, gt: bool = False, lt: bool = False) -> Awaitable[bool]" is not assignable to type "(name: str, seconds: int) -> Awaitable[Any]"
"delete" is an incompatible type
  Type "(*names: KeyT) -> Awaitable[int]" is not assignable to type "(name: str) -> Awaitable[Any]"
```

(dois diagnósticos separados, um por protocolo isolado.)

Os **dois** clientes que a receita de segurança nomeia — o real e o
`fakeredis` que ela manda usar em teste — eram recusados, enquanto a frase
"funciona out-of-the-box" seguia publicada.

Três coisas para levar:

- **`make check` não podia ver.** O gate roda mypy, e mypy aceita nome de
  parâmetro divergente em compatibilidade de `Protocol` — medido com um par
  mínimo `expire(name, seconds)` / `expire(name, time)`: mypy `Success`,
  basedpyright `Parameter name mismatch`. Regra que só um checker fora do
  gate enxerga é regra que shippa violada até alguém olhar de novo.
- **A lição vira guard ou vira recorrência.** A v0.257.0 escreveu a forma
  certa na prosa do `CLAUDE.md` e não escreveu o teste. O guard que faltava
  (`tests/test_protocol_shape_guard.py`) leva menos de uma tarde e acusa os
  vinte e quatro achados quando alimentado com o código que shippou.
- **Vistoria de `Any` acha o que a dor não achou.** Nenhum usuário reportou:
  o runtime sempre funcionou, e quem roda só mypy nunca viu erro. O defeito
  vivia inteiro dentro do type-checker do consumidor — o lugar que a nossa
  CI, por construção, não é.

## Taxa medida por amostragem precisa do N (v0.273.0)

Escrevi numa issue que `secrets.token_urlsafe(32)` era reprovado pela política
de senha em **25,57%** das vezes — "5113/20000". Número exato, contagem exata,
comando que de fato rodou. Ao implementar, rodei de novo e deu **26,75%**
(5350/20000). Nem um dos dois é falso, e nenhum dos dois é reproduzível: são
duas amostras da mesma distribuição, e a contagem exata que eu tinha citado
sugeria uma precisão que a medição não tinha.

A 200 000 amostras a taxa para de andar:

```text
token_urlsafe(16)    106012/200000 rejeitados (53.01%)
token_urlsafe(32)     53076/200000 rejeitados (26.54%)
token_hex(32)        200000/200000 rejeitados (100.00%)
```

O terceiro é o único que podia ser citado como contagem: `token_hex` não tem
maiúscula nem caractere especial, então reprova **sempre** — não é uma taxa, é
uma propriedade.

E o modelo analítico errou. Inclusão-exclusão sobre "esta classe está ausente",
alfabeto base64url de 64 símbolos, dá 51,08% e 25,59% — 2 pontos abaixo do
medido nos dois casos, muito além do erro amostral (σ ≈ 0,11pp em N=200000). A
causa é real: `token_urlsafe(16)` produz 22 caracteres para 128 bits, e 22×6 =
132, então **o último caractere não é uniforme** — ele carrega 2 bits reais e
sai de um subconjunto de 4 símbolos, todos alfanuméricos. O modelo assumia
uniformidade que o base64 não tem.

Na prática:

- **Taxa medida por amostragem vai com o N declarado, e num N onde ela é
  estável.** "26,54% em 200 000 amostras" é reproduzível dentro de um décimo;
  "5113/20000" não é reproduzível de jeito nenhum.
- **Contagem exata só para o que é determinístico.** 20000/20000 é uma
  propriedade; 5113/20000 é ruído com aparência de dado.
- **Modelo que discorda da medição perde, e a divergência é uma pergunta.**
  Os 2 pontos não eram erro de medição — eram o padding do base64, que é a
  coisa que eu não sabia sobre a função que estava medindo.

Sem guard: nenhum teste lê prosa, e ninguém sabe olhando um número se ele veio
de N=20000 ou de N=200000. É revisão de diff — para cada taxa, *qual N, e ela
é estável ali?*

## Medir no lock não é medir no piso (v0.243.0 → v0.244.0)

A mesma afirmação saiu errada **duas vezes seguidas**, e a segunda foi medida.

A v0.243.0 shippou `build_web_app(..., theme=...)` dizendo que a paleta passava
a valer para os componentes. A frase veio quase literal da docstring do
`create_app` do tempestweb — prosa de upstream lê como autoridade, não como
suposição. Rodei e ela era falsa: `filled_button` numa sessão com tema vermelho
resolvia `rgb(88,71,133)`, o roxo baseline.

Então "corrigi": documentei que a `view` precisava repassar (`Button(...,
theme=app.theme)`) e que os helpers de `tempestweb.components` não repassavam.
Medido, escrito nas quatro receitas, no CHANGELOG, na docstring, numa lição
aqui, e numa issue aberta no repo do tempestweb. **Também errado.**

O `tempest-core` 0.12.0 já tinha resolvido na raiz, no dia anterior:
`current_theme()` / `use_theme()` num `ContextVar`, com `App._build` instalando
o tema em volta da chamada da view e os 46 campos de componente passando a ter
default `current_theme`. Sem mudança de call site, sem mudança de assinatura. E
a `tempestweb` 0.67.0 já pinava esse piso.

O que eu media era o meu `.venv`, resolvido por um lock que trazia
`tempest-core 0.11.0` — porque o piso que a própria release declarava era
`tempestweb>=0.66.0`, e a 0.66.0 pina `tempest-core>=0.11.0`:

| ambiente | `filled_button` numa sessão com tema | |
| --- | --- | --- |
| lock local (core 0.11.0) | `rgb(88,71,133)` | o que eu medi |
| piso real do ecossistema (core 0.12.0) | `rgb(191,13,13)` | o que o usuário vê |

Então a medição estava certa sobre um ambiente que ninguém deveria ter, e o
piso errado era o defeito de verdade — corrigido na 0.244.0 para
`tempestweb>=0.67.0`.

**A regra:** medição é tão boa quanto o ambiente onde rodou, e o ambiente que
importa é o que as **nossas próprias constraints** produzem, não o `.venv` que
está na mesa. Ao afirmar algo sobre comportamento de dependência: resolva o
piso que a gente declara, meça lá, e meça na versão atual. Se as duas
divergem, ou o piso está errado ou a frase precisa dizer de qual versão fala.

Corolário que já vale duas vezes aqui: **issue aberta não é trabalho
pendente**, e agora também **issue que eu abro não é defeito confirmado**.
Antes de relatar upstream, conferir o CHANGELOG da dependência na versão que o
nosso piso alcança — o `tempest-core` 0.12.0 tinha a correção documentada em
prosa clara, publicada antes de eu abrir a issue. Fechada como inválida em
tempestweb#80.

Sem guard: nenhum teste lê prosa, e nenhum resolve "esta frase vale no piso?".
O que dá para automatizar é o piso em si — um teste que instale o piso
declarado e exercite o caminho seria o guard real, e não existe.

## `404` em nome adivinhado não é evidência de ausência (v0.276.0)

A issue #228 pedia para **achar** a origem de `vendor/mercadopago-openapi.yaml`,
sob a premissa de que ninguém sabia como o arquivo tinha sido montado. A
premissa vinha de uma tabela de sondas:

| Tentativa | Resultado |
| --- | --- |
| `api.mercadopago.com/openapi.json` | `404` |
| `api.mercadopago.com/openapi` | `404` |
| `raw.githubusercontent.com/mercadopago/openapi/main/openapi.yaml` | `404` |
| Repositórios da org `mercadopago` no GitHub | *"nenhum de especificação"* |

As três primeiras linhas são medições. A quarta **não é** — é uma conclusão
escrita no formato de uma medição, e a conclusão está errada:

```text
200  raw.githubusercontent.com/mercadopago/openapi/main/spec3.yaml
```

O repositório existe. É público, Apache-2.0, criado em 2026-05-20, e se
descreve como *"MercadoPago's OpenAPI Specification"*. O `404` da terceira
linha era do **nome do arquivo**, não do repositório — e virou, sem transição
registrada, uma afirmação sobre a org inteira.

### O repositório já sabia

Pior que a sonda: a resposta certa estava escrita no próprio arquivo que
carregava a frase errada. `tempest-integrations/scripts/regen_mercado_pago.py`, docstring do
módulo:

> The specification comes from Mercado Pago's own repository,
> `github.com/mercadopago/openapi` (Apache-2.0), pinned at commit `73bc0e49`
> of 2026-08-04.

Trinta linhas abaixo, `SPEC_PATH`:

> Unlike the OpenPix document, this one has **no upstream to diff against**

As duas conviveram por três releases. Nenhum guard lê prosa, então nada
comparou uma com a outra — e a segunda se propagou para `vendor/PROVENANCE.md`,
`vendor/mercadopago-evidence.md`, `tempest-integrations/scripts/mercadopago_diff.py`, as duas
línguas da receita, o `SHIPPED.md` e o docstring do guard de digest.

O custo composto: o `SPEC_SHA256` do Mercado Pago foi deliberadamente
documentado como uma garantia **mais fraca** que a da OpenPix — *"this digest
is a claim about us"* —, e essa fraqueza inteira era ficção. Os bytes são os
do provedor. A garantia sempre foi a mesma.

### O que ficou

- **Sondar um nome e concluir sobre o namespace é o erro.** `404` responde
  *"este caminho não serve isto"*. Para responder *"isto não existe"* é preciso
  enumerar — listar os arquivos do repositório, pesquisar a org — e a diferença
  entre as duas perguntas tem que aparecer na tabela de evidência, não sumir
  nela.
- **Ao escrever que algo não existe, registre o que foi enumerado**, não só o
  que respondeu `404`. Linha de evidência sem método é conclusão disfarçada de
  medição.
- **Contradição dentro do mesmo arquivo é o sinal mais barato que existe** — e
  passou. Ao corrigir prosa, `grep` pelo assunto no repositório inteiro antes
  de acreditar na frase que está na sua frente.
- Guard: `tempest-integrations/tests/integrations/payment/mercado_pago/test_provenance.py`, que
  afirma o fato positivo (URL registrada, digest batendo, alvo de refresh
  existindo, receita nomeando o upstream) em vez de proibir a redação antiga —
  as notas de correção precisam poder citá-la.

## O aviso de depreciação já era um 500 (v0.275.0)

A issue [#251](https://github.com/mauriciobenjamin700/tempest-fastapi-sdk/issues/251)
pedia uma coisa cosmética: todo serviço do `tempest new` nascia imprimindo
`StarletteDeprecationWarning` no primeiro `pytest`. A correção era uma linha —
pinar `httpx2` no grupo `dev`. O guard que veio junto é que pagou:

```toml
[tool.pytest.ini_options]
filterwarnings = ["error::starlette.exceptions.StarletteDeprecationWarning"]
```

Duas execuções depois, dois testes do `modelops` falharam. Não pelo
`testclient` — por uma linha do próprio SDK:

```text
tempest_fastapi_sdk/modelops/router.py:260: status.HTTP_422_UNPROCESSABLE_ENTITY
starlette.exceptions.StarletteDeprecationWarning:
  'HTTP_422_UNPROCESSABLE_ENTITY' is deprecated.
  Use 'HTTP_422_UNPROCESSABLE_CONTENT' instead.
```

O que faz disso um defeito e não ruído é a árvore da classe:

```pycon
>>> from starlette.exceptions import StarletteDeprecationWarning as W
>>> [c.__name__ for c in W.__mro__]
['StarletteDeprecationWarning', 'UserWarning', 'Warning', 'Exception',
 'BaseException', 'object']
```

`UserWarning`, não `DeprecationWarning`. Num consumidor que roda
`filterwarnings = ["error"]` — configuração comum, e recomendada — **ler a
constante levanta**, no meio da construção da resposta. O 422 que a rota
promete vira 500, e o consumidor vê isso como bug do SDK sem ter como
adivinhar de onde vem. Ninguém tinha relatado; o aviso estava lá havia
releases.

### E o nome novo não servia

O reflexo é trocar pelo nome que a mensagem sugere. Medido antes, e ainda bem:

| starlette | `HTTP_422_UNPROCESSABLE_ENTITY` | `HTTP_422_UNPROCESSABLE_CONTENT` |
| --- | --- | --- |
| 1.5.1 (o que o lock resolve) | 422, com aviso | 422 |
| 0.46.0 (o piso que `fastapi>=0.141.1` aceita) | 422, sem aviso | **ausente** |

Nenhuma das duas constantes cobre a faixa suportada: a antiga avisa no topo, a
nova não existe no piso. A rota passou a escrever `422`, com o motivo numa
constante nomeada e docstring — que é o formato desta casa para valor cuja
origem precisa sobreviver ao próximo leitor.

É a mesma lição de **Medir no lock não é medir no piso** (acima), com o
final invertido: lá o piso estava atrás do que a doc afirmava; aqui o piso
é que recusa a correção óbvia.

### O que ficou

- Aviso de depreciação de dependência **não é ruído de log**: quando a classe
  herda de `UserWarning`, ele é um modo de falha do consumidor. O gate deste
  repo o trata como erro, para o defeito aparecer aqui e não lá.
- Guard barato achou defeito que revisão manual não achou, em código que
  ninguém tinha tocado. O custo foi uma linha de `pyproject.toml`.

## O formatter desfaz quebra de docstring (v0.249.0)

O emissor de schemas quebrava resumo longo para caber em 88 colunas e o
arquivo gerado saía com 91. Medido em vez de deduzido:

```text
$ cat probe.py
class OrderTransactionPaymentPaymentMethodTransactionSecurity2:
    """Allowed values for OrderTransactionPaymentPaymentMethodTransactionSecurityStatus.
    """

$ ruff format --line-length 88 probe.py
1 file reformatted

$ awk '{print length}' probe.py | sort -rn | head -1
91
```

O `ruff format` puxa o `"""` de fecho para cima quando o conteúdo da docstring
é **uma** linha, e faz isso sem reconferir o orçamento de coluna. Quebrar para
uma linha de exatamente 88 é, portanto, o mesmo que não quebrar.

O caso apareceu no Mercado Pago porque os nomes de schema chegam a 61
caracteres — `Allowed values for <61 chars>.` fecha em 88 com a indentação e o
`"""` de abertura, e nada mais cabia. Sob nomes de 40 caracteres, como no
OpenPix, o defeito não existe: a mesma travessia só falha na spec que
estressa o nome.

A regra que sai daqui é mais forte que "quebre string longa": **o alvo do
emissor não é a régua, é a régua menos o que o formatter vai grudar depois**.
Aqui, `MAX_LINE - 3`, ou forçar a segunda linha de conteúdo.

Guard: a classe `TestSchemaDocstring` em
`tests/openapi/test_hostile_spec.py` — três
casos, um deles rodando o `ruff format` de verdade sobre o que o emissor
produziu, porque a aritmética do emissor é exatamente a parte que estava
errada. Provado que dispara: com o `budget=` revertido, os dois casos
relevantes falham.

## O double não pode falhar do jeito que a produção falha (v0.270.0)

`OpenPixPixProvider` tinha 12 testes verdes e **nunca tinha visto um byte de
JSON**. O `StubOpenPixClient` devolve `CreateChargeResponse(...)` construído
em Python, então o `_validate(GetChargeResponse, response.json())` do
cliente real nunca rodava: alias, enum, tipo declarado de cada campo — a
camada JSON→modelo inteira ficava de fora. Foi por isso que a #238 (`Charge`
inteiro recusado por `expiresIn`) passou pelos 12.

O tamanho do ponto cego só ficou visível ao cruzar a fronteira uma vez.
Uma suíte sobre `httpx.MockTransport` com corpos capturados do sandbox
achou **cinco defeitos distintos**, cada um com correção própria, todos
vivos há releases:

| Issue | O que o stub não podia ver |
| --- | --- |
| #239 | `value` de webhook como `"1990"` virando `amount_cents=0` |
| #240 | bloco `customer` que nenhuma variante do `oneOf` aceita |
| #241 | status fora do enum: 500 na API, `PENDING` no webhook |
| #242 | `order#42` no path endereçando `/charge/order` num `DELETE` |
| #243 | `raw` em `snake_case` na API e `camelCase` no webhook |

(A sexta da mesma release, a #244, veio por outro caminho — o guard de
conflitos de tipo do documento já a listava como conhecida-não-corrigida.
Guard que registra o que ainda dói é a outra metade disto.)

O padrão: **um double construído com os mesmos tipos que o código produz
concorda com o código por construção.** Ele testa o mapeamento e nada mais.
Nenhum dos cinco é sutil — cada um é óbvio no instante em que um byte real
atravessa —, e nenhum era alcançável de dentro.

Não é "fake é ruim": a suíte com stub continua, é rápida e cobre mapeamento.
É que **toda superfície que fala com o mundo externo precisa de pelo menos
um teste que atravesse a serialização de verdade**, e o repo já tinha o
padrão do lado certo (o teste de Pix do Mercado Pago, que saiu com a API de
Payments; hoje o papel é de
`tests/integrations/payment/adapters/test_mercado_pago_adapter.py`, sobre
respostas reais do sandbox) sem tê-lo do lado da OpenPix.

Sem guard: exigiria decidir o que conta como "fronteira" para uma classe
arbitrária. O que existe é a suíte —
`tests/integrations/payment/adapters/test_openpix_adapter_wire.py` — e esta
entrada.

## Guard que varre um diretório varre o que aparecer nele (v0.270.0)

`tests/test_agent_docs_guard.py` e `tests/test_docs_api_guard.py` liam
`.claude/` com `rglob("*.md")` para alcançar as definições de skill e de
agente. No dia em que três `git worktree` foram criados em
`.claude/worktrees/`, os dois passaram a checar **um checkout inteiro do
repositório cada**, virtualenv incluído: o `CHANGELOG.md` daquela cópia, o
`README.md`, o `docs/` — e, no segundo, o
`.venv/.../typeshed/.../README.md` de terceiro. Medido: **238 falhas**,
nenhuma delas sobre o código sob teste.

O modo de falha é o que engana: as falhas são *plausíveis*. Cada uma nomeia
um caminho que de fato não existe — relativo a esta raiz —, então parecem
regressão de conteúdo e não erro de coleta. Custou uma investigação inteira
antes de alguém olhar o prefixo do caminho.

A regra: **guard que coleta por `rglob` declara o que exclui**, e a
exclusão é escrita quando o guard nasce, não quando alguém põe um
diretório no caminho. Aqui é `worktrees/`; a pergunta que vale para o
próximo é "o que mais pode aparecer sob este prefixo?" — `.venv`, `node_modules`,
build, cache, checkout aninhado.

## Regra sem guard sobrevive violada

- **`**kwargs`**: o defeito shippou **cinco vezes** em `MessageBroker` e
  sobreviveu a uma auditoria manual desse exato arquivo antes de virar
  `tests/test_kwargs_guard.py` (v0.208.0). O guard não vê a forma mais
  sutil — splat de `**options` num callable cujos parâmetros nomeados
  absorvem chaves, que foi como `publisher_for` fez —, porque isso exige a
  assinatura do callee resolvida.
- **Re-export com `as`**: a regra ficou escrita meses no `CLAUDE.md` e
  estava violada **769 vezes em 18 arquivos** no dia em que alguém contou.
  Agora é `tests/test_reexport_guard.py`.

Por isso todo guard novo precisa provar que **dispara** na forma que de
fato shippou. Guard que não pode falhar é guard em que ninguém deveria
confiar.

## `Field(alias=...)` quebra o consumidor, não o runtime (v0.234.0)

Runtime não distingue `alias` de `validation_alias`+`serialization_alias`
com `populate_by_name=True`. O **type-checker distingue**: `alias` renomeia
o parâmetro do `__init__` sintetizado, e o pyright passa a rejeitar
`ChargePayload(correlation_id=...)` exigindo `correlationID`. Medido com
basedpyright contra a wheel 0.233.0 publicada — e de novo com
`validate_by_name`, que também não resolve. **mypy aceita as duas
grafias**, e é por isso que shippou. Guard: `tests/test_alias_guard.py`.

## Wildcard não é re-export (v0.232.0)

O pacote OpenPix resolve seus 373 nomes gerados de forma lazy e os torna
visíveis ao type-checker com `from ...schemas import *` sob
`TYPE_CHECKING`. Medido com basedpyright contra a wheel instalada: o
`from ...openpix import ChargePayload` de um consumidor recebeu
*"ChargePayload" is not exported from module*, com conselho de importar do
submódulo privado. mypy aceitou — daí ter shippado. A correção é `__all__`,
gerado por `tempest-integrations/scripts/regen_openpix.py` e pinado por
`tempest-integrations/tests/integrations/payment/openpix/test_generated_drift.py`.

## O rollback expira a sessão inteira, não a linha que falhou (v0.240.0)

Todo POST de escrita do admin cujo save falhava respondia **500**, não o
form com o erro. O que quebrou não foi a linha rejeitada: foi o
`principal`, carregado no começo do request e não tocado pela escrita. O
`rollback` que o repositório faz depois do `IntegrityError` expira **todos**
os estados do identity map, e o `getattr(principal, "email", None)` que o
header renderiza virou IO síncrono dentro de contexto async —
`MissingGreenlet`.

O primeiro palpite (`expire_on_commit=False`) não fecha nada, e vale
registrar por quê: em `sqlalchemy/orm/session.py` (2.0.51) o teste de
`expire_on_commit` está em `_remove_snapshot` (linha 1138), o caminho de
**commit**; o rollback passa por `_restore_snapshot`, que expira tudo sem
condição (linha 1126).

**E o caminho de commit tem o mesmo defeito, quando o consumidor não
desliga o `expire_on_commit` (v0.266.0).** As cinco páginas HTML do fluxo de
auth renderizam depois do commit que consome o token, e o
`async_sessionmaker` **default** é `expire_on_commit=True` — então a página
lia coluna expirada e respondia 500 num fluxo que já tinha dado certo. Nada
acusou porque toda fixture da suíte, e o próprio `AsyncDatabaseManager`
(`db/connection.py:326`), constroem com `expire_on_commit=False`: a
configuração quebrada era justamente a que ninguém testava, e é o default de
quem escreve o próprio provider.

A correção é a mesma forma da de cima, mas condicional:
`inspect(user).expired` responde **sem tocar no banco**, então o
`await session.refresh(user)` só acontece para quem de fato expirou. Guard:
`tests/auth/test_expire_on_commit.py`, que monta a factory do jeito default
e exercita as quatro rotas que commitam antes de renderizar — as quatro
falham com `MissingGreenlet` no código da v0.265.0.

Consequência prática: **view que renderiza depois de uma escrita que pode
falhar recarrega, no `await`, tudo o que a página vai ler** — o principal,
a linha pai do formset inline. Sem guard: saber o que o template toca exige
resolver o template, e o `access_policy` do consumidor é código de fora.
O que existe é reprodução por caminho em
`tests/admin/test_form_error_rollback.py` (create, edit, import CSV,
formset inline) — neutralize os quatro reloads e os quatro falham com
`MissingGreenlet`. O policy de acesso faz parte da reprodução de propósito:
uma policy que lê `principal.is_admin` é a segunda coisa que o objeto
expirado quebra.

## `exc.message` mentia quando o raise site passava mensagem (v0.240.0)

`AppException.__init__` gravava a mensagem recebida só em `detail`. `message`
continuava sendo o atributo **de classe**, então
`ConflictException(message="Conflict creating Widget").message` respondia
`"Resource conflict"`. Quem lê `exc.message` de uma exception capturada —
o banner de erro do admin, a página de ativação/reset do fluxo de auth —
reportava o default genérico: `Invalid token` no lugar de
`token expired` / `token already used`, que é o que o serviço tinha
levantado.

A resposta JSON nunca esteve errada, porque o handler usa `detail`. É o que
manteve isso vivo: o caminho testado era o certo, e o atributo com o nome
mais óbvio era o errado. Guard: nenhum — é leitura de atributo em código de
consumidor. O que tem é o par de testes em
`tests/exceptions/test_exceptions.py` fixando instância **e** classe.

## Prosa é o ponto cego dos guards

Nenhum guard lê prosa. Consequências concretas:

- `test_docs_api_guard` garante que todo bloco `python` de doc parseia e que
  todo nome de `__all__` resolve — e **não** pega uma linha de roadmap dizendo
  que algo está em backlog quando já foi entregue. Isso driftou duas vezes
  (tiers do admin, roadmap de genai).
- `test_docs_signature_guard` checa exemplos contra assinaturas reais, mas
  uma frase prometendo um parâmetro inexistente só falha se um exemplo
  passar esse parâmetro.

Daí a regra do `SHIPPED.md` e a releitura obrigatória da prosa no diff.

## Ordem alfabética não é gosto

`tests/test_docs_organization.py` existe porque espelho `.en.md` faltando
cai em **fallback silencioso** no site (a página aparece, em português, sem
aviso) e porque o `mkdocs-static-i18n` traduz rótulo mas **não reordena**
nav compartilhado — é por isso que existem dois `nav:`, e mexer em um sem o
outro produz um site com seções em ordens diferentes por língua.

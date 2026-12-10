# CLAUDE.md — docs/

Regras da documentação. O `CLAUDE.md` da raiz vale também; aqui fica o que só
importa ao escrever página.

Este arquivo **não é página do site**: `mkdocs.yml` o exclui via
`exclude_docs`, e `tests/test_docs_organization.py` o ignora ao varrer páginas.
Por isso ele não tem espelho `.en.md` nem entrada no `nav:`.

## Ao adicionar (ou renomear) uma página

1. **Duas línguas.** `docs/<página>.md` (PT-BR, default) **e**
   `docs/<página>.en.md` (EN-US). Espelho faltando cai em fallback silencioso
   no site: a página aparece, em português, sem aviso.
2. **Dois navs.** A entrada vai no `nav:` de topo **e** no `nav:` do locale
   `en` (dentro do plugin `i18n` no `mkdocs.yml`). O `mkdocs-static-i18n`
   traduz rótulo mas **não reordena** nav compartilhado — é por isso que
   existem dois, e mexer em um exige mexer no outro.
3. **Na posição alfabética**, em cada língua, pelo rótulo visível (comparação
   case- e acento-insensível). Vale para a seção `Receitas`/`Recipes` e a
   subseção `Exemplos completos`/`Complete examples`.
4. **Índice da landing.** Receita nova entra na tabela de
   `docs/recipes/index.md` **e** `.en.md`, também em ordem alfabética.
5. **Referência.** Uma página por módulo em
   `docs/reference/<tema>/<módulo>.md`, aberta por `# \`<módulo>\``, uma
   linha do que cobre e o link de volta ao tema; `docs/reference/<tema>.md`
   é o índice do tema (tabela módulo → o que cobre) e `docs/reference.md` o
   índice geral. Símbolo público novo ganha stub `:::` na página do módulo
   que o define. Módulo novo ganha página, espelho `.en.md` (ponteiro, não
   duplica), linha na tabela do tema e entrada nos dois `nav:`, dentro do
   tema, em ordem alfabética depois do `Índice`/`Index`. A
   `reference/top.md` não renderiza docstring: o hook
   `mkdocs_hooks/reference_top.py` troca o marcador por links `autorefs`
   para o núcleo e para cada nome que a raiz da 0.x exportava
   (`mkdocs_hooks/former_root_exports.json`, o mapa da 0.392.0 congelado),
   com o subpacote de onde importá-lo, e nome sem âncora em página nenhuma derruba o `--strict`.
   Histórico: numa página só o HTML chegou a 76,7 MB (#820); por tema, a 22,8 MB (#878). O `test_site_page_size_guard` falha
   acima de 3 MB por página de referência.
6. **Build limpo.** `make docs-build` (mkdocs `--strict`) com zero warning.
   Âncora quebrada sai só como `INFO`, então ao adicionar link cross-page
   confira a âncora no HTML buildado.
7. **Link para a referência, vindo de página `.en.md`, é caminho do site, não
   `../reference/<tema>/<módulo>.md`.** As páginas `.en.md` da referência são
   ponteiros sem âncora nenhuma, então um destino `.md#simbolo` escrito na
   versão EN vira link morto — reportado só como `INFO`, com o `--strict`
   verde. De `docs/recipes/<p>.en.md` (buildado em `en/recipes/<p>/`) o alvo
   é `../../../reference/<tema>/<módulo>/#simbolo`; na versão PT,
   `../reference/<tema>/<módulo>.md#simbolo`. A âncora mora numa página só:
   ache-a com `grep -l 'id="<simbolo>"' site/reference/*/*/index.html`.
   Confira contando os `../` contra o caminho **buildado**, não contra o
   `docs/`.
8. **Âncora de heading acentuado perde o acento.**
   `## 0.274.0 — só o link mais recente` vira
   `#02740-so-o-link-mais-recente`, não `#02740-só-...`. Escrever o link com
   o acento dá link morto reportado como `INFO`, com o `--strict` verde —
   copie o `id=` do HTML buildado em vez de derivar o slug de cabeça.

9. **Teto de 800 linhas por página** (`tests/test_docs_page_size_guard.py`,
   #877). Página que passa vira um **índice curto** no mesmo caminho (o que
   é, tabela "subpágina → o que resolve", recap) mais uma subpágina por
   tema em `docs/<página>/<tema>.md`, cada uma aberta por `# Título`, uma
   linha do que resolve e o link de volta ao índice. No nav a página vira
   seção: `Índice`/`Index` primeiro, subpáginas em ordem alfabética (o guia
   de migração, por faixa de versão, fica cronológico). Links de outras
   páginas para âncoras da página antiga passam a apontar para a subpágina
   — confira no HTML buildado, não à mão. Modelo: `docs/recipes/genai.md`.

10. **Toda página declara `description:` de uma linha** no front matter, nas
    duas línguas (`tests/test_docs_description_guard.py`, #876): não vazia,
    sem bloco YAML (`>`/`|`), até 200 caracteres. Escreva lendo a página,
    voltada a decidir se vale abri-la — "Use para X; contém Y." /
    "Use to X; covers Y." — e nunca prometa o que a página não mostra. É a
    linha que o `llms.txt` põe depois de cada link
    (`- [título](https://…/página.md): descrição`) e a `<meta name="description">` do
    Material. Na referência, a descrição de página de módulo é a linha "o
    que cobre" que a página já abre. **Seção abre dizendo o que resolve**:
    a primeira frase depois de um `##`/`###` responde "quando eu uso isto?".

    O hook `mkdocs_hooks/llmstxt.py` serve cada página também como `.md`,
    no caminho espelhado de `docs/` (`docs/recipes/genai.md` →
    `/recipes/genai.md`, o `.en.md` → `/en/recipes/genai.md`), e escreve
    `llms.txt` (índice EN), `llms-core.txt` (instalação, arquitetura, padrão
    de serviço, tutorial e índice de receitas, abaixo de 400 000 bytes) e
    `llms-full.txt` (tudo menos a referência). Guard: `tests/test_llmstxt.py`.

## O que fica fora da ordem alfabética, de propósito

Abas de topo (`Início → Instalação → Arquitetura → Tutorial → …`), páginas de
`learning/`, a trilha de `getting-started/` (uv → versões do Python → primeiro
projeto → documentação oficial) e o tour na landing de receitas seguem **ordem
didática**. Ordenar essas seria a regressão.

Fora do nav, a mesma disciplina vale para listas que o leitor usa como índice:
tabela de módulos do README, tabela de extras da instalação (com `[all]` por
último, por ser catch-all) e as páginas temáticas da referência (a Superfície de topo fixa no
início, as demais em ordem alfabética, no nav e na tabela do
`docs/reference.md`), e as páginas de módulo dentro de cada tema (no nav e
na tabela do índice do tema). Dentro da página de módulo, as entradas `:::`
mantêm o agrupamento por submódulo — ali o agrupamento é a informação.

## Estilo de escrita: padrão FastAPI (tiangolo)

Tutorial progressivo (um conceito por página curta), exemplo **completo e
executável** (com imports, sem `...`), explicação pedaço por pedaço, `Recap`
no fim, admonition do Material (`!!! tip`, `!!! warning`, `???` colapsável)
para camadas opcionais, voz em segunda pessoa. Página que é dump de API plano
ou usa fragmento não atende o padrão.

## O que os guards cobrem daqui

`test_docs_organization` (espelho, dois navs, ordem, landing),
`test_docs_api_guard` (todo bloco `python` parseia; nome de `__all__`
resolve), `test_docs_signature_guard` (exemplo casa com assinatura real,
import resolve, versão de snippet ≤ `pyproject.toml`),
`test_docs_examples_compile`/`_names`, `test_reference_coverage`.

**Prosa fica fora de todos eles.** Frase que promete parâmetro inexistente só
falha se um exemplo passar o argumento; roadmap dizendo "backlog" para algo já
entregue não falha nunca. Releia a prosa que escreveu, ou chame o agente
`docs-prose-auditor`.

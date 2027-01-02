---
description: "Use para dar a um assistente de IA o contexto certo do seu serviço: `CLAUDE.md` e `AGENTS.md`, `tempest bundle`, `tempest pr-prompt` e a docs em Markdown."
---

# Trabalhar com IA

Use para um assistente de IA responder sobre o **seu** código e o SDK **atual**, e não sobre
o que ele lembra do treino.

| Você quer | Use |
| --- | --- |
| Que o agente conheça as regras do projeto | [`CLAUDE.md` e `AGENTS.md`](#o-agente-le-o-projeto) |
| Colar num chat o código de uma rota, um service ou uma task | [`tempest bundle`](#colar-codigo-num-chat) |
| Colar uma página desta docs | [Copiar como Markdown](#dar-a-docs-a-ia) |
| A descrição do PR pronta | [`tempest pr-prompt`](#descrever-o-pr) |
| Saber se a mudança da IA piorou algo | [`tempest check` e `tempest bench`](#conferir-o-que-a-ia-escreveu) |

## O agente lê o projeto

O `tempest new` escreve dois arquivos que o agente lê sozinho: o Claude Code lê o
`CLAUDE.md`; Codex e Cursor, o `AGENTS.md`.

- **`CLAUDE.md`**: as camadas, a ordem dos passos de uma feature, o que não reimplementar e
  o que é "pronto".
- **`AGENTS.md`**: aponta para o `CLAUDE.md`. Não há segunda cópia para desatualizar.

Mudou uma regra do projeto? Mude o `CLAUDE.md`, e todos os agentes leem a nova.

## Colar código num chat

Quando o assistente não tem acesso ao repositório, mande só o que importa:

```bash
tempest bundle-route "GET /api/orders" --copy          # parte de uma rota
tempest bundle src.services:OrderService --copy        # de uma classe
tempest bundle src.tasks.orders:close_orders --copy    # de uma task ou consumer
tempest bundle src.services.order -o pedido.md         # do módulo inteiro, num arquivo
```

Os dois comandos seguem o que o ponto de partida usa, dentro do seu projeto, e juntam os
arquivos em Markdown, por camada. O `bundle` lê o código sem importar nem rodar.

O `--copy` põe o resultado na área de transferência com `pbcopy` (macOS), `clip.exe`
(Windows e WSL), `wl-copy` ou `xclip` (Linux), e diz quantos tokens ele ocupa. É uma
estimativa: quatro caracteres por token. Ficou grande? `--max-depth 1` segue só um passo.

!!! warning "É o seu código-fonte"
    Nenhum `.env` entra, mas uma senha escrita num `.py` entra. Leia antes de colar num
    serviço de terceiros.

## Dar a docs à IA

- **Uma página:** o botão **Copiar como Markdown**, no alto de cada página desta docs. Sem
  JavaScript, ele abre o arquivo.
- **A docs toda:** dê ao assistente o endereço do
  [`llms.txt`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/llms.txt), o índice
  com uma linha por página. O
  [`llms-core.txt`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/llms-core.txt)
  traz instalação, arquitetura e tutorial num arquivo só. Os dois são em inglês.

## Descrever o PR

```bash
tempest pr-prompt | claude -p
```

O `pr-prompt` junta o template de PR do repositório, os commits, a lista dos arquivos mudados
e um trecho de até dez deles (`--full` leva todos, inteiros). A saída é texto: serve a qualquer assistente. Veja em
[Integrações, agentes e contrato OpenAPI](cli/integrations.md).

## Conferir o que a IA escreveu

```bash
tempest check                                          # lint, tipos, camadas e testes
tempest bench "GET /api/orders" --compare base.json    # reprova se rodar mais queries
```

O `CLAUDE.md` gerado manda o agente rodar o `tempest check` antes de terminar. Para a IA não
trazer um N+1, use
[`assert_no_repeated_queries`](testing/database.md#n1-no-teste-assert_no_repeated_queries)
no teste da rota.

## Memória e regras entre projetos

O `tempest new` já deixa o projeto pronto para duas ferramentas de terceiros. Nenhuma é
dependência do SDK: sem elas, os arquivos não fazem nada.

- **[ai-memory](https://github.com/akitaonrails/ai-memory)** guarda decisões e descobertas
  entre sessões e entre agentes. O `.ai-memory.toml` gerado diz de qual projeto é a memória,
  liga o resumo ao abrir a sessão e deixa o `.env` fora da captura.
- **[playbook](https://github.com/Hermeson69/playbook)** leva regras e skills suas a todos os
  projetos do Claude Code. As skills `lembrar`, `handoff` e `aprender` usam o ai-memory quando
  ele está conectado. O que o projeto já define vence o playbook, então o `CLAUDE.md` gerado
  continua mandando.

No `CLAUDE.md` há três seções para isso: **Business rules** e **Known pitfalls**, que você
preenche conforme o projeto anda, e **Project memory**, que diz ao agente como usar a memória.

!!! note "O ai-memory captura o que você faz na sessão"
    Se você o instalou no modo `allowlist`, é o `.ai-memory.toml` que autoriza a captura neste
    projeto. Não quer? Crie com `tempest new pedidos --no-agent-memory`, ou apague o arquivo.

Projeto que já existe: rode `ai-memory project init` na raiz dele.

## Recap

- `CLAUDE.md` é a fonte das regras; `AGENTS.md` leva os outros agentes até ela.
- `tempest bundle` e `bundle-route`, com `--copy`, levam o código certo a um chat.
- O botão da página e o `llms.txt` levam a docs.
- `tempest check` e `tempest bench` conferem a resposta.

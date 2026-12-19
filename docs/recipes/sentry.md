---
description: "Use para tirar Bearer, JWT e secret key dos eventos do Sentry; contém make_sentry_before_send, o vazamento que o EventScrubber não pega e redact_in_place."
---

# Sentry (segredo fora do evento)

Você liga o Sentry, um 500 acontece, e o evento chega no painel com o JWT do
usuário em texto puro. Esta receita mostra por que isso acontece mesmo com o
scrubber do Sentry ligado, e como fechar o buraco com uma linha.

!!! info "O código vem do `tempest-common`"
    `make_sentry_before_send` e a `RedactionPolicy` são definidos no [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/redaction/) e reexportados pelo SDK em `tempest_fastapi_sdk.core`, como os mesmos objetos.

!!! info "Instalação"
    Nenhum extra. O SDK não depende do `sentry-sdk`: o callback só conhece o
    formato do evento, um `dict`. Instale o `sentry-sdk` no seu serviço como
    já faria (`uv add sentry-sdk`).

## O vazamento

O `EventScrubber` do Sentry esconde um valor pelo **nome da chave**:
`password`, `authorization`... Um segredo sem chave própria passa direto.

O caso que aparece em todo serviço FastAPI: o Sentry coleta as variáveis
locais de cada frame do traceback (é o default no `sentry-sdk` 2.x e 3.x), e
o `scope` do ASGI está numa delas. Ali os headers são uma **lista de pares**
de bytes, `[(b"authorization", b"Bearer eyJ...")]`. Não há chave
`authorization` para casar, só uma posição numa lista.

Medido com o `sentry-sdk` 2.0.0 e 3.0.2, `sentry_sdk.init` sem opção nenhuma
além do DSN, e um handler que falha com `headers` e `token` como variáveis
locais. As variáveis do frame que saíram para o transporte:

```text
token:   '[Filtered]'                                  (2.0.0)
token:   "'abc'"                                       (3.0.2)
headers: [["b'host'", "b'api.example.com'"],
          ["b'authorization'", "b'Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln'"]]
```

O JWT saiu inteiro nas duas versões. A variável chamada `token` saiu
filtrada só na 2.0.0.

## A correção: redigir pelo valor

`make_sentry_before_send()` monta um `before_send` que passa **toda string**
do evento por uma `RedactionPolicy` — a mesma da
[redação de log](logging.md#dado-pessoal-fora-de-toda-linha-redacttrue) —,
em qualquer profundidade:

```python
import sentry_sdk

from tempest_fastapi_sdk.core import make_sentry_before_send

sentry_sdk.init(
    dsn="https://public@sentry.example.com/1",
    before_send=make_sentry_before_send(),
)
```

O mesmo erro, agora:

```text
message: 'Stripe recusou [Filtered]'
token:   '[Filtered]'
headers: [["b'host'", "b'api.example.com'"],
          ["b'authorization'", "b'Bearer [Filtered]'"]]
```

Igual no 2.0.0 e no 3.0.2. O nome do header e o `host` ficam: você ainda vê
*que* havia um `Authorization`, só não vê o token.

O que a política default do callback esconde:

- **Pelo valor**, em toda string: JWT, `Bearer <credencial>`, e-mail, o
  token das rotas de capacidade do SDK (`/password-reset/<token>`...) e
  `SECRET_KEY_PATTERN` — secret key de terceiro escrita `sk_...` / `rk_...`
  (RevenueCat, Stripe `sk_live_`/`sk_test_`/`rk_live_`/`rk_test_`).
- **Pela chave**, em todo dict: as mesmas chaves sensíveis da redação de log
  (`token`, `password`, `secret`, `authorization`, `cookie`, `email`...),
  além de `chave=valor` dentro de texto.
- Tudo escrito como `[Filtered]` (`SENTRY_FILTERED`), o mesmo marcador do
  `EventScrubber`, para que um valor filtrado pelo Sentry e um filtrado pelo
  SDK se leiam igual no painel.

O callback **soma** ao scrubber do Sentry, não o substitui, e nunca descarta
o evento: devolve o mesmo `dict` que recebeu.

!!! warning "Por valor erra para o lado de esconder"
    `Bearer` casa sem olhar o tamanho, então a frase `"bearer of news"` vira
    `"[Filtered] news"`. E chave com `token` no nome some inteira — inclusive
    `token_type`. É a troca deliberada: um campo menos legível, nunca um
    segredo no painel.

## O evento mantém a forma

O Sentry espera um evento com estrutura: dict onde havia dict, lista onde
havia lista. Por isso o callback não usa `RedactionPolicy.redact_value` (o
que a redação de log usa), que devolve uma cópia achatada: a partir do
oitavo nível de aninhamento o nó vira o `str` dele, tupla vira lista e
`bytes` vira `"b'...'"`. Num evento, `exception.values[0].stacktrace.frames[i].vars.<variável>`
já está no oitavo nível.

Ele usa `RedactionPolicy.redact_in_place`:

- **Sem limite de profundidade.** Dict, lista e set são percorridos com uma
  pilha explícita, então nem um aninhamento maior que o limite de recursão do
  Python estoura. Contêiner visto duas vezes (ciclo, ou o mesmo objeto em dois
  lugares) é percorrido uma vez.
- **No lugar.** Dict e lista são alterados onde estão e voltam como o mesmo
  objeto.
- **Tipos preservados.** Tupla (named tuple também) e `frozenset` voltam como
  o mesmo tipo; `bytes` é decodificado como UTF-8 com `surrogateescape`,
  redigido e codificado de volta, então qualquer sequência de bytes faz o
  caminho de ida e volta.
- **Outros objetos ficam como estão.** Número, `None`, um objeto qualquer:
  nada vira `str`.

Você pode usá-lo fora do Sentry, em qualquer payload que precise sair sem
segredo e sem mudar de forma:

```python
from tempest_fastapi_sdk.core import RedactionPolicy

payload: dict[str, object] = {
    "headers": [(b"host", b"api.example.com"), (b"x-auth", b"Bearer abc123")],
}
RedactionPolicy().redact_in_place(payload)
print(payload)
```

```text
{'headers': [(b'host', b'api.example.com'), (b'x-auth', b'[REDACTED]')]}
```

!!! note "O que o Sentry de fato entrega ao `before_send`"
    Medido no 2.0.0 e no 3.0.2: o `sentry-sdk` serializa o evento **antes**
    de chamar o `before_send`. Por isso, no evento que o callback recebe,
    `bytes` já chega como texto `"b'...'"`, tupla como lista, e a partir de
    certa profundidade das variáveis o próprio Sentry já entrega o nó como
    texto. A preservação de tupla e `bytes` vale para o `redact_in_place`
    usado fora do Sentry; dentro dele, o que importa é a profundidade.

## Sua política

Passe uma `RedactionPolicy` para trocar o que é escondido. Ela **substitui**
a default inteira, então traga junto o que quiser manter — aqui, a secret key
e o marcador do Sentry:

```python
import sentry_sdk

from tempest_fastapi_sdk.core import (
    SECRET_KEY_PATTERN,
    SENTRY_FILTERED,
    RedactionPolicy,
    make_sentry_before_send,
)

policy: RedactionPolicy = RedactionPolicy(
    extra_keys={"cpf"},
    extra_patterns=(SECRET_KEY_PATTERN,),
    replacement=SENTRY_FILTERED,
)
sentry_sdk.init(
    dsn="https://public@sentry.example.com/1",
    before_send=make_sentry_before_send(policy),
)
```

!!! tip "Tipagem"
    O callback é genérico no tipo do evento, então o `sentry_sdk.init`
    aceita sem `cast` — conferido com mypy `--strict` e basedpyright contra
    os stubs do `sentry-sdk` 2.0.0 e 3.0.2. Um `def before_send(event:
    dict[str, object], hint: object) -> dict[str, object]` escrito à mão é
    recusado pelos dois, porque o Sentry tipa o evento como `TypedDict`.

!!! note "`_meta` fica de fora"
    O `sentry-sdk` 2.x anota valores cortados em `event["_meta"]`, com o
    caminho do valor como chave: uma variável `token` cortada vira
    `_meta...vars.token = {"": {"rem": [...]}}`. Isso não é dado do evento,
    e redigir por chave transformaria a anotação em string. O callback pula
    a chave `_meta` do topo (`SENTRY_META_KEY`).

## Recap

- O `EventScrubber` do Sentry filtra por nome de chave; o header
  `Authorization` dentro do `scope` do ASGI é uma lista de pares e passa
  direto — medido no `sentry-sdk` 2.0.0 e 3.0.2.
- `sentry_sdk.init(before_send=make_sentry_before_send())` redige pelo valor
  (JWT, `Bearer`, e-mail, `sk_...`) e pela chave, escrevendo `[Filtered]`.
- O evento é alterado no lugar, sem limite de profundidade, e volta o mesmo
  objeto — nunca `None`.
- `RedactionPolicy.redact_in_place` é a peça por baixo, e serve para qualquer
  payload que precise manter tupla, `bytes` e aninhamento.
- Política própria substitui a default: traga `SECRET_KEY_PATTERN` e
  `SENTRY_FILTERED` junto se quiser mantê-los.

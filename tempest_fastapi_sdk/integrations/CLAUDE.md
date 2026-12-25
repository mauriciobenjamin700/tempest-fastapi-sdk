# CLAUDE.md — integrations/

Regras deste subpacote. O `CLAUDE.md` da raiz vale também; aqui fica o que só
importa quando você mexe em integração com API de terceiro.

## O núcleo mora no `tempest-integrations`

Cliente, schema, verificação de webhook, adapter e dublê de provedor são do
[`tempest-integrations`](https://github.com/mauriciobenjamin700/tempest-integrations).
Aqui o módulo é um reexport fino, e correção no comportamento de um provedor
nasce lá. **Fica no SDK** o que precisa de FastAPI, de tabela ou de settings:

- `messaging/zap/{inbox,router}.py`;
- `payment/adapters/{_mercado_pago_delivery,mercado_pago_router,mercado_pago_simulation,mercado_pago_simulator}.py`;
- `storage/google_drive/{oauth,storage}.py`;
- a metade FastAPI de `subscriptions/revenuecat/webhooks.py`;
- todo `make_*_webhook_dependency` e os `webhook_verifier`, que somam o
  `dependency()` do SDK ao verificador do pacote.

Ao mexer aqui:

- Nome novo no pacote entra no módulo espelho com `from x import Y as Y` **e**
  `__all__`. Guard: `tests/test_integrations_reexport_guard.py`, que compara os
  objetos com `is` e cobra a lista do que é borda.
- O que ficou importa do pacote, não do caminho antigo do SDK.
- O `integrations/__init__.py` registra as exceções do SDK
  (`register_extracted_errors`), então `raise ApifyRequestError.build(...)` no
  pacote chega como `ApifyRequestException`. Erro novo segue os quatro passos do
  `CLAUDE.md` da raiz.

## Forma do namespace

`integrations/<tipo>/<provedor>` — agrupado pelo **que o terceiro faz**
(`payment`), não pelo nome do vendor. Serviço que troca de provedor muda um
segmento de import. Nada aqui é importado por `import tempest_fastapi_sdk`;
cada integração é alcançada pelo caminho do provedor.

## Cliente não carrega framework

Importar um cliente, um adapter ou o contrato não carrega `fastapi` nem
`sqlalchemy` (#1233). Três regras:

- **`__init__` que alcança dependency, router ou tabela é lazy** (PEP 562):
  import sob `TYPE_CHECKING` e nome resolvido no `__getattr__`. Um import de
  `webhooks` no topo de um `__init__` leva o FastAPI a todo cliente da árvore.
- **Exceção do SDK é importada na linha de cima do `raise`**, dentro da
  função. No topo do módulo ela carrega o FastAPI no import, porque herda de
  `fastapi.HTTPException`.
- **Dependency, router e tabela moram em módulo próprio**, listado em
  `EDGE_MODULES` do guard. Tipo que o adapter lê (o evento do webhook) fica fora
  dele, em `_webhook_event.py`.

Guard: `tests/test_integrations_framework_free_guard.py`.

## Regenerar é no `tempest-integrations`

`make <provedor>-regen`, `-fetch` e `-diff`, a spec pinada, os overlays que
corrigem a spec e o teste de drift moram lá. O SDK recebe o resultado subindo o
piso do pacote; depois de subir, o guard de reexport diz quais nomes faltam.

O **gerador** (`tempest_fastapi_sdk/openapi/`, `tempest_fastapi_sdk/asyncapi/`)
continua aqui, porque é ele que o `tempest openapi-client` roda no serviço do
usuário e que o pacote usa para gerar. Por isso ficaram em `scripts/` os dois
overlays com o `overlay_enums.py`, e em `vendor/` as specs: são a entrada real
de `tests/openapi/test_runtime_target.py`. Ao mexer no gerador:

- **O codegen espelha o formatter.** Teste com `run_format=False`, porque o
  `ruff` normaliza aspas por escape, nunca quebra string longa e junta literal
  solto, então gerador validado só com formatação ligada esconde o que ele de
  fato emite.
- **O formatter também desfaz quebra — e sem reconferir a régua.** Docstring
  cujo conteúdo cabe em **uma** linha tem o `"""` de fecho puxado de volta
  para ela, mesmo que o resultado passe de 88 colunas
  ([medição](../../LESSONS.md#o-formatter-desfaz-quebra-de-docstring-v02490)).
  Emissor que mira exatamente a régua entrega `E501`; o alvo da última linha
  de conteúdo é `MAX_LINE - 3`, ou duas linhas de conteúdo.
- **Mudou a saída do gerador?** Regenere os clientes no `tempest-integrations`
  com o SDK novo e leia o diff antes da release: nenhum teste daqui compara os
  dois.

## A direção do dado decide a regra do campo

`components.schemas` é um saco de tipos sem direção, mas a mesma forma
significa coisas opostas ao ler e ao escrever. Array opcional é o caso
pago: numa resposta, ausente é `[]` (a convenção de coleção-vazia-é-sucesso
do repo); num corpo de request, `[]` é uma **afirmação** — a Woovi responde
`400 O array de split precisa ter ao menos um item` e aceita o mesmo corpo
sem a chave ([lição](../../LESSONS.md#o-teste-que-olha-só-para-a-resposta-não-vê-o-corpo-v02650)).

O gerador já mantém o fechamento das duas direções
(`_reachable` sobre `body_annotations` e `response_annotations`), usado
desde a v0.260.0 para decidir `extra="allow"`. Regra nova que dependa de
direção **reusa esse fechamento** — não inventa outro caminho, e não
decide durante a recursão, onde a ordem de visita escolheria por você.
Modelo alcançado nas duas direções fica com a grafia de resposta; o
`exclude_unset` do `_dump` cobre o envio.

Guard: `tests/openapi/test_payload_arrays.py` fixa as quatro direções.

## `__all__` é obrigatório, e wildcard não é re-export

Superfície gerada é resolvida de forma lazy (PEP 562 `__getattr__`) e exposta
ao type-checker com `from ...schemas import *` sob `TYPE_CHECKING` — **isso não
exporta nada** para o consumidor
([medição](../../LESSONS.md#wildcard-não-é-re-export-v02320)).

O que fazer aqui: `__all__` é a única forma disponível, e é suficiente. Nos dois
`schemas.py` (OpenPix e Mercado Pago) o módulo é `from ... import *` mais o
`__all__` literal, liberado do `F405` no `pyproject.toml`; o guard de reexport
falha se o pacote exportar um nome que a lista não tem.

Fora da superfície gerada, vale a regra da raiz: `from x import Y as Y` **e**
`__all__`, as duas formas.

## `Field(alias=...)` é defeito

Escreva o nome do fio duas vezes: `validation_alias` para ler,
`serialization_alias` para escrever. `tests/test_alias_guard.py` falha se
`alias=` voltar; a medição que motivou o guard está em
[`LESSONS.md`](../../LESSONS.md#fieldalias-quebra-o-consumidor-não-o-runtime-v02340).

## Armadilhas de API de terceiro já pagas

Levantadas na integração OpenPix, e o tipo de coisa a conferir em provedor
novo antes de confiar na spec:

- chave de assinatura de webhook em **RSA-1024** (não 2048);
- valor monetário em **centavo dentro de float** — daí existir `to_cents`;
- prefixo de rota irregular entre grupos de endpoint;
- **zero `operationId`** na spec, então o nome de método é derivado pelo
  gerador e é decisão nossa, não do provedor.

Cada uma dessas é uma coisa que a spec não diz e que só apareceu batendo na
API. Provedor novo: mede antes de documentar.

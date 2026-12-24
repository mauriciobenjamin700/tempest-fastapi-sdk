---
description: "Use para exigir `title`, `description` e `examples` nos campos de schema que chegam ao `openapi.json`, com o comando `tempest lint-schemas`."
---

# Metadado de schema: `tempest lint-schemas`

Use para cobrar `title`, `description` e `examples` nos campos dos schemas que chegam ao `openapi.json`.

Parte da receita [CLI](../cli.md).

O cliente lê o `openapi.json`, e um campo sem `title`, `description` e
`examples` chega lá só com nome e tipo. Essa regra não sai de `ast`: o
metadado só existe depois que o Pydantic montou o modelo. Por isso ela
**importa** o pacote de schemas (`src.schemas`, ou `app.schemas`), em vez de
ler o código como o `lint-layers`:

```python
# src/schemas/order.py
from pydantic import Field
from tempest_fastapi_sdk import BaseSchema


class AddressSchema(BaseSchema):
    """Endereço de entrega."""

    city: str = Field(title="Cidade", description="Cidade da entrega.")


class OrderCreateSchema(BaseSchema):
    """Pedido novo."""

    total_cents: int
    address: AddressSchema = Field(title="Endereço", description="Onde entregar.")
```

`tempest lint-schemas` (com `src/schemas/__init__.py` exportando os dois;
saída real, exit code `1`):

```text
src.schemas.order.AddressSchema.city: missing examples
src.schemas.order.OrderCreateSchema.total_cents: missing title, description, examples
2 schema field(s) without documentation.
```

- O campo **folha** (um valor: `str`, `int`, enum, `list[str]`) precisa dos
  três. O campo que **guarda outro schema** (`AddressSchema`,
  `list[ItemSchema]`, `ItemSchema | None`) precisa só de `title` e
  `description` — os exemplos são os do schema de dentro. Por isso o
  `address` passa.
- Cada campo sai uma vez, na classe que o declara, mesmo herdado por vários
  schemas exportados. Os campos que o `BaseResponseSchema` traz (`id`,
  `created_at`...) já vêm documentados.
- Título em branco e `examples=[]` contam como ausentes. Pacote que não
  importa sai com exit code `2` e o traceback.

## O exemplo de um campo de lista é uma lista

`examples` é uma lista de **valores inteiros**. Num `tags: list[str]`,
`examples=["a", "b"]` documenta uma string onde o payload pede um array: o Swagger
mostra o item solto, e quem copia recebe `422`. Este schema tem esse erro e outro,
um exemplo que o próprio campo recusa:

```python
# src/schemas/order.py
from enum import Enum

from pydantic import Field
from tempest_fastapi_sdk import BaseSchema


class OrderStatusEnum(Enum):
    """Onde o pedido está."""

    OPEN = "open"
    PAID = "paid"


class OrderFilterSchema(BaseSchema):
    """Filtro da listagem."""

    tags: list[str] = Field(
        title="Tags", description="Tags do pedido.", examples=["a", "b"]
    )
    status: OrderStatusEnum = Field(
        title="Status", description="Status do pedido.", examples=["opne"]
    )
```

Saída real do `tempest lint-schemas`, exit code `1`:

```text
src.schemas.order.OrderFilterSchema.status: SCH001 (warning) example 'opne' does not validate: Input should be 'open' or 'paid'
1 example(s) refused by their field (warning).
src.schemas.order.OrderFilterSchema.tags: a list field takes a list of lists: examples=[['a', 'b']]
1 schema field(s) without documentation.
```

| O que acusa | Severidade | Onde falha |
| --- | --- | --- |
| item solto num campo que só aceita lista (`list`, `set`, `tuple`, `Sequence`, com ou sem `None`) | erro | no comando e no `assert_schema_metadata` |
| `SCH001` — exemplo que o tipo ou os limites do campo recusam | aviso | em lugar nenhum: o comando imprime e o exit code não muda |

Para acusar o `SCH001` na suíte também, chame `schema_example_findings`:

```python
# tests/unit/architecture/test_schema_examples.py
import src.schemas
from tempest_fastapi_sdk.testing import schema_example_findings


def test_every_example_is_a_valid_value() -> None:
    """Cenário: os exemplos de ``src.schemas``. Esperado: o campo aceita todos."""
    findings = schema_example_findings(src.schemas)
    assert [finding.render() for finding in findings] == []
```

O exemplo é validado como o JSON que o cliente manda, com o `model_config` do
schema: num campo `strict=True`, `examples=["2026-01-01T00:00:00Z"]` vale para um
`datetime`, e um `pattern` com lookahead funciona se o model pede
`regex_engine="python-re"`.

Se o campo recebe a lista escrita como texto, o texto é o exemplo certo e nenhuma das
duas checagens acusa: `Json[list[int]]`, `BeforeValidator` que faz `split(",")`,
`@field_validator` ou `@model_validator` com `mode="before"`, `"plain"` ou `"wrap"`.

Ficam de fora do `SCH001` os campos em que o tipo sozinho não decide: `UploadFile`,
campo que um validador da classe reescreve antes do tipo, o campo genérico de uma base
(o `items` do `BasePaginationSchema`) e o exemplo em que um validador levanta outra
coisa que não uma recusa (`AttributeError`).

## Na suíte

O mesmo check roda **dentro da suíte**, que é como o projeto do
`tempest new` o cobra a cada `tempest check` — o scaffold já traz este
teste:

```python
# tests/unit/architecture/test_schemas.py
import src.schemas
from tempest_fastapi_sdk.testing import assert_schema_metadata


def test_exported_schemas_carry_metadata() -> None:
    """Cenário: os schemas que ``src.schemas`` exporta.

    Esperado: todo campo traz ``title``, ``description`` e ``examples``.
    """
    assert_schema_metadata(src.schemas)
```

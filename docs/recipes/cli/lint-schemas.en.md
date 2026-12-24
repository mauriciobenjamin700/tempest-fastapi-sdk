---
description: "Use to require `title`, `description` and `examples` on schema fields that reach `openapi.json`, with the `tempest lint-schemas` command."
---

# Schema metadata: `tempest lint-schemas`

Use to demand `title`, `description` and `examples` on the schema fields that reach `openapi.json`.

Part of the [CLI](../cli.md) recipe.

The client reads the `openapi.json`, and a field without `title`,
`description` and `examples` arrives there with a name and a type only. This
rule cannot come from `ast`: the metadata only exists once Pydantic built
the model. So it **imports** the schemas package (`src.schemas`, or
`app.schemas`) instead of reading the source like `lint-layers`:

```python
# src/schemas/order.py
from pydantic import Field
from tempest_fastapi_sdk import BaseSchema


class AddressSchema(BaseSchema):
    """Delivery address."""

    city: str = Field(title="City", description="Delivery city.")


class OrderCreateSchema(BaseSchema):
    """A new order."""

    total_cents: int
    address: AddressSchema = Field(title="Address", description="Where to deliver.")
```

`tempest lint-schemas` (with `src/schemas/__init__.py` exporting both; real
output, exit code `1`):

```text
src.schemas.order.AddressSchema.city: missing examples
src.schemas.order.OrderCreateSchema.total_cents: missing title, description, examples
2 schema field(s) without documentation.
```

- A **leaf** field (a value: `str`, `int`, an enum, `list[str]`) needs all
  three. A field **holding another schema** (`AddressSchema`,
  `list[ItemSchema]`, `ItemSchema | None`) needs only `title` and
  `description` — its examples are the nested schema's. That is why
  `address` passes.
- Each field is reported once, on the class declaring it, however many
  exported schemas inherit it. The fields `BaseResponseSchema` brings (`id`,
  `created_at`...) are already documented.
- A blank title and `examples=[]` count as missing. A package that does not
  import exits `2` with the traceback.

## The example of a list field is a list

`examples` is a list of **whole values**. On `tags: list[str]`,
`examples=["a", "b"]` documents a string where the payload takes an array: Swagger
shows the loose item, and whoever copies it gets a `422`. This schema has that
mistake and another one, an example its own field refuses:

```python
# src/schemas/order.py
from enum import Enum

from pydantic import Field
from tempest_fastapi_sdk import BaseSchema


class OrderStatusEnum(Enum):
    """Where the order is."""

    OPEN = "open"
    PAID = "paid"


class OrderFilterSchema(BaseSchema):
    """Listing filter."""

    tags: list[str] = Field(
        title="Tags", description="Order tags.", examples=["a", "b"]
    )
    status: OrderStatusEnum = Field(
        title="Status", description="Order status.", examples=["opne"]
    )
```

Real output of `tempest lint-schemas`, exit code `1`:

```text
src.schemas.order.OrderFilterSchema.status: SCH001 (warning) example 'opne' does not validate: Input should be 'open' or 'paid'
1 example(s) refused by their field (warning).
src.schemas.order.OrderFilterSchema.tags: a list field takes a list of lists: examples=[['a', 'b']]
1 schema field(s) without documentation.
```

| What it reports | Severity | Where it fails |
| --- | --- | --- |
| a loose item on a field that only takes a list (`list`, `set`, `tuple`, `Sequence`, with or without `None`) | error | in the command and in `assert_schema_metadata` |
| `SCH001` — an example the field's type or constraints refuse | warning | nowhere: the command prints it and the exit code does not change |

To fail on `SCH001` in the suite too, call `schema_example_findings`:

```python
# tests/unit/architecture/test_schema_examples.py
import src.schemas
from tempest_fastapi_sdk.testing import schema_example_findings


def test_every_example_is_a_valid_value() -> None:
    """Cenário: the examples of ``src.schemas``. Esperado: the field accepts all."""
    findings = schema_example_findings(src.schemas)
    assert [finding.render() for finding in findings] == []
```

The example is validated as the JSON a client sends, with the schema's
`model_config`: in a `strict=True` field, `examples=["2026-01-01T00:00:00Z"]` is right
for a `datetime`, and a `pattern` with a lookahead works if the model asks for
`regex_engine="python-re"`.

If the field takes the list written as text, the text is the right example and neither
check reports it: `Json[list[int]]`, a `BeforeValidator` that does `split(",")`, a
`@field_validator` or a `@model_validator` with `mode="before"`, `"plain"` or `"wrap"`.

`SCH001` leaves out the fields whose type alone cannot decide: `UploadFile`, a field a
validator of the class rewrites before the type, the generic field of a base (the
`items` of `BasePaginationSchema`), and the example on which a validator raises
something that is not a refusal (`AttributeError`).

## In the suite

The same check runs **inside the suite**, which is how the `tempest new`
project enforces it on every `tempest check` — the scaffold already ships
this test:

```python
# tests/unit/architecture/test_schemas.py
import src.schemas
from tempest_fastapi_sdk.testing import assert_schema_metadata


def test_exported_schemas_carry_metadata() -> None:
    """Cenário: the schemas ``src.schemas`` exports.

    Esperado: every field carries ``title``, ``description`` and ``examples``.
    """
    assert_schema_metadata(src.schemas)
```

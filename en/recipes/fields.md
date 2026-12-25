# Validated fields (ready-made types)

Instead of repeating `Field(gt=0, ...)` on every schema, the SDK ships
`Annotated` types with the validation rule baked in — the field becomes
**self-describing**. They follow the same `*Field` convention as the BR
fields (`CPFField`, `UFField`, …): anything ending in `Field` is a
ready-to-use schema field type. An invalid value becomes a
`ValidationError` → HTTP 422 via the SDK handler.

!!! info "The types come from `tempest-common`"
    The `*Field` types on this page (BR aside, which come from `tempest_common.br`; see [BR helpers](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/br-helpers.md)) are defined in [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/en/fields/) and re-exported from `tempest_fastapi_sdk.utils`, as the same objects.

```python
from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.utils import CentsField, PercentField, SlugField


class ProductCreateSchema(BaseSchema):
    slug: SlugField              # lowercase kebab-case
    price_cents: CentsField      # int >= 0 (money in cents)
    discount: PercentField       # float in [0, 100]
```

## Integers

| Type | Rule | Use |
| --- | --- | --- |
| `PositiveIntField` | `> 0` | quantities, counts, 1-based ids |
| `NonNegativeIntField` | `>= 0` | counters that reset to zero |
| `CentsField` | `>= 0` | money in minor units (cents) |
| `PortField` | `1..65535` | TCP/UDP port |

!!! tip "Money in cents"
    Store monetary values as an **integer of cents** (`CentsField`) to
    avoid binary-float rounding. Divide by 100 only at the presentation
    edge. When the contract requires an exact decimal (e.g. a gateway
    payload), use `PriceField`.

## Floats

| Type | Rule |
| --- | --- |
| `PositiveFloatField` | `> 0` |
| `NonNegativeFloatField` | `>= 0` |
| `PercentField` | `0..100` |
| `RatioField` | `0..1` (fractions/probabilities) |
| `LatitudeField` | `-90..90` |
| `LongitudeField` | `-180..180` |

## Decimals

`PriceField` is a non-negative `Decimal` with 2 places:

```python
from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.utils import PriceField


class InvoiceSchema(BaseSchema):
    total: PriceField     # "9.99" -> Decimal("9.99"); "1.999" and "-1" rejected
```

For **ratios and percentages**, there is the decimal counterpart of
`RatioField` / `PercentField`:

| Type | Rule | When |
| --- | --- | --- |
| `DecimalRatioField` | `Decimal` in `0..1` | A fraction that multiplies money |
| `DecimalPercentField` | `Decimal` in `0..100` | A percentage that multiplies money |
| `SignedDecimalRatioField` | `Decimal` `<= 1` | A derived fraction that may go negative |

```python
from decimal import Decimal

from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.utils import DecimalRatioField, PriceField


class QuoteSchema(BaseSchema):
    reference: PriceField
    discount: DecimalRatioField    # Decimal("0.28"), not 0.28

    def proposal(self) -> Decimal:
        """Return the reference amount minus the discount."""
        return self.reference * (Decimal(1) - self.discount)
```

!!! danger "Never use `RatioField` where the fraction multiplies money"
    `RatioField` and `PercentField` are annotated on `float`.
    `Decimal("0.28")` becomes `0.28`, Pydantic accepts it silently, and the
    first multiplication by a `PriceField` raises `TypeError` — or worse,
    someone "fixes" it with a `float()` and the cent is gone. In a public
    procurement bid, one cent disqualifies the proposal.

!!! note "Why `SignedDecimalRatioField` has a ceiling but no floor"
    It is for a **derived** fraction: the balancing line the premises left no
    slack for, the closing difference a document must disclose rather than
    clamp. Over 100% is a bug; under 0% is news.

## Strings

| Type | Rule |
| --- | --- |
| `NonEmptyStrField` | trims whitespace and rejects empty (whitespace-only too) |
| `SlugField` | lowercase kebab-case (`my-post-1`) |
| `RawTextField` | keeps the text **exactly** as sent, without trimming whitespace |
| `OptionalTextField` | `str` or `None`; blank text becomes `None` |
| `CollapsedStrField` | trims and leaves a single space between words |
| `HexColorField` | CSS hex color (`#fff` or `#abc123`) |

```python
from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.utils import HexColorField, NonEmptyStrField, SlugField


class CategorySchema(BaseSchema):
    name: NonEmptyStrField     # "  Drinks " -> "Drinks"; "   " rejected
    slug: SlugField
    color: HexColorField
```

### Free text: `RawTextField`

`BaseSchema` turns on `str_strip_whitespace=True`: every `str` arrives
trimmed. That is right for names and e-mails; for **content** it corrupts the
data. A streaming delta `" mundo"` becomes `"mundo"`, and the prompt reaches
the model different from what the client sent. Annotate the content field
with `RawTextField`:

```python
from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.utils import RawTextField


class ChatDeltaSchema(BaseSchema):
    """A streamed chunk of a model answer."""

    role: str
    content: RawTextField


chunk = ChatDeltaSchema(role=" assistant ", content=" mundo\n")
print(repr(chunk.role), repr(chunk.content))
```

Output (measured, pydantic 2.13.5):

```text
'assistant' ' mundo\n'
```

`role` is still trimmed; only the annotated field escapes. It holds on
assignment too (`validate_assignment`): `chunk.content = "  x "` stores
`"  x "`.

### Text from a form: `OptionalTextField` and `CollapsedStrField`

A form sends `""` for the optional field nobody filled in. Stored like that, the
database ends up with two ways of saying "no value". And a code typed by hand
arrives with repeated spaces: `"A  12"` and `"A 12"` become two keys. These two
types give the text a single form:

```python
from pydantic import Field, ValidationError

from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.utils import CollapsedStrField, OptionalTextField


class AnimalSchema(BaseSchema):
    """An animal, the way someone types it in."""

    tag: CollapsedStrField = Field(min_length=1)
    nickname: OptionalTextField = Field(default=None, min_length=2, max_length=10)


animal: AnimalSchema = AnimalSchema(tag=" A   12 ", nickname="   ")
print(animal)  # tag='A 12' nickname=None

animal.nickname = "  Daisy  "
print(animal.nickname)  # Daisy

try:
    AnimalSchema(tag="   ", nickname=" a ")
except ValidationError as error:
    print([item["loc"][0] for item in error.errors()])  # ['tag', 'nickname']
```

`min_length` and `max_length` measure the text **once normalized**: `" a "` has
one character, and `"   "` has none. `CollapsedStrField` alone accepts blank text
(it becomes `""`); `min_length=1` is what refuses it.

!!! warning "The limit of `OptionalTextField` goes in `= Field(...)`"
    Inside `Annotated` the limit measures the result, and `None` has no length:
    Pydantic raises `TypeError`. In a route,
    `Annotated[OptionalTextField, Query(max_length=10)]` answers **500** when the
    field arrives blank. For a query filter, put the limit in a schema:

    ```python
    from typing import Annotated

    from fastapi import FastAPI, Query
    from pydantic import Field

    from tempest_fastapi_sdk import BaseSchema
    from tempest_fastapi_sdk.utils import OptionalTextField


    class AnimalFilterSchema(BaseSchema):
        """The filters accepted in the query string."""

        nickname: OptionalTextField = Field(default=None, max_length=10)


    app: FastAPI = FastAPI()


    @app.get("/animals")
    async def search(
        filters: Annotated[AnimalFilterSchema, Query()],
    ) -> dict[str, str | None]:
        """`?nickname=` arrives as `None`; a name that is too long gets 422."""
        return {"nickname": filters.nickname}
    ```

## Locale

`LocaleField` is the language counterpart of `UFField`: an
`Annotated[LocaleEnum, ...]` that **normalizes the input** to the canonical form of
the [`LocaleEnum`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/reference.md) enum. Under `BaseSchema` the populated
attribute is the canonical `str`, not the member — `BaseSchema` sets
`use_enum_values=True`, so `"pt_BR"` goes in and `"pt-BR"` comes out, and
`isinstance(value, LocaleEnum)` is `False`. On a plain `pydantic.BaseModel`, without
that config, you get the member. It accepts case/separator variants
(`"pt_BR"`, `"PT-BR"`) and the bare primary subtag (`"pt"` → `LocaleEnum.PT_BR`);
a tag outside the enum becomes a `422`.

```python
from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.core import LocaleEnum
from tempest_fastapi_sdk.utils import LocaleField


class ProfileUpdateSchema(BaseSchema):
    locale: LocaleField | None = None   # "pt_BR" -> LocaleEnum.PT_BR; "xx-YY" -> 422
```

!!! tip "Enum vs. Field"
    Use the **`LocaleEnum` enum** when you already hold the canonical tag
    (constants, internal logic). Use **`LocaleField`** on a request schema,
    where the input is client-supplied and worth normalizing — the same
    relationship `UFEnum` has to `UFField`. To store the language on a table, see
    [`LocaleColumnMixin`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/mixins.md#locale-the-users-preferred-language).

## Pix key

`PixKeyField` validates the **five** BACEN Pix key types in a single
field and normalizes to a canonical form. An invalid key →
`ValidationError` → 422.

| Type | Example | Normalizes to |
| --- | --- | --- |
| CPF | `529.982.247-25` | `52998224725` (digits) |
| CNPJ | `11.222.333/0001-81` | `11222333000181` (digits) |
| Email | `Ana@Example.com` | `ana@example.com` (lowercased) |
| Phone | `+5511999998888` | `+5511999998888` (E.164) |
| Random (EVP) | `123e4567-e89b-12d3-a456-426614174000` | same, lowercased (UUID) |

```python
from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.utils import CentsField
from tempest_fastapi_sdk.utils import PixKeyField


class PixTransferSchema(BaseSchema):
    to_key: PixKeyField      # accepts CPF/CNPJ/email/phone/random
    amount_cents: CentsField
```

Need to know **which** type a key is (routing, UI, business rule)? Use the
helpers — they don't require the field:

```python
from tempest_fastapi_sdk.utils import PixKeyType, detect_pix_key_type, is_valid_pix_key


detect_pix_key_type("ana@example.com")   # -> PixKeyType.EMAIL
detect_pix_key_type("+5511999998888")    # -> PixKeyType.PHONE
detect_pix_key_type("bad-key")           # -> None
is_valid_pix_key("529.982.247-25")       # -> True
```

Outside a schema (in a service, a queue handler), `normalize_pix_key`
applies the same normalization as the table above and raises `ValueError`
for an invalid key. Use it before storing or comparing keys, so
`Ana@Example.com` and `ana@example.com` are the same row:

```python
from tempest_fastapi_sdk.utils import normalize_pix_key

for key in ["529.982.247-25", "  Ana@Example.com ", "123E4567-E89B-12D3-A456-426614174000", "bad-key"]:
    try:
        print(repr(normalize_pix_key(key)))
    except ValueError as exc:
        print("ValueError:", exc)
```

```text
'52998224725'
'ana@example.com'
'123e4567-e89b-12d3-a456-426614174000'
ValueError: invalid PIX key
```

!!! info "Validation by shape + check digits"
    Detection is by shape: `@` → email, leading `+` → E.164 phone, UUID →
    random; otherwise digits + **check digits** decide between CPF and
    CNPJ (a CPF with wrong check digits is rejected). Phone follows
    Brazilian E.164 (`+55` + area + number, 10-11 digits after `+55`).
    A key longer than **77 characters** after `strip` (BACEN's cap for an
    email key, the longest of the five) is refused before any regex runs,
    so validation cost does not grow with the size of the submitted value.
    The email domain needs non-empty labels: `a@b..c`, `a@.b` and `a@b.c.`
    are refused.

## Full example (schema + route + 422)

The types are plain `Annotated` — they work in any `BaseSchema`, and
FastAPI itself turns a body validation failure into a **422**.
Complete program:

```python
# src/schemas/product.py
from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.utils import (
    CentsField,
    NonEmptyStrField,
    PercentField,
    SlugField,
)


class ProductCreateSchema(BaseSchema):
    name: NonEmptyStrField
    slug: SlugField
    price_cents: CentsField
    discount_percent: PercentField = 0.0
```

```python
# src/api/routers/products.py
from fastapi import APIRouter

from src.schemas.product import ProductCreateSchema

router = APIRouter()


@router.post("/products")
async def create_product(payload: ProductCreateSchema) -> dict[str, str]:
    """Create a product. An invalid payload never reaches here — it 422s."""
    return {"slug": payload.slug}
```

An invalid `POST` (`{"name": "x", "slug": "Not A Slug", "price_cents": -5}`)
gets a **422** with **FastAPI's default** body — one entry per field, in
the order the fields appear in the schema (`slug` before `price_cents`),
with the submitted value echoed in `input`:

```json
{
  "detail": [
    {
      "type": "string_pattern_mismatch",
      "loc": ["body", "slug"],
      "msg": "String should match pattern '^[a-z0-9]+(?:-[a-z0-9]+)*$'",
      "input": "Not A Slug",
      "ctx": {"pattern": "^[a-z0-9]+(?:-[a-z0-9]+)*$"}
    },
    {
      "type": "greater_than_equal",
      "loc": ["body", "price_cents"],
      "msg": "Input should be greater than or equal to 0",
      "input": -5,
      "ctx": {"ge": 0}
    }
  ]
}
```

That is the body with or without `register_exception_handlers(app)`: by
default the SDK leaves the 422 alone. For the SDK envelope — the same shape
as every other error, with `code`, messages from the `MessageCatalog`, and
**without** echoing `input` —, turn on `envelope_validation_errors=True`:

```python
from fastapi import FastAPI
from tempest_fastapi_sdk import register_exception_handlers

from src.api.routers.products import router

app = FastAPI()
register_exception_handlers(app, envelope_validation_errors=True)
app.include_router(router)
```

The same `POST` then gets:

```json
{
  "detail": "Validation error",
  "code": "VALIDATION_ERROR",
  "details": {
    "errors": [
      {
        "loc": ["body", "slug"],
        "type": "string_pattern_mismatch",
        "msg": "String should match pattern '^[a-z0-9]+(?:-[a-z0-9]+)*$'"
      },
      {
        "loc": ["body", "price_cents"],
        "type": "greater_than_equal",
        "msg": "Input should be greater than or equal to 0"
      }
    ]
  }
}
```

!!! tip "Optional, default and list"
    They compose like any Pydantic type: `CentsField | None = None`,
    `discount: PercentField = 0.0`, `list[SlugField]`. The rule still
    applies to each list element.

## Composing your own

Every `*Field` is just an `Annotated[type, Field(...)]`. Need a rule the
SDK doesn't ship? Build yours with the same pattern — no magic:

```python
from typing import Annotated

from pydantic import Field

from tempest_fastapi_sdk import BaseSchema


# Stock quantity: integer from 0 to 100000.
StockField = Annotated[int, Field(ge=0, le=100_000)]

# 3 uppercase letters (e.g. an ISO-4217 currency code).
CurrencyCodeField = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]


class SkuSchema(BaseSchema):
    stock: StockField
    currency: CurrencyCodeField      # "BRL" ok; "brl" / "REAL" rejected
```

Prefer the SDK types when an equivalent exists (self-description +
cross-service consistency); roll your own only for domain-specific rules.

!!! warning "Common gotchas"
    - **`CentsField` vs `PriceField`** — store money as an integer of
      cents (`CentsField`) to dodge binary float; use `PriceField`
      (`Decimal`, 2 places) only when the **contract** demands a decimal.
    - **`PercentField` vs `RatioField`** — `Percent` is `0..100` (a human
      types "15"); `Ratio` is `0..1` (fraction/probability, "0.15"). Don't
      mix the two in the same flow.
    - **`NonEmptyStrField`** trims **before** validating — `"  "`
      (whitespace-only) is rejected as empty.

## Recap

- Everything is `Annotated[..., rule]` with a `*Field` suffix —
  self-describing, no repeated `Field(...)` in the schema.
- Integers: `PositiveIntField`, `NonNegativeIntField`, `CentsField`, `PortField`.
- Floats: `PositiveFloatField`, `NonNegativeFloatField`, `PercentField`,
  `RatioField`, `LatitudeField`, `LongitudeField`.
- Decimal: `PriceField` (2 places, `>= 0`).
- Strings: `NonEmptyStrField`, `SlugField`, `HexColorField`, `RawTextField` (keeps it
  as sent), `OptionalTextField` and `CollapsedStrField` (text from a form).
- BR: `CPFField`, `CNPJField`, `CPFOrCNPJField`, `PhoneBRField`, `CEPField`, `UFField`, `CityNameField` (see [Brazilian helpers](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/br-helpers.md)).
- Pix: `PixKeyField` (CPF/CNPJ/email/phone/random) + `detect_pix_key_type` / `is_valid_pix_key`.
- Money: prefer `CentsField` (integer) to store; `PriceField` on the decimal contract.
- Compose your own with `Annotated[type, Field(...)]` for domain rules.

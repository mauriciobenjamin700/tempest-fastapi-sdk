"""Tests for the generic validated Pydantic field types."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

import pytest
from fastapi import FastAPI, Form, Query
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field, ValidationError

from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.core import LocaleEnum
from tempest_fastapi_sdk.utils import (
    CentsField,
    CollapsedStrField,
    DecimalPercentField,
    DecimalRatioField,
    HexColorField,
    LatitudeField,
    LocaleField,
    LongitudeField,
    NonEmptyStrField,
    NonNegativeFloatField,
    NonNegativeIntField,
    OptionalTextField,
    PercentField,
    PortField,
    PositiveFloatField,
    PositiveIntField,
    PriceField,
    RatioField,
    SignedDecimalRatioField,
    SlugField,
)


class IntModel(BaseModel):
    positive: PositiveIntField = 1
    non_negative: NonNegativeIntField = 0
    cents: CentsField = 0
    port: PortField = 8000


class FloatModel(BaseModel):
    positive: PositiveFloatField = 1.0
    non_negative: NonNegativeFloatField = 0.0
    percent: PercentField = 0.0
    ratio: RatioField = 0.0
    lat: LatitudeField = 0.0
    lon: LongitudeField = 0.0


class StrModel(BaseModel):
    name: NonEmptyStrField = "x"
    slug: SlugField = "ok"
    color: HexColorField = "#fff"


class LocaleModel(BaseModel):
    locale: LocaleField | None = None


class TestIntegerFields:
    def test_accepts_valid(self) -> None:
        m = IntModel(positive=3, non_negative=0, cents=1599, port=443)
        assert (m.positive, m.cents, m.port) == (3, 1599, 443)

    @pytest.mark.parametrize("value", [0, -1])
    def test_positive_int_rejects_non_positive(self, value: int) -> None:
        with pytest.raises(ValidationError):
            IntModel(positive=value)

    def test_non_negative_int_rejects_negative(self) -> None:
        with pytest.raises(ValidationError):
            IntModel(non_negative=-1)

    def test_cents_rejects_negative(self) -> None:
        with pytest.raises(ValidationError):
            IntModel(cents=-1)

    @pytest.mark.parametrize("value", [0, 65536])
    def test_port_range(self, value: int) -> None:
        with pytest.raises(ValidationError):
            IntModel(port=value)


class TestFloatFields:
    def test_percent_bounds(self) -> None:
        assert FloatModel(percent=100.0).percent == 100.0
        with pytest.raises(ValidationError):
            FloatModel(percent=100.1)
        with pytest.raises(ValidationError):
            FloatModel(percent=-0.1)

    def test_ratio_bounds(self) -> None:
        assert FloatModel(ratio=1.0).ratio == 1.0
        with pytest.raises(ValidationError):
            FloatModel(ratio=1.1)

    def test_latitude_bounds(self) -> None:
        assert FloatModel(lat=-90.0).lat == -90.0
        with pytest.raises(ValidationError):
            FloatModel(lat=90.1)

    def test_longitude_bounds(self) -> None:
        assert FloatModel(lon=180.0).lon == 180.0
        with pytest.raises(ValidationError):
            FloatModel(lon=-180.1)

    def test_positive_float_rejects_zero(self) -> None:
        with pytest.raises(ValidationError):
            FloatModel(positive=0.0)


class TestPriceField:
    class PriceModel(BaseModel):
        amount: PriceField

    def test_accepts_two_places(self) -> None:
        assert self.PriceModel(amount="9.99").amount == Decimal("9.99")

    def test_rejects_negative(self) -> None:
        with pytest.raises(ValidationError):
            self.PriceModel(amount="-1.00")

    def test_rejects_more_than_two_places(self) -> None:
        with pytest.raises(ValidationError):
            self.PriceModel(amount="1.999")


class TestStringFields:
    def test_non_empty_strips_and_requires_content(self) -> None:
        assert StrModel(name="  hi ").name == "hi"
        with pytest.raises(ValidationError):
            StrModel(name="   ")

    @pytest.mark.parametrize("value", ["my-post-1", "abc", "a1-b2-c3"])
    def test_slug_accepts_valid(self, value: str) -> None:
        assert StrModel(slug=value).slug == value

    @pytest.mark.parametrize("value", ["Bad Slug", "UPPER", "trailing-", "-lead"])
    def test_slug_rejects_invalid(self, value: str) -> None:
        with pytest.raises(ValidationError):
            StrModel(slug=value)

    @pytest.mark.parametrize("value", ["#fff", "#FFFFFF", "#abc123"])
    def test_hex_color_accepts_valid(self, value: str) -> None:
        assert StrModel(color=value).color == value

    @pytest.mark.parametrize("value", ["fff", "#ff", "#gggggg", "#12345"])
    def test_hex_color_rejects_invalid(self, value: str) -> None:
        with pytest.raises(ValidationError):
            StrModel(color=value)


class TestLocaleField:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("pt-BR", LocaleEnum.PT_BR),
            ("pt_BR", LocaleEnum.PT_BR),
            ("PT-BR", LocaleEnum.PT_BR),
            ("pt", LocaleEnum.PT_BR),
            ("en", LocaleEnum.EN_US),
            (LocaleEnum.EN_US, LocaleEnum.EN_US),
        ],
    )
    def test_normalizes_loose_input(self, value: object, expected: LocaleEnum) -> None:
        assert LocaleModel(locale=value).locale is expected

    def test_yields_locale_member(self) -> None:
        assert isinstance(LocaleModel(locale="pt-BR").locale, LocaleEnum)

    def test_none_is_allowed(self) -> None:
        assert LocaleModel(locale=None).locale is None

    @pytest.mark.parametrize("value", ["xx-YY", "klingon", ""])
    def test_rejects_unknown(self, value: str) -> None:
        with pytest.raises(ValidationError):
            LocaleModel(locale=value)


class DecimalRatioModel(BaseModel):
    ratio: DecimalRatioField
    percent: DecimalPercentField
    signed: SignedDecimalRatioField


class TestDecimalRatioFields:
    def test_accepts_bounds(self) -> None:
        model = DecimalRatioModel(
            ratio=Decimal("1"),
            percent=Decimal("100"),
            signed=Decimal("1"),
        )
        assert model.ratio == Decimal("1")

    def test_values_stay_decimal(self) -> None:
        """The whole point: a float here poisons every product downstream."""
        model = DecimalRatioModel(
            ratio=Decimal("0.28"),
            percent=Decimal("28"),
            signed=Decimal("-0.01"),
        )
        assert isinstance(model.ratio, Decimal)
        assert model.ratio * Decimal("484365.84") == Decimal("135622.4352")

    @pytest.mark.parametrize("value", [Decimal("1.01"), Decimal("-0.01")])
    def test_ratio_rejects_out_of_range(self, value: Decimal) -> None:
        with pytest.raises(ValidationError):
            DecimalRatioModel(
                ratio=value,
                percent=Decimal("0"),
                signed=Decimal("0"),
            )

    def test_percent_rejects_above_hundred(self) -> None:
        with pytest.raises(ValidationError):
            DecimalRatioModel(
                ratio=Decimal("0"),
                percent=Decimal("100.01"),
                signed=Decimal("0"),
            )

    def test_signed_allows_negative_but_caps_at_one(self) -> None:
        assert DecimalRatioModel(
            ratio=Decimal("0"),
            percent=Decimal("0"),
            signed=Decimal("-3.5"),
        ).signed == Decimal("-3.5")
        with pytest.raises(ValidationError):
            DecimalRatioModel(
                ratio=Decimal("0"),
                percent=Decimal("0"),
                signed=Decimal("1.5"),
            )


class TestRawTextField:
    """Content fields keep whitespace that ``BaseSchema`` would strip (#718).

    ``str_strip_whitespace=True`` turned a streaming delta ``" mundo"`` into
    ``"mundo"``, so the text a model received differed from what was sent.
    """

    def test_construction_keeps_surrounding_whitespace(self) -> None:
        from tempest_fastapi_sdk import BaseSchema
        from tempest_fastapi_sdk.utils import RawTextField

        class ChunkSchema(BaseSchema):
            name: str
            delta: RawTextField

        chunk = ChunkSchema(name="  Ana ", delta=" mundo\n")

        assert chunk.delta == " mundo\n"
        assert chunk.name == "Ana"

    def test_assignment_keeps_surrounding_whitespace(self) -> None:
        from tempest_fastapi_sdk import BaseSchema
        from tempest_fastapi_sdk.utils import RawTextField

        class ChunkSchema(BaseSchema):
            delta: RawTextField

        chunk = ChunkSchema(delta="x")
        chunk.delta = "  y "

        assert chunk.delta == "  y "

    def test_is_exported_from_utils(self) -> None:
        import tempest_fastapi_sdk
        from tempest_fastapi_sdk.utils import RawTextField

        assert tempest_fastapi_sdk.utils.RawTextField is RawTextField
        assert "RawTextField" in tempest_fastapi_sdk.utils.__all__


class AnimalSchema(BaseSchema):
    """What someone types in a form: an identifier and an optional name."""

    tag: CollapsedStrField = Field(min_length=1)
    nickname: OptionalTextField = Field(default=None, min_length=2, max_length=10)


class AnimalFilterSchema(BaseSchema):
    """A query filter with a length limit."""

    nickname: OptionalTextField = Field(default=None, max_length=10)


class TestTextTypedInAForm:
    """``OptionalTextField`` and ``CollapsedStrField`` under ``BaseSchema``."""

    @pytest.mark.parametrize("blank", ["", "   ", "\t\n", None])
    def test_blank_optional_text_is_none(self, blank: str | None) -> None:
        assert AnimalSchema(tag="A 12", nickname=blank).nickname is None

    @pytest.mark.parametrize("typed", ["A 12", " A   12 ", "A\t12", "A\u00a012"])
    def test_the_same_identifier_is_one_key(self, typed: str) -> None:
        assert AnimalSchema(tag=typed).tag == "A 12"

    def test_assignment_normalizes_too(self) -> None:
        animal = AnimalSchema(tag="A 12", nickname="Mimosa")
        animal.nickname = "   "
        animal.tag = "  B   7 "

        assert (animal.tag, animal.nickname) == ("B 7", None)

    def test_the_limits_measure_the_normalized_text(self) -> None:
        with pytest.raises(ValidationError) as excinfo:
            AnimalSchema(tag="   ", nickname=" a ")

        assert [(e["loc"], e["type"]) for e in excinfo.value.errors()] == [
            (("tag",), "string_too_short"),
            (("nickname",), "string_too_short"),
        ]
        assert AnimalSchema(tag="x", nickname="  MimosaMimo  ").nickname == "MimosaMimo"

    @pytest.mark.parametrize("value", [7, ["A"], None])
    def test_a_value_that_is_not_text_is_refused(self, value: object) -> None:
        with pytest.raises(ValidationError):
            AnimalSchema.model_validate({"tag": value})


class TestTextFieldsInARoute:
    """The same types in a form body and in a query schema."""

    @staticmethod
    def _client() -> TestClient:
        """Build an app with one form route and one query route.

        Returns:
            TestClient: The client; a server error comes back as ``500``.
        """
        app = FastAPI()

        @app.post("/animals")
        async def create(payload: Annotated[AnimalSchema, Form()]) -> AnimalSchema:
            """Echo the parsed form."""
            return payload

        @app.get("/animals")
        async def search(
            filters: Annotated[AnimalFilterSchema, Query()],
        ) -> AnimalFilterSchema:
            """Echo the parsed query."""
            return filters

        return TestClient(app, raise_server_exceptions=False)

    def test_an_untouched_form_field_is_null(self) -> None:
        response = self._client().post(
            "/animals", data={"tag": " A   12 ", "nickname": ""}
        )

        assert response.status_code == 200
        assert response.json() == {"tag": "A 12", "nickname": None}

    @pytest.mark.parametrize("query", ["", "?nickname=", "?nickname=%20%20"])
    def test_a_blank_filter_is_null_with_a_limit_in_the_schema(
        self, query: str
    ) -> None:
        response = self._client().get(f"/animals{query}")

        assert (response.status_code, response.json()) == (200, {"nickname": None})

    def test_the_limit_in_the_schema_answers_422(self) -> None:
        response = self._client().get("/animals?nickname=MimosaMimosa")

        assert response.status_code == 422

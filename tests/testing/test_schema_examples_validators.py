"""Examples of fields whose value is rewritten before, or beside, its type.

The two checks of ``lint-schemas`` read the field the way the service does:
with the model's config, as the JSON a client sends, and without calling
wrong what a validator of the project turns into the right type. None of them
may end in a traceback because of what a validator raises.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from types import ModuleType
from typing import Annotated, Any
from uuid import UUID

import pytest
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Json,
    PlainValidator,
    WrapValidator,
    create_model,
    field_validator,
    model_validator,
)

from tempest_fastapi_sdk.schemas import BaseSchema
from tempest_fastapi_sdk.testing import (
    schema_example_findings,
    schema_metadata_findings,
)


def exporting(schema: type[BaseModel]) -> ModuleType:
    """Build a module that exports one schema.

    Args:
        schema (type[BaseModel]): The schema.

    Returns:
        ModuleType: The module.
    """
    module = ModuleType("demo.schemas")
    setattr(module, schema.__name__, schema)
    module.__all__ = [schema.__name__]
    return module


def with_field(
    annotation: Any, example: object, config: ConfigDict | None = None, **options: Any
) -> ModuleType:
    """Build a module whose schema has one documented field.

    Args:
        annotation (Any): The field's type.
        example (object): Its example.
        config (ConfigDict | None): The model's config.
        **options (Any): Passed to ``Field``.

    Returns:
        ModuleType: The module, exporting ``DemoSchema`` with ``value``.
    """
    field = Field(title="T", description="D", examples=[example], **options)
    schema: type[BaseModel] = create_model(
        "DemoSchema", __config__=config, value=(annotation, field)
    )
    return exporting(schema)


def problems(module: ModuleType) -> list[str]:
    """Run both checks.

    Args:
        module (ModuleType): The module.

    Returns:
        list[str]: The rendered findings of the error and of the warning.
    """
    return [
        *(item.render() for item in schema_metadata_findings(module)),
        *(item.render() for item in schema_example_findings(module)),
    ]


def split(value: object) -> object:
    """Read a comma-separated text as a list.

    Args:
        value (object): The input.

    Returns:
        object: The parts, or the input when it is not a text.
    """
    return value.split(",") if isinstance(value, str) else value


def reach(value: Any) -> Any:
    """Read an attribute the documented value does not have.

    Args:
        value (Any): The input.

    Returns:
        Any: Never, for a plain JSON value.
    """
    return value.missing


class TestListWrittenAsText:
    """A field whose type is a list and whose payload is a text."""

    @pytest.mark.parametrize(
        ("annotation", "example"),
        [
            (Json[list[int]], "[1, 2]"),
            (Json[list[int]] | None, "[1, 2]"),
            (Annotated[list[str], BeforeValidator(split)], "a,b"),
            (Annotated[list[str], BeforeValidator(split)] | None, "a,b"),
            (Annotated[list[str], PlainValidator(split)], "a,b"),
            (Annotated[list[str], WrapValidator(lambda v, run: run(split(v)))], "a,b"),
        ],
    )
    def test_the_type_itself_accepts_it(self, annotation: Any, example: str) -> None:
        """``examples=["a,b"]`` is what the client sends."""
        assert problems(with_field(annotation, example)) == []

    @pytest.mark.parametrize("mode", ["before", "plain"])
    def test_a_validator_of_the_class_accepts_it(self, mode: Any) -> None:
        """The same, with ``@field_validator``."""

        class IdsSchema(BaseSchema):
            """Takes ids separated by commas."""

            ids: list[UUID] = Field(
                title="T",
                description="D",
                examples=["8f14e45f-ceea-467f-a0e6-7f0d1b2c3d4e"],
            )

            @field_validator("ids", mode=mode)
            @classmethod
            def parse(cls, value: object) -> object:
                """Split the text.

                Args:
                    value (object): The input.

                Returns:
                    object: The ids.
                """
                return split(value)

        assert problems(exporting(IdsSchema)) == []

    def test_a_wrap_validator_of_the_class_accepts_it(self) -> None:
        """The same, with the validator that also receives the next step."""

        class TagsSchema(BaseSchema):
            """Takes tags separated by commas."""

            tags: list[str] = Field(title="T", description="D", examples=["a,b"])

            @field_validator("tags", mode="wrap")
            @classmethod
            def parse(cls, value: object, run: Any) -> object:
                """Split the text, then validate the tags.

                Args:
                    value (object): The input.
                    run (Any): The validation of the type.

                Returns:
                    object: The tags.
                """
                return run(split(value))

        assert problems(exporting(TagsSchema)) == []

    def test_a_validator_of_the_whole_payload_accepts_it(self) -> None:
        """``@model_validator(mode="before")`` may rewrite any field."""

        class TagsSchema(BaseSchema):
            """Takes tags separated by commas."""

            tags: list[str] = Field(title="T", description="D", examples=["a,b"])

            @model_validator(mode="before")
            @classmethod
            def parse(cls, data: Any) -> Any:
                """Split the tags.

                Args:
                    data (Any): The payload.

                Returns:
                    Any: The payload, with a list of tags.
                """
                return {**data, "tags": split(data["tags"])}

        assert problems(exporting(TagsSchema)) == []

    @pytest.mark.parametrize(
        "annotation",
        [
            list[str],
            Annotated[list[str], AfterValidator(sorted)],
            Annotated[list[int], BeforeValidator(lambda value: value)],
        ],
    )
    def test_a_loose_item_is_still_reported(self, annotation: Any) -> None:
        """No validator, one that runs later, and one that does not split."""
        (found,) = problems(with_field(annotation, "a"))

        assert "a list field takes a list of lists: examples=[['a']]" in found


class TestModelConfig:
    """The type is read with the config of the model it belongs to."""

    def test_a_pattern_only_the_python_engine_reads(self) -> None:
        """A lookahead does not compile in the default engine."""
        config = ConfigDict(regex_engine="python-re")
        pattern = r"^(?=.*\d)(?=.*[A-Z]).{8,}$"

        assert problems(with_field(str, "Abc123!x", config, pattern=pattern)) == []
        (found,) = problems(with_field(str, "abc", config, pattern=pattern))
        assert "String should match pattern" in found

    def test_the_text_is_stripped_before_its_length(self) -> None:
        """``str_strip_whitespace`` counts, as it does in the request."""
        config = ConfigDict(str_strip_whitespace=True)

        assert problems(with_field(str, " ab ", config, max_length=2)) == []

    def test_a_nested_schema_brings_its_own(self) -> None:
        """Pydantic takes no outer config for a type that has one."""

        class ItemSchema(BaseSchema):
            """An order line."""

            name: str = Field(title="N", description="N.", examples=["Mug"])

        config = ConfigDict(str_strip_whitespace=True)

        assert problems(with_field(ItemSchema, {"name": "Mug"}, config)) == []
        (found,) = problems(with_field(ItemSchema, {"nome": "Mug"}, config))
        assert "name: Field required" in found


class TestStrict:
    """``strict=True`` refuses a text in Python and accepts it in JSON."""

    @pytest.mark.parametrize(
        ("annotation", "example"),
        [
            (datetime, "2026-01-01T00:00:00Z"),
            (Decimal, "10.50"),
            (UUID, "8f14e45f-ceea-467f-a0e6-7f0d1b2c3d4e"),
            (set[str], ["a"]),
            (datetime, datetime(2026, 1, 1)),
        ],
    )
    @pytest.mark.parametrize("whole_model", [True, False])
    def test_what_the_request_accepts_passes(
        self, annotation: Any, example: object, whole_model: bool
    ) -> None:
        """In the field and in the model's config."""
        if whole_model:
            module = with_field(annotation, example, ConfigDict(strict=True))
        else:
            module = with_field(annotation, example, strict=True)

        assert problems(module) == []

    def test_what_the_request_refuses_is_reported(self) -> None:
        """A number written as text, with the error the client would get."""
        (found,) = problems(with_field(int, "1", strict=True))

        assert "SCH001 (warning) example '1'" in found
        assert "Input should be a valid integer" in found


class TestValidatorThatRaises:
    """What a validator raises besides a refusal says nothing on the example."""

    @pytest.mark.parametrize("marker", [BeforeValidator, AfterValidator])
    @pytest.mark.parametrize(
        ("annotation", "example"), [(int, 1), (list[int], [1]), (list[int], "1,2")]
    )
    def test_the_check_goes_on(
        self, marker: Any, annotation: Any, example: object
    ) -> None:
        """``AttributeError`` used to end the command in a traceback."""
        module = with_field(Annotated[annotation, marker(reach)], example)
        found = problems(module)

        assert not any("SCH001" in line for line in found)

    def test_a_validator_of_a_nested_schema(self) -> None:
        """The nested schema runs its own validators on the example."""

        class InnerSchema(BaseSchema):
            """Reads an attribute the payload does not have."""

            name: str = Field(title="N", description="N.", examples=["Mug"])

            @model_validator(mode="before")
            @classmethod
            def parse(cls, data: Any) -> Any:
                """Read the payload.

                Args:
                    data (Any): The payload.

                Returns:
                    Any: Never, for a mapping.
                """
                return data.missing

        assert problems(with_field(InnerSchema, {"name": "Mug"})) == []

    def test_a_refusal_is_still_reported(self) -> None:
        """``ValueError`` is how a validator refuses a value."""

        def refuse(value: int) -> int:
            """Refuse the value.

            Args:
                value (int): The input.

            Returns:
                int: Never.

            Raises:
                ValueError: Always.
            """
            raise ValueError("too old")

        (found,) = problems(with_field(Annotated[int, AfterValidator(refuse)], 1))

        assert "Value error, too old" in found

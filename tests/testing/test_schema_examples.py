"""The shape and the validity of ``examples`` in ``lint-schemas`` (#1197).

``examples`` is a list of whole values, so ``tags: list[str]`` with
``examples=["a", "b"]`` documents a string where the payload takes an array,
and a client that copies it gets a 422. The shape is an error of the existing
finding; validating each example against its type is a separate warning.
"""

from __future__ import annotations

import importlib
import io
import pkgutil
import sys
from collections.abc import Iterator, Sequence
from enum import Enum
from pathlib import Path
from types import ModuleType
from typing import Annotated, Any, Optional
from uuid import UUID

import pytest
from fastapi import UploadFile
from pydantic import BaseModel, Field, create_model, field_validator

import tempest_fastapi_sdk
from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.cli.schema_lint import run_lint_schemas
from tempest_fastapi_sdk.schemas import BasePaginationSchema
from tempest_fastapi_sdk.testing import (
    SchemaMetadataFinding,
    assert_schema_metadata,
    schema_example_findings,
    schema_metadata_findings,
)


class ItemSchema(BaseSchema):
    """An order line."""

    name: str = Field(title="Name", description="Item name.", examples=["Mug"])


class StateEnum(Enum):
    """States of an order."""

    OPEN = "open"
    PAID = "paid"


def exporting(*schemas: type[BaseModel]) -> ModuleType:
    """Build a module exporting the given schemas.

    Args:
        *schemas (type[BaseModel]): The schemas in ``__all__``.

    Returns:
        ModuleType: The module.
    """
    module = ModuleType("demo.schemas")
    for schema in schemas:
        setattr(module, schema.__name__, schema)
    module.__all__ = [schema.__name__ for schema in schemas]
    return module


def one_field(annotation: Any, examples: list[object], **constraints: Any) -> Any:
    """Build a module with one documented field.

    Args:
        annotation (Any): The field's type.
        examples (list[object]): Its examples.
        **constraints (Any): Passed to ``Field``.

    Returns:
        Any: The module, exporting ``DemoSchema`` with a ``value`` field.
    """
    field = Field(title="T", description="D", examples=examples, **constraints)
    schema: Any = create_model(
        "DemoSchema", __base__=BaseSchema, value=(annotation, field)
    )
    return exporting(schema)


class TestListShape:
    """A list field documents lists."""

    @pytest.mark.parametrize(
        ("annotation", "examples", "expected"),
        [
            (list[str], ["a", "b"], "examples=[['a', 'b']]"),
            (
                list[ItemSchema],
                [{"name": "Mug"}],
                "examples=[[{'name': 'Mug'}]]",
            ),
            (list[str] | None, ["a"], "examples=[['a']]"),
            (Optional[list[str]], ["a"], "examples=[['a']]"),  # noqa: UP045
            (Annotated[list[int], "x"] | None, [1, None], "examples=[[1], None]"),
            (list[str], [["a"], "b"], "examples=[['b'], ['a']]"),
            (list[str], [None], "examples=[[None]]"),
            (set[int], [1], "examples=[[1]]"),
            (tuple[float, float], [1.5, 2.5], "examples=[[1.5, 2.5]]"),
            (Sequence[str], ["a"], "examples=[['a']]"),
            (list[str] | tuple[int, ...], ["a"], "examples=[['a']]"),
        ],
    )
    def test_loose_items_are_reported(
        self, annotation: Any, examples: list[object], expected: str
    ) -> None:
        """The finding shows the form that documents a list."""
        (finding,) = schema_metadata_findings(one_field(annotation, examples))

        assert finding.missing == ()
        assert finding.expected_examples == expected
        assert finding.render() == (
            f"{finding.schema}.value: a list field takes a list of lists: {expected}"
        )

    @pytest.mark.parametrize(
        ("annotation", "examples"),
        [
            (list[str], [["a", "b"]]),
            (list[str], [[]]),
            (list[ItemSchema], [[{"name": "Mug"}]]),
            (list[str] | None, [["a"], None]),
            (str, ["a", "b"]),
            (list[str] | str, ["a"]),
            (dict[str, list[str]], [{"a": ["b"]}]),
            (Any, ["a"]),
        ],
    )
    def test_right_examples_and_other_types_pass(
        self, annotation: Any, examples: list[object]
    ) -> None:
        """Whole lists, an accepted ``None``, and what is not only a list."""
        assert schema_metadata_findings(one_field(annotation, examples)) == []

    def test_it_fails_the_assertion_next_to_missing_metadata(self) -> None:
        """One line per field, with everything that is wrong with it."""

        class TagsSchema(BaseSchema):
            """A list field without a title."""

            tags: list[str] = Field(description="Tags.", examples=["a"])

        with pytest.raises(AssertionError) as caught:
            assert_schema_metadata(exporting(TagsSchema))

        assert (
            "TagsSchema.tags: missing title; a list field takes a list of lists: "
            "examples=[['a']]"
        ) in str(caught.value)

    def test_the_finding_keeps_its_old_signature(self) -> None:
        """A project that builds or compares findings sees no change."""
        finding = SchemaMetadataFinding(schema="m.S", field="f", missing=("title",))

        assert finding.expected_examples is None
        assert finding.render() == "m.S.f: missing title"


class TestExampleValidity:
    """``SCH001``: the field refuses its own example."""

    @pytest.mark.parametrize(
        ("annotation", "example", "constraints", "error"),
        [
            (StateEnum, "opne", {}, "Input should be 'open' or 'paid'"),
            (str, "PIX", {"max_length": 2}, "at most 2 characters"),
            (UUID, "0b9e...", {}, "valid UUID"),
            (list[int], ["x"], {}, "0: Input should be a valid integer"),
            (ItemSchema, {"nome": "Mug"}, {}, "name: Field required"),
        ],
    )
    def test_a_refused_example_is_reported(
        self,
        annotation: Any,
        example: object,
        constraints: dict[str, Any],
        error: str,
    ) -> None:
        """Type and ``Field`` constraints both count."""
        module = one_field(annotation, [example], **constraints)

        (finding,) = schema_example_findings(module)

        assert error in finding.error
        assert "SCH001 (warning)" in finding.render()
        assert repr(example) in finding.render()
        assert_schema_metadata(module)

    @pytest.mark.parametrize(
        ("annotation", "example"),
        [
            (StateEnum, "open"),
            (StateEnum, StateEnum.OPEN),
            (UUID, "123e4567-e89b-12d3-a456-426614174000"),
            (list[UploadFile], ["photo.jpg"]),
            (UploadFile | None, "photo.jpg"),
        ],
    )
    def test_what_json_can_express_passes(
        self, annotation: Any, example: object
    ) -> None:
        """A file has no JSON value, so any example of one is accepted."""
        module = one_field(annotation, [example])
        findings = schema_example_findings(module)

        assert findings == []

    def test_a_loose_item_is_reported_once(self) -> None:
        """The shape finding already says it; the warning does not repeat it."""
        assert schema_example_findings(one_field(list[str], ["a"])) == []

    def test_a_validator_that_runs_before_the_type_is_trusted(self) -> None:
        """``"R$ 10,00"`` is a good example of a field that parses it."""

        class PriceSchema(BaseSchema):
            """Takes the price as the user typed it."""

            cents: int = Field(title="C", description="C.", examples=["R$ 10,00"])

            @field_validator("cents", mode="before")
            @classmethod
            def parse(cls, value: object) -> object:
                """Read the digits.

                Args:
                    value (object): The input.

                Returns:
                    object: The cents.
                """
                return "".join(char for char in str(value) if char.isdigit())

        assert schema_example_findings(exporting(PriceSchema)) == []

    def test_the_example_of_a_generic_base_is_not_the_projects(self) -> None:
        """``items`` of the SDK page is documented before it has a type."""
        page = BasePaginationSchema[ItemSchema]

        assert schema_example_findings(exporting(page)) == []


class TestCommandOutput:
    """``tempest lint-schemas`` prints the warning and still passes."""

    @pytest.fixture
    def project(self, tmp_path: Path) -> Iterator[Path]:
        """A project whose only problem is a refused example.

        Args:
            tmp_path (Path): The project root.

        Yields:
            Path: The project root.
        """
        package = tmp_path / "src" / "schemas"
        package.mkdir(parents=True)
        (tmp_path / "src" / "__init__.py").touch()
        (package / "__init__.py").write_text(
            "from pydantic import Field\n"
            "from tempest_fastapi_sdk import BaseSchema\n\n\n"
            "class PlanSchema(BaseSchema):\n"
            "    code: str = Field(\n"
            "        title='C', description='C.', examples=['PIX'], max_length=2\n"
            "    )\n\n\n"
            "__all__ = ['PlanSchema']\n",
            encoding="utf-8",
        )
        yield tmp_path
        for name in [key for key in sys.modules if key.split(".")[0] == "src"]:
            del sys.modules[name]

    def test_a_warning_does_not_change_the_exit_code(self, project: Path) -> None:
        """Exit ``0``, with the refused example on the report."""
        stream = io.StringIO()

        code = run_lint_schemas(root=str(project), stream=stream)

        assert code == 0
        assert stream.getvalue().splitlines() == [
            "src.schemas.PlanSchema.code: SCH001 (warning) example 'PIX' does not "
            "validate: String should have at most 2 characters",
            "1 example(s) refused by their field (warning).",
            "Schema metadata: src.schemas is fully documented.",
        ]


def test_the_sdk_schemas_document_lists_as_lists() -> None:
    """Every schema class the package defines passes the shape rule.

    The modules that need an extra to import are the ones the suite has
    installed; a class is found by walking the subclasses of ``BaseModel``.
    """
    for module in pkgutil.walk_packages(
        tempest_fastapi_sdk.__path__, "tempest_fastapi_sdk."
    ):
        if module.name.rsplit(".", 1)[-1] in {"schemas", "router"}:
            importlib.import_module(module.name)
    found: set[type[BaseModel]] = set()
    pending: list[type[BaseModel]] = [BaseModel]
    while pending:
        for child in pending.pop().__subclasses__():
            if child not in found:
                found.add(child)
                pending.append(child)
    own = [item for item in found if item.__module__.startswith("tempest_fastapi_sdk.")]
    module = ModuleType("sdk")
    for position, schema in enumerate(own):
        setattr(module, f"schema_{position}", schema)

    loose = [
        finding.render()
        for finding in schema_metadata_findings(module)
        if finding.expected_examples is not None
    ]

    assert len(own) > 100
    assert loose == []

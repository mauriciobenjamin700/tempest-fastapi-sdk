"""Check that every exported schema field documents itself.

The OpenAPI document is what a client reads, and a field without a
``title``, a ``description`` and an ``examples`` list reaches it as a bare
name and type. In the transport service that #616 measured, 370 fields
were exported that way. Prose in the project's ``CLAUDE.md`` did not keep
them documented; a test does::

    import src.schemas
    from tempest_fastapi_sdk.testing import assert_schema_metadata


    def test_exported_schemas_carry_metadata() -> None:
        assert_schema_metadata(src.schemas)

A **leaf** field (a value: ``str``, ``int``, an enum, ``list[str]``) needs
all three. A field whose type holds another schema (``AddressSchema``,
``list[ItemSchema]``, ``ItemSchema | None``) needs only ``title`` and
``description``: its examples are the nested schema's own.

``examples`` is a list of **whole values**, so a field that holds a list
needs a list of lists: ``examples=[["a", "b"]]``. ``examples=["a", "b"]``
documents a string where the payload takes an array, and a client that copies
it gets a 422. That shape is reported with the missing metadata, unless the
field takes the loose value: ``Json[list[int]]``, or a validator that splits a
text before the type reads it.

:func:`schema_example_findings` goes further and validates every example
against its field's type. It is a separate check, reported as a warning by
``tempest lint-schemas`` and never by :func:`assert_schema_metadata`, because
it can refuse an example a project shipped for years.

Each field is reported once, on the class that declares it, however many
exported schemas inherit it — a base the module does not export is still
checked through its subclasses. The check imports nothing itself: it
reads the module object it is given, so the project decides how ``src``
gets on the path.
"""

from __future__ import annotations

import collections.abc
import inspect
import types
import typing
from collections.abc import Iterator
from dataclasses import dataclass
from types import ModuleType
from typing import Annotated, Any, TypeVar

from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic.errors import PydanticUndefinedAnnotation, PydanticUserError
from pydantic.fields import FieldInfo
from pydantic_core import PydanticSerializationError, SchemaError, to_json
from starlette.datastructures import UploadFile

LEAF_METADATA: tuple[str, ...] = ("title", "description", "examples")
"""What a field holding a plain value must declare."""

NESTED_METADATA: tuple[str, ...] = ("title", "description")
"""What a field holding another schema must declare."""

EXAMPLE_TYPE_CODE: str = "SCH001"
"""Code of a :class:`SchemaExampleFinding`: an example its field refuses."""

_ARRAY_TYPES: tuple[type, ...] = (
    list,
    tuple,
    set,
    frozenset,
    collections.abc.Sequence,
    collections.abc.Set,
)
"""Origins that reach the OpenAPI document as an array."""

_UNION_ORIGINS: tuple[object, ...] = (typing.Union, types.UnionType)
"""``X | Y`` and ``Union[X, Y]`` have different origins."""


@dataclass(frozen=True)
class SchemaMetadataFinding:
    """One field that is missing part of its documentation.

    Attributes:
        schema (str): ``module.ClassName`` of the class declaring the
            field.
        field (str): The field name.
        missing (tuple[str, ...]): The metadata it lacks, in
            :data:`LEAF_METADATA` order.
        expected_examples (str | None): For a list field whose examples are
            loose items, the ``examples=...`` that documents a list. ``None``
            when their shape is right.
    """

    schema: str
    field: str
    missing: tuple[str, ...]
    expected_examples: str | None = None

    def render(self) -> str:
        """Format the finding as ``module.Class.field: missing a, b``.

        Returns:
            str: The one-line report. A list field with loose examples reads
            ``module.Class.field: a list field takes a list of lists: ...``.
        """
        problems: list[str] = []
        if self.missing:
            problems.append(f"missing {', '.join(self.missing)}")
        if self.expected_examples is not None:
            problems.append(
                f"a list field takes a list of lists: {self.expected_examples}"
            )
        return f"{self.schema}.{self.field}: {'; '.join(problems)}"


@dataclass(frozen=True)
class SchemaExampleFinding:
    """One example that its own field would refuse.

    Attributes:
        schema (str): ``module.ClassName`` of the class declaring the field.
        field (str): The field name.
        example (str): The example, as ``repr``.
        error (str): What the validation said about it.
    """

    schema: str
    field: str
    example: str
    error: str

    def render(self) -> str:
        """Format the finding as one line, with its code.

        Returns:
            str: ``module.Class.field: SCH001 (warning) example ... : error``.
        """
        return (
            f"{self.schema}.{self.field}: {EXAMPLE_TYPE_CODE} (warning) example "
            f"{self.example} does not validate: {self.error}"
        )


def _exported_schemas(module: ModuleType) -> list[type[BaseModel]]:
    """List the Pydantic models a module exports.

    Args:
        module (ModuleType): A module or package, usually the project's
            ``schemas`` package.

    Returns:
        list[type[BaseModel]]: The classes named in ``__all__`` (every
        public attribute when there is none) that subclass
        :class:`pydantic.BaseModel`, in that order.
    """
    names: list[str] = list(
        getattr(module, "__all__", None)
        or [name for name in vars(module) if not name.startswith("_")]
    )
    schemas: list[type[BaseModel]] = []
    for name in names:
        value = getattr(module, name, None)
        if (
            inspect.isclass(value)
            and issubclass(value, BaseModel)
            and value not in schemas
        ):
            schemas.append(value)
    return schemas


def _holds_schema(annotation: Any) -> bool:
    """Tell whether a field type contains a Pydantic model at any depth.

    Args:
        annotation (Any): The field's annotation (``FieldInfo.annotation``).

    Returns:
        bool: True for ``Schema``, ``list[Schema]``, ``Schema | None``,
        ``dict[str, Schema]`` and the like.
    """
    if inspect.isclass(annotation) and issubclass(annotation, BaseModel):
        return True
    origin = typing.get_origin(annotation)
    if inspect.isclass(origin) and issubclass(origin, BaseModel):
        return True
    return any(_holds_schema(argument) for argument in typing.get_args(annotation))


def _declaring_class(schema: type[BaseModel], field: str) -> type[BaseModel]:
    """Return the class in a schema's MRO whose own body declares a field.

    Args:
        schema (type[BaseModel]): The exported schema.
        field (str): The field name.

    Returns:
        type[BaseModel]: The first class in the MRO whose own annotations
        name the field; ``schema`` itself when none does.
    """
    for klass in schema.__mro__:
        if (
            inspect.isclass(klass)
            and issubclass(klass, BaseModel)
            and field in inspect.get_annotations(klass)
        ):
            return klass
    return schema


def _missing_metadata(info: FieldInfo) -> tuple[str, ...]:
    """List what a field's documentation lacks.

    Args:
        info (FieldInfo): The field.

    Returns:
        tuple[str, ...]: Empty when complete. A blank ``title`` or
        ``description`` and an empty ``examples`` list count as missing.
    """
    required = NESTED_METADATA if _holds_schema(info.annotation) else LEAF_METADATA
    present: dict[str, bool] = {
        "title": bool((info.title or "").strip()),
        "description": bool((info.description or "").strip()),
        "examples": bool(info.examples),
    }
    return tuple(name for name in required if not present[name])


def _alternatives(annotation: Any) -> Iterator[Any]:
    """Yield the members of a union, or the annotation itself.

    Args:
        annotation (Any): A field annotation.

    Yields:
        Any: Each alternative, with ``Annotated`` and nested unions opened.
    """
    origin = typing.get_origin(annotation)
    if origin is Annotated:
        yield from _alternatives(typing.get_args(annotation)[0])
    elif origin in _UNION_ORIGINS:
        for member in typing.get_args(annotation):
            yield from _alternatives(member)
    else:
        yield annotation


def _rewritten(schema: type[BaseModel], name: str) -> bool:
    """Tell whether the class changes a field's value before its type reads it.

    Args:
        schema (type[BaseModel]): The exported schema.
        name (str): The field name.

    Returns:
        bool: True with a ``@field_validator`` of the field that is not
        ``after``, or a ``@model_validator`` that is not, since it receives
        the whole payload.
    """
    decorators = schema.__pydantic_decorators__
    return any(
        decorator.info.mode != "after"
        and {name, "*"}.intersection(decorator.info.fields)
        for decorator in decorators.field_validators.values()
    ) or any(
        decorator.info.mode != "after"
        for decorator in decorators.model_validators.values()
    )


def _adapter(schema: type[BaseModel], info: FieldInfo) -> TypeAdapter[Any] | None:
    """Build what validates a field on its own, as its model does.

    Args:
        schema (type[BaseModel]): The schema, whose config applies: the
            engine that reads ``pattern``, ``strict``, how a text is stripped.
        info (FieldInfo): The field.

    Returns:
        TypeAdapter[Any] | None: The adapter, or ``None`` when Pydantic cannot
        build one for the type alone.
    """
    annotation: Any = (
        Annotated[info.annotation, *info.metadata] if info.metadata else info.annotation
    )
    try:
        return TypeAdapter(annotation, config=schema.model_config)
    except (PydanticUserError, PydanticUndefinedAnnotation, SchemaError) as exc:
        if getattr(exc, "code", None) != "type-adapter-config-unused":
            return None
    try:
        return TypeAdapter(annotation)
    except (PydanticUserError, PydanticUndefinedAnnotation, SchemaError):
        return None


def _refusal(adapter: TypeAdapter[Any], example: object) -> str | None:
    """Validate one example, as the JSON a client sends.

    In Python, ``strict=True`` refuses the text of a date that it accepts in
    JSON. An example JSON refuses is still tried as the Python object it is.

    Args:
        adapter (TypeAdapter[Any]): What :func:`_adapter` built.
        example (object): The example.

    Returns:
        str | None: Why the field refuses it. ``None`` when it does not, and
        when a validator raised something that is not a refusal
        (``AttributeError``), which says nothing about the example.
    """
    refusals: list[ValidationError] = []
    try:
        document = to_json(example)
    except PydanticSerializationError:
        document = None
    try:
        if document is not None:
            try:
                adapter.validate_json(document)
                return None
            except ValidationError as exc:
                refusals.append(exc)
        adapter.validate_python(example)
    except ValidationError as exc:
        refusals.append(exc)
    except Exception:
        return None
    else:
        return None
    first = refusals[0].errors()[0]
    where = ".".join(str(part) for part in first["loc"])
    return f"{where}: {first['msg']}" if where else first["msg"]


def _expected_examples(
    schema: type[BaseModel], name: str, info: FieldInfo
) -> str | None:
    """Give the right ``examples`` for a list field that documents items.

    Args:
        schema (type[BaseModel]): The exported schema.
        name (str): The field name.
        info (FieldInfo): The field.

    Returns:
        str | None: ``examples=[...]`` with the loose items gathered in one
        list, or ``None`` when the field may hold something other than a list,
        when every example already is one (or an accepted ``None``), and when
        the field takes the loose value as it is.
    """
    members = [*_alternatives(info.annotation)]
    values = [member for member in members if member is not types.NoneType]
    arrays = [
        member
        for member in values
        if inspect.isclass(origin := typing.get_origin(member) or member)
        and origin in _ARRAY_TYPES
    ]
    if not values or len(arrays) != len(values):
        return None
    examples = info.examples or []
    loose = [
        example
        for example in examples
        if not isinstance(example, (list, tuple, set, frozenset))
        and not (example is None and types.NoneType in members)
    ]
    if not loose or _rewritten(schema, name):
        return None
    adapter = _adapter(schema, info)
    if adapter is None or any(_refusal(adapter, item) is None for item in loose):
        return None
    kept = [example for example in examples if example not in loose]
    return f"examples={[loose, *kept]!r}"


def _mentions(annotation: Any, kind: type) -> bool:
    """Tell whether a class, or an instance of it, appears in an annotation.

    Args:
        annotation (Any): A field annotation.
        kind (type): The class to look for (``UploadFile``, ``TypeVar``).

    Returns:
        bool: True at any depth.
    """
    if isinstance(annotation, kind):
        return True
    if inspect.isclass(annotation) and issubclass(annotation, kind):
        return True
    return any(_mentions(argument, kind) for argument in typing.get_args(annotation))


def _example_errors(
    owner: type[BaseModel], schema: type[BaseModel], name: str, info: FieldInfo
) -> Iterator[tuple[object, str]]:
    """Validate a field's examples against its type and constraints.

    Left out, because the example is right and the bare type cannot tell: a
    field the class rewrites first (:func:`_rewritten`); an uploaded file,
    which JSON has no value for; and a field a generic base declares as a type
    variable, whose example was written before ``Page[OrderSchema]`` gave it a
    type.

    Args:
        owner (type[BaseModel]): The class that declares the field.
        schema (type[BaseModel]): The exported schema it was found in.
        name (str): The field name.
        info (FieldInfo): The field.

    Yields:
        tuple[object, str]: The example and what the validation said.
    """
    declared = owner.model_fields.get(name, info).annotation
    if (
        not info.examples
        or _rewritten(schema, name)
        or _mentions(declared, UploadFile)
        or _mentions(declared, TypeVar)
    ):
        return
    adapter = _adapter(schema, info)
    if adapter is None:
        return
    for example in info.examples:
        error = _refusal(adapter, example)
        if error is not None:
            yield example, error


def schema_example_findings(module: ModuleType) -> list[SchemaExampleFinding]:
    """Validate every example of every schema a module exports.

    An example is a whole value the client may send, so it has to pass the
    field's own type and constraints: ``examples=["opne"]`` on an enum, or a
    three-letter code on a ``max_length=2``, documents a request that fails.

    Args:
        module (ModuleType): A module or package, usually the project's
            ``schemas`` package.

    Returns:
        list[SchemaExampleFinding]: One finding per refused example, each on
        the class declaring its field, sorted by schema and field. Loose
        items on a list field are left to :func:`schema_metadata_findings`,
        and a field whose type Pydantic cannot validate on its own is
        skipped.
    """
    findings: dict[tuple[str, str, str], SchemaExampleFinding] = {}
    for schema in _exported_schemas(module):
        for name, info in schema.model_fields.items():
            if _expected_examples(schema, name, info) is not None:
                continue
            owner = _declaring_class(schema, name)
            path = f"{owner.__module__}.{owner.__qualname__}"
            for example, error in _example_errors(owner, schema, name, info):
                findings[(path, name, repr(example))] = SchemaExampleFinding(
                    schema=path, field=name, example=repr(example), error=error
                )
    return [findings[key] for key in sorted(findings)]


def schema_metadata_findings(module: ModuleType) -> list[SchemaMetadataFinding]:
    """Check every field of every schema a module exports.

    Args:
        module (ModuleType): A module or package, usually the project's
            ``schemas`` package.

    Returns:
        list[SchemaMetadataFinding]: One finding per field that lacks
        metadata or documents a list with loose items, each on the class
        declaring it, sorted by schema and field. Empty when every field is
        documented.
    """
    findings: dict[tuple[str, str], SchemaMetadataFinding] = {}
    for schema in _exported_schemas(module):
        for name, info in schema.model_fields.items():
            missing = _missing_metadata(info)
            expected = _expected_examples(schema, name, info)
            if not missing and expected is None:
                continue
            owner = _declaring_class(schema, name)
            key = (f"{owner.__module__}.{owner.__qualname__}", name)
            findings[key] = SchemaMetadataFinding(
                schema=key[0],
                field=name,
                missing=missing,
                expected_examples=expected,
            )
    return [findings[key] for key in sorted(findings)]


def assert_schema_metadata(module: ModuleType) -> None:
    """Fail when an exported schema field is not properly documented.

    That is: when it lacks ``title``, ``description`` or ``examples``, or when
    it holds a list and an example is a loose item instead of a list.

    Args:
        module (ModuleType): A module or package, usually the project's
            ``schemas`` package.

    Raises:
        AssertionError: Listing one line per undocumented field.
    """
    findings = schema_metadata_findings(module)
    if findings:
        lines = "\n".join(f"  {finding.render()}" for finding in findings)
        raise AssertionError(
            f"{len(findings)} schema field(s) without title/description/examples, "
            f"or with loose items as the examples of a list, in "
            f"{module.__name__}:\n{lines}"
        )


__all__: list[str] = [
    "EXAMPLE_TYPE_CODE",
    "LEAF_METADATA",
    "NESTED_METADATA",
    "SchemaExampleFinding",
    "SchemaMetadataFinding",
    "assert_schema_metadata",
    "schema_example_findings",
    "schema_metadata_findings",
]

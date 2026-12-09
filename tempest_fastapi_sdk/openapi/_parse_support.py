"""Tables and schema-walking helpers behind the OpenAPI parser."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from tempest_fastapi_sdk.openapi.ir import SchemaIR

_HTTP_METHODS: tuple[str, ...] = (
    "get",
    "post",
    "put",
    "patch",
    "delete",
    "head",
    "options",
    "trace",
)


_PLACEHOLDERS: re.Pattern[str] = re.compile(r"\{([^{}]+)\}")
"""Every ``{name}`` an OpenAPI path template interpolates."""


_COLON_PLACEHOLDERS: re.Pattern[str] = re.compile(r"/:([A-Za-z_]\w*)")
"""A ``/:name`` segment — Express routing syntax, not OpenAPI templating.

OpenAPI interpolates ``{name}``; a path written ``/dispute/:id/evidence``
has no placeholder at all, so the generator emits the colon literally and
the request goes to a URL with ``:id`` in it. It reached production once:
OpenPix published that exact path, and the SDK shipped a method that could
not name the dispute it was uploading evidence for. Whoever writes the
specification is not always careful, so this is noted rather than trusted.
"""


_FORMAT_TYPES: dict[str, str] = {
    "date-time": "datetime",
    "date": "date",
    "time": "time",
    "uuid": "UUID",
    "binary": "bytes",
    "byte": "bytes",
    "email": "EmailStr",
    "uri": "str",
    "url": "str",
    "hostname": "str",
    "ipv4": "str",
    "ipv6": "str",
    "decimal": "Decimal",
}
"""``format`` values mapped to a richer Python type than the base type."""


_PRIMITIVE_TYPES: dict[str, str] = {
    "string": "str",
    "integer": "int",
    "number": "float",
    "boolean": "bool",
}


_STRING_CONSTRAINTS: dict[str, str] = {
    "minLength": "min_length",
    "maxLength": "max_length",
    "pattern": "pattern",
}


_NUMERIC_CONSTRAINTS: dict[str, str] = {
    "minimum": "ge",
    "maximum": "le",
    "exclusiveMinimum": "gt",
    "exclusiveMaximum": "lt",
    "multipleOf": "multiple_of",
}


_ARRAY_CONSTRAINTS: dict[str, str] = {
    "minItems": "min_length",
    "maxItems": "max_length",
}


def _without_prose(node: Any) -> Any:
    """Return ``node`` with documentation-only keys removed, recursively.

    Args:
        node (Any): Any part of a JSON Schema.

    Returns:
        Any: The same structure without ``description`` / ``example`` /
        ``examples`` / ``title``, so two schemas can be compared for shape
        rather than for wording.
    """
    if isinstance(node, dict):
        return {
            key: _without_prose(value)
            for key, value in node.items()
            if key not in _PROSE_KEYS
        }
    if isinstance(node, list):
        return [_without_prose(item) for item in node]
    return node


_PROSE_KEYS: frozenset[str] = frozenset({"description", "example", "examples", "title"})
"""Schema keys that carry wording, never shape."""


def _is_aliasable(annotation: str) -> bool:
    """Report whether an annotation can be emitted as a union alias.

    Args:
        annotation (str): A rendered annotation.

    Returns:
        bool: ``True`` for a plain ``A | B`` union. ``False`` for anything
        else, including a tagged union — ``Annotated[A | B,
        Field(discriminator="kind")]`` carries a ``|`` that is **inside**
        brackets, and the emitter's line wrapping splits on that character.
        The union is still rendered inline; it just does not get a name.
    """
    return "|" in annotation and "Annotated[" not in annotation


def _json_content_schema(content: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Return the JSON media-type schema from a ``content`` mapping.

    Args:
        content (Mapping[str, Any]): An OpenAPI ``content`` object.

    Returns:
        Mapping[str, Any] | None: The schema under a JSON media type
        (``application/json``, ``application/vnd.x+json``, …), or ``None``
        when the operation only offers non-JSON media types.
    """
    for media_type, entry in content.items():
        if "json" not in str(media_type).lower():
            continue
        if not isinstance(entry, dict):
            continue
        schema = entry.get("schema")
        if isinstance(schema, dict):
            return schema
        return {}
    return None


def _multipart_content_schema(content: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Return the ``multipart/form-data`` schema from a ``content`` mapping.

    Args:
        content (Mapping[str, Any]): An OpenAPI ``content`` object.

    Returns:
        Mapping[str, Any] | None: The schema under ``multipart/form-data``,
        or ``None`` when the operation does not offer it.
    """
    entry = content.get("multipart/form-data")
    if not isinstance(entry, dict):
        return None
    schema = entry.get("schema")
    return schema if isinstance(schema, dict) else {}


def _form_content_schema(content: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Return the form-encoded media-type schema from a ``content`` mapping.

    Args:
        content (Mapping[str, Any]): An OpenAPI ``content`` object.

    Returns:
        Mapping[str, Any] | None: The schema under
        ``application/x-www-form-urlencoded``, or ``None`` when the
        operation does not offer it. ``multipart/form-data`` is
        deliberately excluded — it carries file parts, which need a
        different call shape than a flattened field mapping.
    """
    entry = content.get("application/x-www-form-urlencoded")
    if not isinstance(entry, dict):
        return None
    schema = entry.get("schema")
    return schema if isinstance(schema, dict) else {}


def _clean_text(value: object) -> str | None:
    """Return a stripped string, or ``None`` for anything else/empty.

    Args:
        value (object): A candidate description/title from the document.

    Returns:
        str | None: The trimmed text, or ``None``. Keeping this strict is
        what guarantees the generator never invents documentation — an
        absent description stays absent.
    """
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _collect_examples(schema: Mapping[str, Any]) -> tuple[Any, ...]:
    """Collect examples from a schema, normalizing 3.0 and 3.1 spellings.

    Args:
        schema (Mapping[str, Any]): The schema fragment.

    Returns:
        tuple[Any, ...]: OpenAPI 3.1's ``examples`` list, or 3.0's single
        ``example`` wrapped in a tuple. Empty when the schema documents
        none.
    """
    examples = schema.get("examples")
    if isinstance(examples, list) and examples:
        return tuple(examples)
    if "example" in schema:
        return (schema["example"],)
    return ()


_LENGTH_FROM_NUMERIC: dict[str, str] = {
    "maximum": "max_length",
    "minimum": "min_length",
}
"""How a numeric bound is re-read when the schema is a string.

`maximum` on a string is a spec defect, not a shape pydantic can honor —
see :func:`_collect_constraints`. Only the two inclusive bounds map; an
exclusive one has no length equivalent worth guessing at.
"""


def _is_string_typed(schema: Mapping[str, Any]) -> bool:
    """Report whether a schema fragment describes a string.

    Args:
        schema (Mapping[str, Any]): The schema fragment.

    Returns:
        bool: ``True`` when ``type`` is ``"string"``, or a list of types
        whose only non-``null`` member is ``"string"`` (the 3.1 spelling of
        a nullable string).
    """
    declared = schema.get("type")
    if declared == "string":
        return True
    if isinstance(declared, list):
        concrete = [entry for entry in declared if entry != "null"]
        return concrete == ["string"]
    return False


def _collect_constraints(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Map OpenAPI validation keywords to Pydantic ``Field`` constraints.

    Args:
        schema (Mapping[str, Any]): The schema fragment.

    Returns:
        dict[str, Any]: Keyword arguments for ``Field``. ``exclusiveMinimum``
        as a *boolean* (the OpenAPI 3.0 spelling, which modifies
        ``minimum``) is translated into ``gt``; the 3.1 numeric spelling is
        used directly.

    Notes:
        In 3.0 ``exclusiveMinimum`` / ``exclusiveMaximum`` are booleans that
        qualify ``minimum`` / ``maximum``, so the flag is re-pointed at the
        value it qualifies and the plain ``ge`` / ``le`` it would otherwise
        produce is dropped. Emitting both would validate the wrong bound.

        A numeric bound on a ``type: string`` schema is re-read as a length
        bound. Nothing legitimate produces that pair — a string has no
        magnitude — and specs in the wild write it anyway: OpenPix's
        ``ChargeRefundPayload.comment`` carries ``maximum: 140`` under a
        description that says "Maximum length of 140 characters". Passed
        through literally it emits ``Field(le=140)`` on a ``str``, and
        pydantic does not reject the value, it raises ``TypeError: Unable
        to apply constraint 'le' to supplied value`` at construction — so
        every refund carrying a comment failed before leaving the process.
    """
    constraints: dict[str, Any] = {}
    for source, target in _STRING_CONSTRAINTS.items():
        if source in schema:
            constraints[target] = schema[source]
    for source, target in _ARRAY_CONSTRAINTS.items():
        if source in schema:
            constraints[target] = schema[source]
    string_typed = _is_string_typed(schema)
    for source, target in _NUMERIC_CONSTRAINTS.items():
        if source not in schema:
            continue
        if string_typed:
            length = _LENGTH_FROM_NUMERIC.get(source)
            value = schema[source]
            if length is not None and isinstance(value, int):
                constraints.setdefault(length, value)
            continue
        value = schema[source]
        if isinstance(value, bool):
            partner = "minimum" if source == "exclusiveMinimum" else "maximum"
            if value and partner in schema:
                constraints["gt" if partner == "minimum" else "lt"] = schema[partner]
                constraints.pop("ge" if partner == "minimum" else "le", None)
            continue
        constraints[target] = value
    return constraints


def _render_literal(value: object) -> str:
    """Render a JSON value as Python source.

    Args:
        value (object): A default value from the specification.

    Returns:
        str: Source text for the value. Containers are rendered via
        ``repr``, which is exact for the JSON subset (``dict``/``list``/
        ``str``/``int``/``float``/``bool``/``None``).
    """
    return repr(value)


def _resolve_dependencies(
    schemas: Mapping[str, SchemaIR],
) -> dict[str, SchemaIR]:
    """Recompute each class's dependencies from its finished annotations.

    Runs after the whole document is parsed, when every generated class
    name is known. Collecting during recursion cannot work: while ``A`` is
    being built, neither ``A`` nor a mutually-referencing ``B`` is
    registered, so an ``A``/``B`` cycle would go unnoticed and the emitter
    would skip the ``model_rebuild()`` calls those forward references need.

    Args:
        schemas (Mapping[str, SchemaIR]): Every generated class by name.

    Returns:
        dict[str, SchemaIR]: The same classes with ``dependencies`` filled
        in. A self-reference is included; :func:`_order_schemas` discounts
        it when deciding readiness.
    """
    names = set(schemas)
    resolved: dict[str, SchemaIR] = {}
    for name, schema in schemas.items():
        found: set[str] = set()
        annotations = [f.annotation for f in schema.fields]
        if schema.alias_target:
            annotations.append(schema.alias_target)
        for annotation in annotations:
            for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", annotation):
                if token in names:
                    found.add(token)
        resolved[name] = replace(schema, dependencies=frozenset(found))
    return resolved


def _reachable(
    schemas: Mapping[str, SchemaIR],
    annotations: Sequence[str],
) -> set[str]:
    """Close over every generated class the annotations can reach.

    Args:
        schemas (Mapping[str, SchemaIR]): Every generated class by name,
            with ``dependencies`` already resolved.
        annotations (Sequence[str]): Rendered annotations to walk from.

    Returns:
        set[str]: Names of the classes reached, transitively.
    """
    pending: list[str] = []
    for annotation in annotations:
        pending.extend(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", annotation))
    reached: set[str] = set()
    while pending:
        name = pending.pop()
        if name in reached or name not in schemas:
            continue
        reached.add(name)
        pending.extend(schemas[name].dependencies)
    return reached


def _omit_optional_arrays_in_payloads(
    schemas: Mapping[str, SchemaIR],
    body_annotations: Sequence[str],
    response_annotations: Sequence[str],
) -> dict[str, SchemaIR]:
    """Let a request-only model leave an optional array off the wire.

    An optional array means opposite things in the two directions. Read
    back from a response, an absent array is an empty one — the repo rule
    that "no matches" is a list, not a missing value. Sent in a request
    body it is a *claim*: measured against Woovi, ``{"splits": []}`` is
    answered with ``400 O array de split precisa ter ao menos um item``,
    and the identical body without the key is accepted. Materializing it
    as ``default_factory=list`` made every generated call assert something
    the caller never said.

    So a field that the specification leaves optional stays omissible —
    ``| None = None``, which the generated ``_dump`` already drops through
    ``exclude_none``. Only models the closure reaches **as a body and
    never as a response** are rewritten; one reaching the caller both ways
    keeps the response spelling, and ``_dump``'s ``exclude_unset`` keeps
    its untouched arrays off the wire anyway.

    Args:
        schemas (Mapping[str, SchemaIR]): Every generated class by name,
            with ``dependencies`` already resolved.
        body_annotations (Sequence[str]): Rendered request-body
            annotations, one per operation that declares one.
        response_annotations (Sequence[str]): Rendered success-response
            annotations.

    Returns:
        dict[str, SchemaIR]: The same classes, with the optional array
        fields of request-only models turned into nullable, omissible
        ones.
    """
    payloads = _reachable(schemas, body_annotations) - _reachable(
        schemas, response_annotations
    )
    rewritten: dict[str, SchemaIR] = {}
    for name, schema in schemas.items():
        if name not in payloads or schema.kind != "model":
            rewritten[name] = schema
            continue
        fields = tuple(
            replace(
                field,
                default="None",
                default_is_factory=False,
                annotation=field.annotation
                if field.annotation.endswith("| None")
                else f"{field.annotation} | None",
            )
            if field.default_is_factory and field.default == "list"
            else field
            for field in schema.fields
        )
        rewritten[name] = replace(schema, fields=fields)
    return rewritten


def _mark_response_reachable(
    schemas: Mapping[str, SchemaIR],
    annotations: Sequence[str],
    body_annotations: Sequence[str] = (),
) -> dict[str, SchemaIR]:
    """Flag every class an operation's success response can reach.

    A third-party API adds a field without asking, and a response model
    that drops it turns "the specification is behind" into "the value is
    gone". That was measured on OpenPix: ``Charge`` omits ``fee``,
    ``discount`` and ``valueWithDiscount``, the API sends all three, and a
    consumer persisting ``charge.fee`` would have written zero into every
    row. So a response model keeps what it did not expect
    (``extra="allow"``) and the caller reads it back through
    ``model_extra``.

    Payload models are deliberately left alone: there, an unexpected key
    is the caller's own typo, and carrying it to the provider is worse
    than dropping it. A class reaching the caller **both** ways — request
    body of one operation, response of another — is treated as a payload
    for the same reason, so the body closure is subtracted from the
    response closure rather than merged with it. OpenPix ships exactly one:
    ``PreRegistrationPayloadObject`` is the body and the ``200`` of the same
    operation, and until v0.260.0 it carried ``extra="allow"`` — a typo in
    the caller's dictionary reached the provider verbatim.

    Reachability is transitive — ``ChargeResponse`` naming ``Charge``,
    which names ``Customer``, marks all three — because a nested object is
    exactly where the dropped field hides.

    Args:
        schemas (Mapping[str, SchemaIR]): Every generated class by name,
            with ``dependencies`` already resolved.
        annotations (Sequence[str]): Rendered success-response
            annotations, one per operation that declares a JSON body.
        body_annotations (Sequence[str]): Rendered request-body
            annotations. Everything these reach keeps ``extra="ignore"``.

    Returns:
        dict[str, SchemaIR]: The same classes, with
        ``reached_by_response`` set on the models the closure covers.
        Enums and unions are skipped — neither takes a ``model_config``.
    """
    reached = _reachable(schemas, annotations) - _reachable(schemas, body_annotations)
    return {
        name: replace(schema, reached_by_response=True)
        if name in reached and schema.kind == "model"
        else schema
        for name, schema in schemas.items()
    }


def _order_schemas(
    schemas: Mapping[str, SchemaIR],
) -> tuple[tuple[SchemaIR, ...], frozenset[str]]:
    """Order classes so each follows its dependencies, and report cycles.

    Enums come first (they never depend on anything), then models and
    union aliases in dependency order. Classes in a cycle are appended in
    name order and reported, so the emitter can close the module with the
    ``model_rebuild()`` calls their forward references need.

    An alias is ordered like a model, not like an enum: ``A | B`` is
    evaluated when the module executes, so it has to follow the classes it
    names — emitting it with the enums would raise ``NameError`` on import.

    Args:
        schemas (Mapping[str, SchemaIR]): Every generated class by name.

    Returns:
        tuple[tuple[SchemaIR, ...], frozenset[str]]: The ordered classes
        and the names taking part in a cycle.
    """
    enums = [s for s in schemas.values() if s.kind in ("str_enum", "int_enum")]
    models = {s.name: s for s in schemas.values() if s.kind in ("model", "alias")}

    ordered: list[SchemaIR] = sorted(enums, key=lambda s: s.name)
    emitted: set[str] = {s.name for s in ordered}
    remaining = dict(models)

    while remaining:
        ready = [
            name
            for name, schema in remaining.items()
            if not (schema.dependencies & remaining.keys()) - {name}
        ]
        if not ready:
            break
        for name in sorted(ready):
            ordered.append(remaining.pop(name))
            emitted.add(name)

    cyclic = frozenset(remaining)
    for name in sorted(remaining):
        ordered.append(remaining[name])
    return tuple(ordered), cyclic

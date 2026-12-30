"""Type rendering and component registration of the OpenAPI parser."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from tempest_fastapi_sdk.openapi._parse_state import _ParserState
from tempest_fastapi_sdk.openapi._parse_support import (
    _FORMAT_TYPES,
    _PRIMITIVE_TYPES,
    _clean_text,
    _collect_constraints,
    _collect_examples,
    _is_aliasable,
    _render_literal,
)
from tempest_fastapi_sdk.openapi.ir import FieldIR, SchemaIR
from tempest_fastapi_sdk.openapi.loader import deref
from tempest_fastapi_sdk.openapi.naming import class_name as _class_name_for
from tempest_fastapi_sdk.openapi.naming import (
    enum_member_name,
    field_name,
    to_pascal,
    unique,
)

_ALL_OF_ANNOTATION_KEYS: frozenset[str] = frozenset(
    {
        "default",
        "deprecated",
        "description",
        "example",
        "examples",
        "nullable",
        "readOnly",
        "title",
        "writeOnly",
    }
)
"""Keys on an ``allOf`` member that annotate without adding schema structure."""


class _SchemaParser(_ParserState):
    """Render schemas to annotations and register the classes they need.

    Type rendering and component registration call each other
    (a ``$ref`` registers a component, whose fields render types), so
    they live in one class.
    """

    # -- type rendering ---------------------------------------------------

    def _nullable(self, schema: Mapping[str, Any]) -> bool:
        """Report whether a schema admits ``null``.

        OpenAPI 3.0 spells this ``nullable: true``; 3.1 uses a type list
        containing ``"null"``; and an ``enum`` in either may list ``null``
        among its values. All are accepted.

        Args:
            schema (Mapping[str, Any]): The schema fragment.

        Returns:
            bool: ``True`` when ``null`` is a valid value.
        """
        if schema.get("nullable") is True:
            return True
        enum_values = schema.get("enum")
        if isinstance(enum_values, list) and None in enum_values:
            return True
        raw_type = schema.get("type")
        return isinstance(raw_type, list) and "null" in raw_type

    def _base_type(self, schema: Mapping[str, Any]) -> str | None:
        """Return the schema's non-null ``type``, if it declares one.

        Args:
            schema (Mapping[str, Any]): The schema fragment.

        Returns:
            str | None: The type name, with ``"null"`` filtered out of a
            3.1 type list. ``None`` when no type is declared.
        """
        raw_type = schema.get("type")
        if isinstance(raw_type, str):
            return raw_type
        if isinstance(raw_type, list):
            concrete = [item for item in raw_type if item != "null"]
            if len(concrete) == 1:
                return str(concrete[0])
            if concrete:
                self.note(
                    f"union type {raw_type!r} rendered as Any (multi-type "
                    f"schemas are not modelled)"
                )
        return None

    def _register_import(self, annotation: str) -> None:
        """Record the imports a rendered annotation needs.

        Args:
            annotation (str): A rendered type annotation.
        """
        for name in ("datetime", "date", "time", "UUID", "Decimal", "EmailStr", "Any"):
            if name in annotation:
                self.imports.add(name)

    def render_type(
        self,
        schema: Mapping[str, Any],
        *,
        hint: str,
    ) -> str:
        """Render a schema fragment as a Python type annotation.

        Args:
            schema (Mapping[str, Any]): The schema fragment, possibly a
                ``$ref``.
            hint (str): Name used when an inline schema has to be promoted
                to its own class (``"UserAddress"``).

        Returns:
            str: The annotation as source text. Falls back to ``"Any"``
            for anything unrepresentable, always with a recorded note.
        """
        annotation = self._render_type(schema, hint=hint)
        self._register_import(annotation)
        return annotation

    def _render_type(self, schema: Mapping[str, Any], *, hint: str) -> str:
        """Render a type without registering imports (see :meth:`render_type`)."""
        ref = schema.get("$ref")
        if isinstance(ref, str):
            return self._render_ref(ref, hint=hint)

        for combinator in ("oneOf", "anyOf"):
            members = schema.get(combinator)
            if isinstance(members, list) and members:
                return self._render_union(
                    members,
                    combinator,
                    hint=hint,
                    discriminator=schema.get("discriminator"),
                )

        all_of = schema.get("allOf")
        if isinstance(all_of, list) and all_of:
            single_ref, is_nullable = self._inspect_all_of(schema, all_of)
            if single_ref is not None:
                rendered = self._render_ref(single_ref, hint=hint)
            else:
                merged = self._flatten_all_of(all_of, hint=hint)
                rendered = self._render_type(merged, hint=hint)
            if (
                is_nullable
                and rendered not in ("Any", "None")
                and not rendered.endswith("| None")
            ):
                return f"{rendered} | None"
            return rendered

        if "not" in schema:
            self.note(f"`not` in {hint} rendered as Any (no Python equivalent)")
            return "Any"

        nullable = self._nullable(schema)
        base = self._render_concrete(schema, hint=hint)
        return f"{base} | None" if nullable and base not in ("Any", "None") else base

    def _render_concrete(self, schema: Mapping[str, Any], *, hint: str) -> str:
        """Render a schema that is neither a ``$ref`` nor a combinator.

        An empty schema (`{}`) is not a gap in the specification — in
        OpenAPI it legitimately means "any JSON value" — so it renders as
        ``Any`` without a note.

        Args:
            schema (Mapping[str, Any]): The schema fragment.
            hint (str): Name used when an inline schema is promoted.

        Returns:
            str: The rendered annotation.
        """
        enum_values = schema.get("enum")
        base_type = self._base_type(schema)

        if isinstance(enum_values, list) and enum_values:
            return self._render_enum(enum_values, base_type, hint=hint)

        if base_type == "array":
            items = schema.get("items")
            if not isinstance(items, dict):
                self.note(f"array without `items` in {hint} rendered as list[Any]")
                return "list[Any]"
            return f"list[{self.render_type(items, hint=f'{hint}Item')}]"

        if base_type == "object" or "properties" in schema:
            return self._render_object(schema, hint=hint)

        if base_type in _PRIMITIVE_TYPES:
            fmt = schema.get("format")
            if isinstance(fmt, str) and fmt in _FORMAT_TYPES:
                return _FORMAT_TYPES[fmt]
            return _PRIMITIVE_TYPES[base_type]

        if base_type is None and not schema:
            return "Any"

        if base_type is not None:
            self.note(f"unknown type {base_type!r} in {hint} rendered as Any")
        return "Any"

    def _render_ref(self, ref: str, *, hint: str) -> str:
        """Render a ``$ref`` as the class name it points at."""
        target = deref(self.document, {"$ref": ref})
        if ref.startswith("#/components/schemas/"):
            wire_name = ref.rsplit("/", 1)[-1]
            return self.ensure_component(wire_name, target)
        return self._render_type(target, hint=hint)

    def _render_union(
        self,
        members: list[Any],
        combinator: str,
        *,
        hint: str,
        discriminator: object = None,
    ) -> str:
        """Render ``oneOf``/``anyOf`` as a Python union.

        Args:
            members (list[Any]): The combinator's member schemas.
            combinator (str): ``"oneOf"`` or ``"anyOf"``, for notes.
            hint (str): Name used for promoted inline members.
            discriminator (object): The schema's ``discriminator`` object,
                when present. A tagged union is rendered as
                ``Annotated[A | B, Field(discriminator="kind")]`` so
                pydantic dispatches on the tag instead of trying each
                member in order — that turns an ambiguous payload into a
                precise error and is much faster to validate.

        Returns:
            str: The rendered annotation.
        """
        rendered: list[str] = []
        nullable = False
        for index, member in enumerate(members):
            if not isinstance(member, dict):
                continue
            if member.get("type") == "null":
                nullable = True
                continue
            annotation = self._render_type(
                member,
                hint=self._variant_hint(member, hint=hint, index=index),
            )
            if annotation not in rendered:
                rendered.append(annotation)
        if not rendered:
            self.note(f"empty {combinator} in {hint} rendered as Any")
            return "Any"

        union = " | ".join(rendered)
        tag = self._discriminator_property(discriminator, rendered, hint=hint)
        if tag is not None:
            self.imports.add("Annotated")
            self.imports.add("Field")
            union = f'Annotated[{union}, Field(discriminator="{tag}")]'
        if nullable:
            union = f"{union} | None"
        return union

    def _discriminator_property(
        self,
        discriminator: object,
        rendered: list[str],
        *,
        hint: str,
    ) -> str | None:
        """Return the discriminator property name, when usable.

        Args:
            discriminator (object): The raw ``discriminator`` object.
            rendered (list[str]): The rendered member annotations.
            hint (str): Name used for notes.

        Returns:
            str | None: The ``propertyName``, or ``None`` when there is no
            discriminator or it cannot be applied. Pydantic requires every
            member of a tagged union to be a model with the tag field, so
            a union that still contains a primitive is left untagged (with
            a note) rather than emitting code that fails at import.
        """
        if not isinstance(discriminator, dict):
            return None
        property_name = discriminator.get("propertyName")
        if not isinstance(property_name, str) or not property_name:
            self.note(f"discriminator without propertyName in {hint} ignored")
            return None
        if len(rendered) < 2:
            return None
        if not all(name in self.schemas for name in rendered):
            self.note(
                f"discriminator {property_name!r} in {hint} ignored — every "
                f"member of a tagged union must be a generated model"
            )
            return None
        return field_name(property_name)

    def _variant_hint(
        self,
        member: Mapping[str, Any],
        *,
        hint: str,
        index: int,
    ) -> str:
        """Name one member of a union.

        Args:
            member (Mapping[str, Any]): The member schema.
            hint (str): Name of the union itself.
            index (int): Position of the member, zero-based.

        Returns:
            str: ``"PaymentCreatePayloadQrCode"`` when the member carries a
            ``title``, ``"PaymentCreatePayloadVariant2"`` otherwise. A
            title is the only name the specification gives a variant, and
            ``Variant2`` tells a caller nothing about which shape to build.
        """
        title = member.get("title")
        if isinstance(title, str) and title.strip():
            return f"{hint}{_class_name_for(title)}"
        return f"{hint}Variant{index + 1}"

    def _component_from_combinator(
        self,
        wire_name: str,
        schema: Mapping[str, Any],
        members: list[Any],
        combinator: str,
    ) -> str:
        """Register a component whose top level is ``oneOf`` or ``anyOf``.

        Args:
            wire_name (str): The ``components.schemas`` key.
            schema (Mapping[str, Any]): The component's schema.
            members (list[Any]): The combinator's member schemas.
            combinator (str): ``"oneOf"`` or ``"anyOf"``.

        Returns:
            str: The generated name — a model when the variants merge, a
            union alias when they stay apart. Either way the component
            keeps a name callers can import and annotate with.

        Two shapes, because specifications use the same construct for two
        different things. **Untitled object variants** are almost always one
        payload described several times over — OpenPix spells "name plus one
        of taxID, email or phone" as three near-identical objects — so they
        merge into a single model carrying every property, required only
        where every variant requires it. **Titled variants, or a
        discriminator**, are a real sum type (``PIX_KEY`` vs ``QR_CODE`` vs
        ``MANUAL``): each becomes its own class and the component name
        becomes a union alias over them.

        Before this existed the component became a class with **no fields**,
        and ``BaseSchema``'s ``extra="ignore"`` then dropped everything a
        caller passed — a charge went out with ``"customer": {}`` and no
        error anywhere.
        """
        if wire_name in self._resolving:
            self.note(
                f"self-referencing {combinator} in component {wire_name!r} "
                f"rendered as Any"
            )
            return "Any"

        resolved = [
            deref(self.document, member)
            for member in members
            if isinstance(member, dict)
        ]
        objects = [
            member for member in resolved if isinstance(member.get("properties"), dict)
        ]
        titled = any(
            isinstance(title := member.get("title"), str) and title.strip()
            for member in resolved
        )
        tagged = isinstance(schema.get("discriminator"), dict)

        if objects and len(objects) == len(resolved) and not titled and not tagged:
            merged = self._merge_variants(resolved, hint=wire_name)
            description = schema.get("description")
            if isinstance(description, str):
                merged["description"] = description
            name = unique(
                _class_name_for(wire_name), self.taken_class_names, separator=""
            )
            self.wire_to_class[wire_name] = name
            self.schemas[name] = self._build_schema(name, wire_name, merged)
            self.note(
                f"{combinator} in {wire_name!r} merged into one model — every "
                f"variant's properties are accepted together, so "
                f"'exactly one variant' is not enforced"
            )
            return name

        name = unique(_class_name_for(wire_name), self.taken_class_names, separator="")
        self._resolving.add(wire_name)
        try:
            annotation = self._render_union(
                members,
                combinator,
                hint=wire_name,
                discriminator=schema.get("discriminator"),
            )
        finally:
            self._resolving.discard(wire_name)
        if not _is_aliasable(annotation):
            self.taken_class_names.discard(name)
            self.wire_to_class[wire_name] = annotation
            return annotation
        self.wire_to_class[wire_name] = name
        self.schemas[name] = SchemaIR(
            name=name,
            wire_name=wire_name,
            kind="alias",
            docstring=self._docstring_for(schema, name),
            alias_target=annotation,
        )
        return name

    def _merge_variants(
        self,
        members: Sequence[Mapping[str, Any]],
        *,
        hint: str,
    ) -> dict[str, Any]:
        """Merge ``oneOf``/``anyOf`` object variants into one schema.

        Args:
            members (Sequence[Mapping[str, Any]]): The resolved members.
            hint (str): Name used for notes.

        Returns:
            dict[str, Any]: One object schema whose ``properties`` are the
            union of every variant's and whose ``required`` is their
            **intersection**. Union of required would demand fields that only
            one variant asks for, and the caller could then satisfy no
            variant at all; the intersection is what every variant agrees on.
        """
        merged: dict[str, Any] = {"type": "object", "properties": {}, "required": []}
        required_sets: list[set[str]] = []
        for member in members:
            resolved: Mapping[str, Any] = member
            nested = resolved.get("allOf")
            if isinstance(nested, list) and nested:
                resolved = self._flatten_all_of(nested, hint=hint)
            properties = resolved.get("properties")
            if isinstance(properties, dict):
                merged["properties"].update(properties)
            required = resolved.get("required")
            required_sets.append(
                {str(item) for item in required}
                if isinstance(required, list)
                else set()
            )
        if required_sets:
            merged["required"] = sorted(set.intersection(*required_sets))
        return merged

    def _distribute_all_of(
        self,
        members: list[Any],
        *,
        hint: str,
    ) -> dict[str, Any] | None:
        """Push an ``allOf`` down into a member that is a union.

        Args:
            members (list[Any]): The ``allOf`` entries.
            hint (str): Name used for notes.

        Returns:
            dict[str, Any] | None: ``{"oneOf": [...]}`` where each entry is
            one variant combined with every other ``allOf`` member, or
            ``None`` when no member is a union and the plain merge applies.

        ``allOf: [PaymentCreatePayload, {autoApprove}]`` — a sum type
        narrowed by a flag — is how OpenPix declares its payment body. A
        flat merge asks the union for ``properties``, a union has none, and
        the body collapses to the single ``autoApprove`` flag: the request
        that endpoint exists for becomes unrepresentable. Distributing keeps
        each variant whole and gives every one of them the flag.

        Only the first union member is distributed over. Two of them would
        be a cartesian product of variants, which no specification here
        does, and a silent explosion is worse than a note.
        """
        resolved: list[Any] = [
            deref(self.document, member) if isinstance(member, dict) else member
            for member in members
        ]
        for index, member in enumerate(resolved):
            if not isinstance(member, dict):
                continue
            for combinator in ("oneOf", "anyOf"):
                variants = member.get(combinator)
                if not (isinstance(variants, list) and variants):
                    continue
                others = [
                    other for position, other in enumerate(members) if position != index
                ]
                if any(
                    isinstance(rest, dict)
                    and any(key in rest for key in ("oneOf", "anyOf"))
                    for position, rest in enumerate(resolved)
                    if position != index
                ):
                    self.note(
                        f"allOf in {hint} combines two unions — only the first "
                        f"is expanded, the rest render as their own annotation"
                    )
                combined: list[Any] = []
                for variant in variants:
                    if not isinstance(variant, dict):
                        continue
                    entry: dict[str, Any] = {"allOf": [variant, *others]}
                    title = variant.get("title")
                    if isinstance(title, str) and title.strip():
                        entry["title"] = title
                    combined.append(entry)
                if combined:
                    return {combinator: combined}
        return None

    def _inspect_all_of(
        self,
        schema: Mapping[str, Any],
        members: list[Any],
    ) -> tuple[str | None, bool]:
        """Classify an ``allOf`` as a single-``$ref`` wrapper or real composition.

        Args:
            schema (Mapping[str, Any]): The enclosing schema holding ``allOf``.
            members (list[Any]): The ``allOf`` entry list.

        Returns:
            tuple[str | None, bool]: ``(ref, is_nullable)`` where ``ref`` is
            the sole ``$ref`` when every other entry carries only annotation
            or nullability keys (``None`` for real composition), and
            ``is_nullable`` is ``True`` when the outer schema or any entry
            declares ``nullable: true`` (or an equivalent null marker).
        """
        is_nullable = self._nullable(schema)
        ref: str | None = None
        composed = False
        for member in members:
            if not isinstance(member, dict):
                composed = True
                continue
            if self._nullable(member):
                is_nullable = True
            member_ref = member.get("$ref")
            extra_keys = set(member.keys()) - {"$ref"}
            if isinstance(member_ref, str) and extra_keys <= _ALL_OF_ANNOTATION_KEYS:
                if ref is not None:
                    composed = True
                else:
                    ref = member_ref
            elif set(member.keys()) <= _ALL_OF_ANNOTATION_KEYS:
                continue
            else:
                composed = True
        return (None if composed else ref), is_nullable

    def _flatten_all_of(
        self,
        members: list[Any],
        *,
        hint: str,
    ) -> dict[str, Any]:
        """Merge ``allOf`` members into a single object schema.

        Args:
            members (list[Any]): The ``allOf`` entries.
            hint (str): Name used for notes.

        Returns:
            dict[str, Any]: One schema whose ``properties`` and
            ``required`` are the union of every member's. Later members
            win on a property collision, matching how OpenAPI authors use
            ``allOf`` to specialize a base. When one member is itself a
            ``oneOf``/``anyOf``, the result is that combinator instead —
            see :meth:`_distribute_all_of`.
        """
        distributed = self._distribute_all_of(members, hint=hint)
        if distributed is not None:
            return distributed

        merged: dict[str, Any] = {"type": "object", "properties": {}, "required": []}
        for member in members:
            if not isinstance(member, dict):
                continue
            resolved = deref(self.document, member)
            nested = resolved.get("allOf")
            if isinstance(nested, list) and nested:
                resolved = self._flatten_all_of(nested, hint=hint)
            properties = resolved.get("properties")
            if isinstance(properties, dict):
                merged["properties"].update(properties)
            required = resolved.get("required")
            if isinstance(required, list):
                merged["required"].extend(str(item) for item in required)
            for carried in ("description", "title"):
                if carried in resolved and carried not in merged:
                    merged[carried] = resolved[carried]
        merged["required"] = sorted(set(merged["required"]))
        return merged

    def _render_object(self, schema: Mapping[str, Any], *, hint: str) -> str:
        """Render an object schema, promoting inline ones to their own class."""
        properties = schema.get("properties")
        if not isinstance(properties, dict) or not properties:
            additional = schema.get("additionalProperties")
            if isinstance(additional, dict):
                value = self.render_type(additional, hint=f"{hint}Value")
                return f"dict[str, {value}]"
            return "dict[str, Any]"
        return self.ensure_inline(hint, schema)

    def _render_enum(
        self,
        values: list[Any],
        base_type: str | None,
        *,
        hint: str,
    ) -> str:
        """Render an inline ``enum`` as a generated enum class.

        A ``null`` among the values makes the schema nullable instead of
        becoming a member: in a ``StrEnum``, ``NONE = None`` is the string
        ``"None"``, which matches no value the API sends.

        Args:
            values (list[Any]): The enum values, in specification order.
            base_type (str | None): The schema's non-null ``type``.
            hint (str): Name for the generated class.

        Returns:
            str: The generated class name, the base type when the enum does
            not become a class, or ``"None"`` when ``null`` is the only value.
        """
        values = [value for value in values if value is not None]
        if not values:
            return "None"
        if base_type == "integer":
            kind = "int_enum"
        elif base_type in (None, "string"):
            kind = "str_enum"
        else:
            self.note(
                f"enum of {base_type!r} in {hint} rendered as its base type "
                f"(only string and integer enums become enum classes)"
            )
            return _PRIMITIVE_TYPES.get(base_type or "string", "Any")
        return self.ensure_enum(hint, values, kind)

    # -- class registration ----------------------------------------------

    def ensure_component(self, wire_name: str, schema: Mapping[str, Any]) -> str:
        """Register (once) the annotation for a ``components.schemas`` entry.

        The single entry point for every component, whether it is reached
        from the top-level sweep or from a ``$ref`` inside another schema.
        Routing both through here is what keeps a component that happens to
        be a bare enum from being built as an empty model by whichever path
        got there first.

        Args:
            wire_name (str): The ``components.schemas`` key.
            schema (Mapping[str, Any]): Its resolved schema.

        Returns:
            str: The generated class name, or the rendered annotation when
            the component is a bare scalar that gets no class of its own.

        Notes:
            The class name is reserved **before** recursing into the
            schema's properties. A self-referencing schema
            (``Node.children: Node[]``) would otherwise re-enter this method
            and register a second class for the same component.
        """
        existing = self.wire_to_class.get(wire_name)
        if existing is not None:
            return existing

        enum_values = schema.get("enum")
        if isinstance(enum_values, list) and enum_values:
            rendered = self._render_enum(
                enum_values,
                self._base_type(schema),
                hint=wire_name,
            )
            if self._nullable(schema) and rendered not in ("Any", "None"):
                rendered = f"{rendered} | None"
            self.wire_to_class[wire_name] = rendered
            return rendered

        base_type = self._base_type(schema)
        has_properties = isinstance(schema.get("properties"), dict)
        is_composed = any(key in schema for key in ("allOf", "oneOf", "anyOf"))

        if not has_properties:
            effective: Mapping[str, Any] = schema
            all_of = schema.get("allOf")
            if isinstance(all_of, list) and all_of:
                effective = self._flatten_all_of(all_of, hint=wire_name)
            for combinator in ("oneOf", "anyOf"):
                members = effective.get(combinator)
                if isinstance(members, list) and members:
                    return self._component_from_combinator(
                        wire_name,
                        effective,
                        members,
                        combinator,
                    )

        if base_type not in (None, "object") and not has_properties and not is_composed:
            rendered = self.render_type(schema, hint=wire_name)
            self.note(
                f"component {wire_name!r} is a bare {base_type} — used inline "
                f"as {rendered} instead of getting its own class"
            )
            self.wire_to_class[wire_name] = rendered
            return rendered

        class_name = unique(
            _class_name_for(wire_name), self.taken_class_names, separator=""
        )
        self.wire_to_class[wire_name] = class_name
        self.schemas[class_name] = self._build_schema(class_name, wire_name, schema)
        return class_name

    def ensure_inline(self, hint: str, schema: Mapping[str, Any]) -> str:
        """Register a class for an inline (unnamed) object schema.

        Args:
            hint (str): Suggested name, derived from where the schema
                appeared (``"UserAddress"`` for ``User.address``).
            schema (Mapping[str, Any]): The inline schema.

        Returns:
            str: The generated class name.
        """
        class_name = unique(_class_name_for(hint), self.taken_class_names, separator="")
        self.schemas[class_name] = self._build_schema(class_name, hint, schema)
        return class_name

    def ensure_enum(
        self,
        hint: str,
        values: list[Any],
        kind: str,
    ) -> str:
        """Register an enum class, reusing an identical one when possible.

        Args:
            hint (str): Suggested class name.
            values (list[Any]): The enum values, in specification order.
            kind (str): ``"str_enum"`` or ``"int_enum"``.

        Returns:
            str: The generated class name.
        """
        members: list[tuple[str, Any]] = []
        used: set[str] = set()
        for value in values:
            members.append((unique(enum_member_name(value), used), value))
        signature = (kind, tuple(members))
        for existing in self.schemas.values():
            if (existing.kind, existing.enum_members) == signature:
                return existing.name
        class_name = unique(_class_name_for(hint), self.taken_class_names, separator="")
        self.schemas[class_name] = SchemaIR(
            name=class_name,
            wire_name=hint,
            kind=kind,  # type: ignore[arg-type]
            docstring=f"Allowed values for {hint}.",
            enum_members=tuple(members),
        )
        return class_name

    def _build_schema(
        self,
        class_name: str,
        wire_name: str,
        schema: Mapping[str, Any],
    ) -> SchemaIR:
        """Build the :class:`SchemaIR` for one object schema."""
        resolved = dict(schema)
        all_of = resolved.get("allOf")
        if isinstance(all_of, list) and all_of:
            resolved = self._flatten_all_of(all_of, hint=class_name)

        properties = resolved.get("properties")
        properties = properties if isinstance(properties, dict) else {}
        required_raw = resolved.get("required")
        required = (
            {str(item) for item in required_raw}
            if isinstance(required_raw, list)
            else set()
        )

        fields: list[FieldIR] = []
        used_names: set[str] = set()
        for wire_property, raw_property in properties.items():
            if not isinstance(raw_property, dict):
                continue
            fields.append(
                self._build_field(
                    wire_property=str(wire_property),
                    schema=raw_property,
                    required=str(wire_property) in required,
                    owner=class_name,
                    used_names=used_names,
                )
            )

        docstring = self._docstring_for(resolved, class_name)
        return SchemaIR(
            name=class_name,
            wire_name=wire_name,
            kind="model",
            docstring=docstring,
            fields=tuple(fields),
        )

    def _build_field(
        self,
        *,
        wire_property: str,
        schema: Mapping[str, Any],
        required: bool,
        owner: str,
        used_names: set[str],
    ) -> FieldIR:
        """Build the :class:`FieldIR` for one property.

        A non-required collection defaults to an empty list rather than
        ``None``, per the repo rule that "no matches" is an empty list and
        not a missing value.

        Dependencies between generated classes are **not** collected here.
        During recursion neither the owner nor a mutually-referencing peer
        is registered yet, so reading them from the in-progress registry
        misses exactly the cycles that matter. They are recomputed from the
        finished annotations by :func:`_resolve_dependencies`.
        """
        python_name = unique(field_name(wire_property), used_names)
        with self.capture() as gaps:
            annotation = self.render_type(
                schema,
                hint=f"{owner}{to_pascal(wire_property)}",
            )

        resolved = deref(self.document, schema) if "$ref" in schema else dict(schema)
        all_of = schema.get("allOf")
        if isinstance(all_of, list) and all_of:
            for member in all_of:
                if not isinstance(member, dict):
                    continue
                if set(member.keys()) - {"$ref"} <= _ALL_OF_ANNOTATION_KEYS:
                    for key in _ALL_OF_ANNOTATION_KEYS:
                        if key in member and key not in resolved:
                            resolved[key] = member[key]
        is_list = annotation.startswith("list[")
        nullable = self._nullable(resolved)

        default: str | None = None
        default_is_factory = False
        if not required:
            if is_list:
                default = "list"
                default_is_factory = True
            else:
                default = "None"
                if not nullable and not annotation.endswith("| None"):
                    annotation = f"{annotation} | None"
        elif "default" in resolved:
            default = _render_literal(resolved["default"])

        examples = _collect_examples(resolved)
        return FieldIR(
            name=python_name,
            annotation=annotation,
            required=required,
            alias=wire_property if wire_property != python_name else None,
            default=default,
            default_is_factory=default_is_factory,
            title=_clean_text(resolved.get("title")),
            description=_clean_text(resolved.get("description")),
            examples=examples,
            constraints=_collect_constraints(resolved),
            unsupported=tuple(gaps),
        )

    def _docstring_for(self, schema: Mapping[str, Any], class_name: str) -> str:
        """Return the summary line for a generated class docstring."""
        for key in ("description", "title"):
            text = _clean_text(schema.get(key))
            if text:
                first = text.splitlines()[0].strip()
                return first if first.endswith(".") else f"{first}."
        return f"Schema generated for {class_name}."

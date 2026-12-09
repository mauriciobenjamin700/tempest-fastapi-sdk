"""Turn an OpenAPI document into the intermediate representation.

Every OpenAPI quirk is absorbed here — ``allOf`` flattening, the two ways
3.0 and 3.1 spell "nullable", inline object schemas that need a synthesized
name, ``$ref`` cycles — so the emitters only ever see
:mod:`tempest_fastapi_sdk.openapi.ir` dataclasses.

The parser's contract on anything it cannot represent: never guess. It
falls back to ``Any``, records a human-readable note in
:attr:`~tempest_fastapi_sdk.openapi.ir.SpecIR.unsupported`, and lets the
command surface it. A wrong schema that looks right is worse than a
documented gap.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from tempest_fastapi_sdk.openapi._parse_client import _ClientParser
from tempest_fastapi_sdk.openapi._parse_support import (
    _mark_response_reachable,
    _omit_optional_arrays_in_payloads,
)
from tempest_fastapi_sdk.openapi._parse_support import _order_schemas as _order_schemas
from tempest_fastapi_sdk.openapi._parse_support import (
    _resolve_dependencies as _resolve_dependencies,
)
from tempest_fastapi_sdk.openapi.ir import SpecIR
from tempest_fastapi_sdk.openapi.loader import SpecError, deref


class _Parser(_ClientParser):
    """Single-use parser holding the naming and note state for one document.

    A class rather than free functions because every step needs the same
    three pieces of mutable state — the document, the set of class names
    already taken, and the notes collected so far — and threading them
    through a dozen signatures would obscure the logic.
    """


def parse_spec(document: Mapping[str, Any], *, client_name: str) -> SpecIR:
    """Parse a loaded OpenAPI document into the intermediate representation.

    Args:
        document (Mapping[str, Any]): The document, as returned by
            :func:`tempest_fastapi_sdk.openapi.load_spec`.
        client_name (str): Base name for the generated client class.

    Returns:
        SpecIR: Schemas (ordered), the client, the cyclic class names and
        every unsupported-construct note.

    Raises:
        SpecError: When the document declares neither ``components.schemas``
            nor ``paths`` — there would be nothing to generate, and an
            empty output directory is a worse answer than an error.
    """
    parser = _Parser(document, client_name=client_name)

    components = document.get("components")
    components = components if isinstance(components, dict) else {}
    raw_schemas = components.get("schemas")
    raw_schemas = raw_schemas if isinstance(raw_schemas, dict) else {}
    paths = document.get("paths")
    paths = paths if isinstance(paths, dict) else {}

    if not raw_schemas and not paths:
        raise SpecError(
            "The document declares neither `components.schemas` nor `paths`, "
            "so there is nothing to generate."
        )

    for wire_name in raw_schemas:
        raw = raw_schemas[wire_name]
        if not isinstance(raw, dict):
            continue
        parser.ensure_component(str(wire_name), deref(document, raw))

    client = parser.build_client()
    resolved = _omit_optional_arrays_in_payloads(
        _resolve_dependencies(parser.schemas),
        parser.body_annotations,
        parser.response_annotations,
    )
    resolved = _mark_response_reachable(
        resolved,
        parser.response_annotations,
        parser.body_annotations,
    )
    ordered, cyclic = _order_schemas(resolved)
    return SpecIR(
        schemas=ordered,
        client=client,
        cyclic=cyclic,
        unsupported=tuple(parser.notes),
    )


__all__: list[str] = [
    "parse_spec",
]

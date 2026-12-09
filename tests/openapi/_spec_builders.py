"""Spec builders shared by the :mod:`tempest_fastapi_sdk.openapi.parse` tests."""

from __future__ import annotations

from typing import Any

from tempest_fastapi_sdk.openapi.ir import SchemaIR, SpecIR


def _spec(**components: Any) -> dict[str, Any]:
    """Build a minimal document around the given component schemas.

    Args:
        **components (Any): ``components.schemas`` entries.

    Returns:
        dict[str, Any]: A loadable OpenAPI document.
    """
    return {
        "openapi": "3.1.0",
        "info": {"title": "T", "version": "1"},
        "paths": {},
        "components": {"schemas": components},
    }


def _schema(spec: SpecIR, name: str) -> SchemaIR:
    """Return one generated class by name.

    Args:
        spec (SpecIR): The parsed specification.
        name (str): The class name to fetch.

    Returns:
        SchemaIR: The class.
    """
    return next(schema for schema in spec.schemas if schema.name == name)


def _field_annotation(spec: SpecIR, class_name: str, field_name: str) -> str:
    """Return one field's rendered annotation.

    Args:
        spec (SpecIR): The parsed specification.
        class_name (str): The owning class.
        field_name (str): The Python field name.

    Returns:
        str: The rendered annotation.
    """
    schema = _schema(spec, class_name)
    return next(f.annotation for f in schema.fields if f.name == field_name)

"""Tests for ``nullable`` and single-``$ref`` unwrapping on ``allOf`` (#1327)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

from tempest_fastapi_sdk.openapi import generate_integration, parse_spec


def _build_spec(
    components: dict[str, Any],
    *,
    response_schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a minimal OpenAPI 3.0.3 document referencing ``components``."""
    return {
        "openapi": "3.0.3",
        "info": {"title": "t", "version": "1"},
        "paths": {
            "/x": {
                "get": {
                    "operationId": "getX",
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {
                                "application/json": {
                                    "schema": response_schema
                                    or {"$ref": "#/components/schemas/Msg"},
                                }
                            },
                        }
                    },
                }
            }
        },
        "components": {"schemas": components},
    }


def _load_generated_schemas(tmp_path: Path, spec: dict[str, Any]) -> tuple[str, Any]:
    """Generate a client into ``tmp_path`` and return ``(source, module)``."""
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    out_dir = tmp_path / "generated"
    generate_integration(
        str(spec_path), target=tmp_path, name="t", out=out_dir, force=True
    )
    schemas_path = out_dir / "schemas.py"
    source = schemas_path.read_text(encoding="utf-8")
    module_spec = importlib.util.spec_from_file_location(
        "generated_all_of_schemas", schemas_path
    )
    assert module_spec is not None and module_spec.loader is not None
    module = importlib.util.module_from_spec(module_spec)
    sys.modules[module_spec.name] = module
    try:
        module_spec.loader.exec_module(module)
    finally:
        sys.modules.pop(module_spec.name, None)
    return source, module


class TestSingleRefAllOfNullable:
    """Single-``$ref`` ``allOf`` reuses the component and preserves ``nullable``."""

    def test_both_nullable_forms_emit_component_union_none_and_accept_null(
        self, tmp_path: Path
    ) -> None:
        """Cenário: ``allOf`` com um ``$ref`` e ``nullable: true`` fora ou dentro.
        Esperado: gera ``Loc | None`` sem ``MsgA``/``MsgB`` e aceita ``null``.
        """
        ref = {"$ref": "#/components/schemas/Loc"}
        spec = _build_spec(
            {
                "Loc": {
                    "type": "object",
                    "properties": {"lat": {"type": "number"}},
                    "required": ["lat"],
                },
                "Msg": {
                    "type": "object",
                    "required": ["a", "b", "c"],
                    "properties": {
                        "a": {"allOf": [ref], "nullable": True},
                        "b": {"allOf": [ref, {"nullable": True}]},
                        "c": {"anyOf": [ref, {"type": "null"}]},
                        "d": {"allOf": [ref], "nullable": True},
                    },
                },
            }
        )
        source, module = _load_generated_schemas(tmp_path, spec)
        classes = [line for line in source.splitlines() if line.startswith("class ")]
        assert classes == ["class Loc(BaseSchema):", "class Msg(BaseSchema):"]
        assert "    a: Loc | None" in source
        assert "    b: Loc | None" in source
        assert "    c: Loc | None" in source
        assert "    d: Loc | None = None" in source

        parsed = module.Msg.model_validate({"a": None, "b": None, "c": None})
        assert parsed.a is None
        assert parsed.b is None
        assert parsed.c is None
        assert parsed.d is None

    def test_single_ref_with_description_keeps_component_and_description(self) -> None:
        """Cenário: ``allOf`` com um único ``$ref`` e ``description`` ao lado.
        Esperado: reutiliza ``Loc`` e preserva a descrição no campo gerado.
        """
        ref = {"$ref": "#/components/schemas/Loc"}
        spec = parse_spec(
            _build_spec(
                {
                    "Loc": {
                        "type": "object",
                        "properties": {"lat": {"type": "number"}},
                        "required": ["lat"],
                    },
                    "Msg": {
                        "type": "object",
                        "required": ["outer_desc", "inner_desc"],
                        "properties": {
                            "outer_desc": {
                                "allOf": [ref],
                                "description": "Outer location description.",
                            },
                            "inner_desc": {
                                "allOf": [
                                    ref,
                                    {"description": "Inner location description."},
                                ],
                            },
                        },
                    },
                }
            ),
            client_name="t",
        )
        msg = next(item for item in spec.schemas if item.name == "Msg")
        outer, inner = msg.fields
        assert outer.annotation == "Loc"
        assert outer.description == "Outer location description."
        assert inner.annotation == "Loc"
        assert inner.description == "Inner location description."


class TestComposedAllOfNullable:
    """Real ``allOf`` composition stays flattened and preserves ``nullable``."""

    def test_composed_all_of_stays_flattened_and_accepts_null(
        self, tmp_path: Path
    ) -> None:
        """Cenário: ``allOf`` combinando ``$ref``, propriedades extras e ``nullable``.
        Esperado: gera classe achatada com ``| None`` e valida ``null`` em runtime.
        """
        spec = _build_spec(
            {
                "Base": {
                    "type": "object",
                    "required": ["id"],
                    "properties": {"id": {"type": "string"}},
                },
                "Msg": {
                    "type": "object",
                    "required": ["extra", "inner_null"],
                    "properties": {
                        "extra": {
                            "allOf": [
                                {"$ref": "#/components/schemas/Base"},
                                {
                                    "type": "object",
                                    "required": ["label"],
                                    "properties": {"label": {"type": "string"}},
                                },
                            ],
                            "nullable": True,
                        },
                        "inner_null": {
                            "allOf": [
                                {"$ref": "#/components/schemas/Base"},
                                {
                                    "type": "object",
                                    "properties": {"tag": {"type": "string"}},
                                    "nullable": True,
                                },
                            ],
                        },
                    },
                },
            }
        )
        source, module = _load_generated_schemas(tmp_path, spec)
        assert "class MsgExtra(BaseSchema):" in source
        assert "class MsgInnerNull(BaseSchema):" in source
        assert "    extra: MsgExtra | None" in source
        assert "    inner_null: MsgInnerNull | None" in source

        parsed = module.Msg.model_validate({"extra": None, "inner_null": None})
        assert parsed.extra is None
        assert parsed.inner_null is None

"""Tests for the response schema mixins and generic ``BaseResponseSchema`` (#908)."""

from datetime import datetime
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from tempest_fastapi_sdk.schemas import (
    ActiveFlagSchemaMixin,
    BaseResponseSchema,
    PrimaryKeySchemaMixin,
    TimestampSchemaMixin,
)


class IntResponseSchema(BaseResponseSchema[int]):
    """Response over an integer-keyed table."""


class NoActiveFlagResponseSchema(PrimaryKeySchemaMixin[int], TimestampSchemaMixin):
    """Response over a table without ``is_active``."""


class TestGenericId:
    def test_unsubscripted_keeps_uuid(self) -> None:
        identifier = uuid4()
        result = BaseResponseSchema(
            id=identifier,
            is_active=True,
            created_at=datetime(2024, 1, 1),
            updated_at=datetime(2024, 1, 1),
        )
        assert result.id == identifier
        assert isinstance(result.id, UUID)

    def test_unsubscripted_refuses_integer(self) -> None:
        with pytest.raises(ValidationError):
            BaseResponseSchema.model_validate(
                {
                    "id": 1,
                    "is_active": True,
                    "created_at": datetime(2024, 1, 1),
                    "updated_at": datetime(2024, 1, 1),
                }
            )

    def test_integer_id(self) -> None:
        result = IntResponseSchema(
            id=7,
            is_active=False,
            created_at=datetime(2024, 1, 1),
            updated_at=datetime(2024, 1, 1),
        )
        assert result.id == 7
        assert result.model_dump_json() == (
            '{"id":7,"is_active":false,'
            '"created_at":"2024-01-01T00:00:00Z",'
            '"updated_at":"2024-01-01T00:00:00Z"}'
        )

    def test_field_order_is_preserved(self) -> None:
        assert list(BaseResponseSchema.model_fields) == [
            "id",
            "is_active",
            "created_at",
            "updated_at",
        ]


class TestJsonSchema:
    def test_uuid_example_kept_when_unsubscripted(self) -> None:
        schema = BaseResponseSchema.model_json_schema()["properties"]["id"]
        assert schema["format"] == "uuid"
        assert schema["examples"] == ["123e4567-e89b-12d3-a456-426614174000"]

    def test_integer_id_gets_an_integer_example(self) -> None:
        schema = IntResponseSchema.model_json_schema()["properties"]["id"]
        assert schema["type"] == "integer"
        assert schema["examples"] == [1]

    def test_other_key_types_drop_the_uuid_example(self) -> None:
        schema = BaseResponseSchema[str].model_json_schema()["properties"]["id"]
        assert schema["type"] == "string"
        assert "examples" not in schema


class TestComposition:
    def test_mixins_compose_without_is_active(self) -> None:
        result = NoActiveFlagResponseSchema(
            id=1,
            created_at=datetime(2024, 1, 1),
            updated_at=datetime(2024, 1, 1),
        )
        assert "is_active" not in NoActiveFlagResponseSchema.model_fields
        assert result.created_at.tzinfo is not None

    def test_active_flag_mixin_alone(self) -> None:
        assert ActiveFlagSchemaMixin(is_active=True).is_active is True

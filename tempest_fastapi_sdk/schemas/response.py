"""Response schema base and composable field mixins surfaced to clients."""

from datetime import datetime
from typing import Generic
from uuid import UUID

from pydantic import Field, field_validator
from pydantic.config import JsonDict
from typing_extensions import TypeVar

from tempest_fastapi_sdk.schemas.base import BaseSchema
from tempest_fastapi_sdk.utils.datetime import to_utc

IdT = TypeVar("IdT", default=UUID)
"""Primary-key type parameter for response schemas, defaulting to ``UUID``."""

_UUID_ID_EXAMPLE: str = "123e4567-e89b-12d3-a456-426614174000"
"""OpenAPI example attached to ``id`` when it resolves to ``UUID``."""


def _fit_id_example(schema: JsonDict) -> None:
    """Keep the ``id`` example consistent with the key type it renders as.

    The field type is generic, but the schema linter
    (:func:`~tempest_fastapi_sdk.testing.schema_metadata_findings`)
    requires a static ``examples`` list, so the field declares the UUID
    example the unsubscripted schema always published. This hook swaps it
    for ``1`` when ``id`` renders as an integer and drops it for any other
    non-UUID key, so ``PrimaryKeySchemaMixin[int]`` never shows a UUID
    string next to ``"type": "integer"``.

    Args:
        schema (JsonDict): The JSON schema Pydantic generated for ``id``,
            mutated in place.
    """
    if schema.get("format") == "uuid":
        return
    if schema.get("type") == "integer":
        schema["examples"] = [1]
        return
    schema.pop("examples", None)


class PrimaryKeySchemaMixin(BaseSchema, Generic[IdT]):
    """Schema mixin exposing a generic ``id`` primary-key field.

    Defaults to ``UUID`` when unsubscripted so existing schemas keep their
    contract, and accepts any primary-key type (such as ``int`` or ``str``)
    via ``PrimaryKeySchemaMixin[int]``.

    Attributes:
        id (IdT): The unique identifier of the record.
    """

    id: IdT = Field(
        title="ID",
        description="The unique identifier of the record.",
        examples=[_UUID_ID_EXAMPLE],
        json_schema_extra=_fit_id_example,
    )


class ActiveFlagSchemaMixin(BaseSchema):
    """Schema mixin exposing the canonical ``is_active`` boolean flag.

    Pairs with :class:`~tempest_fastapi_sdk.db.model.ActiveFlagMixin` on
    the ORM side. Existing schemas whose tables omit ``is_active`` or give
    it different semantics can compose :class:`PrimaryKeySchemaMixin` and
    :class:`TimestampSchemaMixin` without this mixin.

    Attributes:
        is_active (bool): Whether the record is active.
    """

    is_active: bool = Field(
        title="Is Active",
        description="Whether the record is active.",
        examples=[True, False],
    )


class TimestampSchemaMixin(BaseSchema):
    """Schema mixin exposing UTC-normalized ``created_at`` and ``updated_at``.

    Both fields are normalized to timezone-aware UTC after validation via
    :func:`~tempest_fastapi_sdk.utils.datetime.to_utc`, so even ORM rows
    backed by :class:`~tempest_fastapi_sdk.db.model.NaiveTimestampMixin`
    (``TIMESTAMP WITHOUT TIME ZONE``) serialize on the wire with ``Z``.

    Attributes:
        created_at (datetime): Creation timestamp normalized to UTC.
        updated_at (datetime): Last-update timestamp normalized to UTC.
    """

    created_at: datetime = Field(
        title="Created At",
        description="The creation timestamp of the record (UTC).",
        examples=["2024-01-01T12:00:00Z"],
    )
    updated_at: datetime = Field(
        title="Updated At",
        description="The last update timestamp of the record (UTC).",
        examples=["2024-01-02T12:00:00Z"],
    )

    @field_validator("created_at", "updated_at", mode="after")
    @classmethod
    def _normalize_utc(cls, value: datetime) -> datetime:
        """Force every timestamp to be timezone-aware in UTC.

        Args:
            value (datetime): The incoming datetime value.

        Returns:
            datetime: The same instant expressed in UTC.
        """
        return to_utc(value)


class BaseResponseSchema(
    TimestampSchemaMixin,
    ActiveFlagSchemaMixin,
    PrimaryKeySchemaMixin[IdT],
    Generic[IdT],
):
    """Response schema with the four columns every ORM record carries.

    Composes :class:`PrimaryKeySchemaMixin`, :class:`ActiveFlagSchemaMixin`
    and :class:`TimestampSchemaMixin` in the base order that preserves
    Pydantic v2's field order (``id``, ``is_active``, ``created_at``,
    ``updated_at``).

    Unsubscripted ``BaseResponseSchema`` binds ``id`` to ``UUID`` — keeping
    every existing response schema unchanged. Services with integer (or
    string) primary keys subclass ``BaseResponseSchema[int]`` (or compose
    only the mixins their table actually carries).

    Attributes:
        id (IdT): The unique identifier of the record (``UUID`` by default).
        is_active (bool): Whether the record is active (soft-delete
            convention).
        created_at (datetime): The creation timestamp, normalized
            to UTC.
        updated_at (datetime): The last update timestamp, normalized
            to UTC.
    """


__all__: list[str] = [
    "ActiveFlagSchemaMixin",
    "BaseResponseSchema",
    "PrimaryKeySchemaMixin",
    "TimestampSchemaMixin",
]

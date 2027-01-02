"""The table that proves who accepted which text, and when."""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar
from uuid import UUID

from sqlalchemy import BigInteger, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from tempest_fastapi_sdk.db.datetime_type import UtcDateTime
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.db.user_id import UserIdType, user_id_column

KIND_MAX_LENGTH: int = 64
"""Longest document type."""

VERSION_MAX: int = 2_147_483_647
"""Highest version number: what an ``INTEGER`` column holds on PostgreSQL."""

IP_ADDRESS_MAX_LENGTH: int = 45
"""Longest textual IP address, an IPv4-mapped IPv6 one."""

USER_AGENT_MAX_LENGTH: int = 255
"""Characters of the ``User-Agent`` kept; the rest is cut."""


class BaseLegalAcceptanceModel(BaseModel):
    """Abstract acceptance: one user, one document type, one version.

    Unique over the three, which is what makes accepting twice, or twice at
    the same time, end in one row. The row is evidence: it is written once
    and never updated, so every column of it is in ``__readonly_columns__``.

    Attributes:
        user_id (UUID | int): FK to who accepted (set by subclass).
        kind (str): Document type.
        version (int): Version accepted.
        content_sha256 (str): SHA-256 of the exact text accepted, which
            ties the row to the text even if the file changes later.
        accepted_at (datetime): When.
        ip_address (str | None): Where from. ``None`` when unknown.
        user_agent (str | None): What with, cut to
            :data:`USER_AGENT_MAX_LENGTH`.
    """

    __abstract__ = True
    __readonly_columns__: ClassVar[frozenset[str]] = frozenset(
        {
            "user_id",
            "kind",
            "version",
            "content_sha256",
            "accepted_at",
            "ip_address",
            "user_agent",
        }
    )

    user_id: Mapped[UUID | int] = mapped_column(
        Uuid, nullable=False, doc="FK to who accepted (set by subclass)."
    )
    kind: Mapped[str] = mapped_column(
        String(KIND_MAX_LENGTH), nullable=False, doc="Document type."
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, doc="Version accepted."
    )
    content_sha256: Mapped[str] = mapped_column(
        String(64), nullable=False, doc="SHA-256 of the text accepted."
    )
    accepted_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, doc="When it was accepted."
    )
    ip_address: Mapped[str | None] = mapped_column(
        String(IP_ADDRESS_MAX_LENGTH),
        nullable=True,
        default=None,
        doc="Client address.",
    )
    user_agent: Mapped[str | None] = mapped_column(
        String(USER_AGENT_MAX_LENGTH),
        nullable=True,
        default=None,
        doc="Client User-Agent, cut to the column.",
    )

    @declared_attr.directive
    def __table_args__(cls) -> tuple[UniqueConstraint, ...]:  # noqa: N805
        """One acceptance per user, type and version.

        Returns:
            tuple[UniqueConstraint, ...]: The constraint.
        """
        return (
            UniqueConstraint(
                "user_id",
                "kind",
                "version",
                name=f"uq_{cls.__tablename__}_user_id_kind_version",
            ),
        )


class BaseUUIDLegalAcceptanceModel(BaseLegalAcceptanceModel):
    """:class:`BaseLegalAcceptanceModel` for a user table keyed by ``UUID``.

    Subclass it to declare ``user_id: Mapped[UUID]`` without a type checker
    reporting that the column narrows the base's ``UUID | int``.

    Attributes:
        user_id (UUID): FK to who accepted (set by subclass).
    """

    __abstract__ = True

    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        nullable=False,
        doc="FK to who accepted (set by subclass).",
    )


class BaseIntLegalAcceptanceModel(BaseLegalAcceptanceModel):
    """:class:`BaseLegalAcceptanceModel` for a user table keyed by ``int``.

    Subclass it to declare ``user_id: Mapped[int]`` without a type checker
    reporting that the column narrows the base's ``UUID | int``.

    Attributes:
        user_id (int): FK to who accepted (set by subclass).
    """

    __abstract__ = True

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        doc="FK to who accepted (set by subclass).",
    )


def make_legal_acceptance_model(
    *,
    user_table: str = "users",
    tablename: str = "legal_acceptances",
    class_name: str = "LegalAcceptanceModel",
    user_id_type: UserIdType = UUID,
    ondelete: str = "RESTRICT",
) -> type[BaseLegalAcceptanceModel]:
    """Build a concrete ``LegalAcceptanceModel`` subclass at runtime.

    Args:
        user_table (str): Table name of the concrete user model.
        tablename (str): ``__tablename__`` for the generated class.
        class_name (str): Python class name.
        user_id_type (UserIdType): The user primary key's type, ``UUID``
            or ``int``.
        ondelete (str): What deleting the user does. ``"RESTRICT"`` refuses
            while there is an acceptance, so the proof of consent is not
            lost by accident; ``"CASCADE"`` deletes it along.

    Returns:
        type[BaseLegalAcceptanceModel]: A concrete mapped class.
    """
    attrs: dict[str, object] = {
        "__tablename__": tablename,
        "user_id": user_id_column(
            user_table, user_id_type=user_id_type, ondelete=ondelete, index=False
        ),
        "__module__": __name__,
        "__qualname__": class_name,
    }
    return type(class_name, (BaseLegalAcceptanceModel,), attrs)


__all__: list[str] = [
    "IP_ADDRESS_MAX_LENGTH",
    "KIND_MAX_LENGTH",
    "USER_AGENT_MAX_LENGTH",
    "VERSION_MAX",
    "BaseIntLegalAcceptanceModel",
    "BaseLegalAcceptanceModel",
    "BaseUUIDLegalAcceptanceModel",
    "make_legal_acceptance_model",
]

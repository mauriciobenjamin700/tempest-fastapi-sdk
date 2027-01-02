"""The table behind invitations.

:class:`~tempest_fastapi_sdk.db.BaseUserTokenModel` keeps the links of an
account that already exists; an invitation is for somebody who may have none
yet, so it is addressed to an e-mail and carries what the service will need
when it is accepted. The project ships the concrete table, so the foreign key
to the inviter and ``__tablename__`` belong to its own metadata.
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Final, cast
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import (
    JSON,
    BigInteger,
    ForeignKey,
    String,
    Uuid,
    bindparam,
    case,
    literal_column,
)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, validates
from sqlalchemy.sql.elements import ColumnElement

from tempest_fastapi_sdk.core.enums import BaseStrEnum
from tempest_fastapi_sdk.db.datetime_type import UtcDateTime
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.db.user_id import UserIdType
from tempest_fastapi_sdk.db.user_model import BaseUserModel
from tempest_fastapi_sdk.utils.datetime import utcnow

EMAIL_MAX_LENGTH: Final[int] = 320
"""Longest invited address, the length of the user table's ``email``."""

_NOW_PARAMETER: Final[str] = "tempest_invitation_now"
"""Bind name of the current instant in the SQL form of ``status``. Fixed, so
the expression renders the same in a ``SELECT`` and in its ``GROUP BY``."""


class InvitationStatusEnum(BaseStrEnum):
    """Where an invitation stands. Computed on every read, never stored.

    Attributes:
        PENDING: Can be accepted.
        ACCEPTED: Was accepted, whatever happened to the row afterwards.
        CANCELLED: Was cancelled, or its ``is_active`` was turned off.
        EXPIRED: Reached ``expires_at`` without being accepted or cancelled.
    """

    PENDING = "pending"
    ACCEPTED = "accepted"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


def _status_literal(status: InvitationStatusEnum) -> ColumnElement[str]:
    """Render a status inline instead of as a bound parameter.

    Args:
        status (InvitationStatusEnum): The status.

    Returns:
        ColumnElement[str]: The quoted value.
    """
    return literal_column(f"'{status.value}'", String())


class BaseInvitationModel(BaseModel):
    """Abstract invitation: who was invited, by whom, and until when.

    The plaintext token is never stored; ``token_hash`` is in
    ``__secret_columns__`` too, which keeps it out of the admin panel and of
    audit snapshots.

    ``status`` is a hybrid property. On an instance it is computed in Python;
    on the class it is a SQL expression, so
    ``repository.paginate(filters={"status": "expired"})`` works and no job
    has to mark what expired.

    Attributes:
        email (str): Invited address, trimmed and lower-cased on every
            assignment, as in :class:`~tempest_fastapi_sdk.db.BaseUserModel`.
        token_hash (str): SHA-256 of the plaintext token. Unique.
        invited_by (UUID | int | None): Who invited (FK set by subclass).
            ``None`` when the system did, or that account was deleted.
        payload (dict[str, JsonValue]): What the service needs on accept,
            such as roles. Shown to nobody unless the service names the key
            in ``public_payload_keys``.
        expires_at (datetime): First instant it can no longer be accepted.
        accepted_at (datetime | None): When it was accepted.
        cancelled_at (datetime | None): When it was cancelled.
    """

    __abstract__ = True

    __secret_columns__: ClassVar[frozenset[str]] = frozenset({"token_hash"})
    __readonly_columns__: ClassVar[frozenset[str]] = frozenset(
        {"accepted_at", "cancelled_at"}
    )

    email: Mapped[str] = mapped_column(
        String(EMAIL_MAX_LENGTH),
        nullable=False,
        index=True,
        doc="Invited address, trimmed and lower-cased.",
    )
    token_hash: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        unique=True,
        doc="SHA-256 hash of the plaintext token.",
    )
    invited_by: Mapped[UUID | int | None] = mapped_column(
        Uuid,
        nullable=True,
        default=None,
        index=True,
        doc="Who invited (FK set by subclass); NULL for the system.",
    )
    payload: Mapped[dict[str, JsonValue]] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        doc="What the service needs when the invitation is accepted.",
    )
    expires_at: Mapped[datetime] = mapped_column(
        UtcDateTime,
        nullable=False,
        doc="First instant it can no longer be accepted.",
    )
    accepted_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime, nullable=True, default=None, doc="When it was accepted."
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime, nullable=True, default=None, doc="When it was cancelled."
    )

    @validates("email")
    def _normalize_email(self, _key: str, value: str) -> str:
        """Store the address in the form accounts are looked up by.

        Args:
            _key (str): Attribute name.
            value (str): The address as given.

        Returns:
            str: Trimmed and lower-cased.
        """
        return BaseUserModel.normalize_email(value)

    def status_at(self, now: datetime) -> InvitationStatusEnum:
        """Compute the status at an instant.

        Args:
            now (datetime): The instant, timezone-aware.

        Returns:
            InvitationStatusEnum: The status.
        """
        if self.accepted_at is not None:
            return InvitationStatusEnum.ACCEPTED
        if self.cancelled_at is not None or not self.is_active:
            return InvitationStatusEnum.CANCELLED
        if self.expires_at <= now:
            return InvitationStatusEnum.EXPIRED
        return InvitationStatusEnum.PENDING

    @hybrid_property
    def status(self) -> InvitationStatusEnum:
        """Return the status now.

        Returns:
            InvitationStatusEnum: The status.
        """
        return self.status_at(utcnow())

    @status.inplace.expression
    @classmethod
    def _status_expression(cls) -> ColumnElement[InvitationStatusEnum]:
        """Build the same rule in SQL.

        The instant is read when the statement runs, not when it is built,
        so a query kept at module level does not freeze the clock.

        Returns:
            ColumnElement[InvitationStatusEnum]: A ``CASE`` that yields the
            status value as text.
        """
        now = bindparam(_NOW_PARAMETER, callable_=utcnow, type_=UtcDateTime())
        expression = case(
            (
                cls.accepted_at.is_not(None),
                _status_literal(InvitationStatusEnum.ACCEPTED),
            ),
            (
                cls.cancelled_at.is_not(None) | cls.is_active.is_(False),
                _status_literal(InvitationStatusEnum.CANCELLED),
            ),
            (cls.expires_at <= now, _status_literal(InvitationStatusEnum.EXPIRED)),
            else_=_status_literal(InvitationStatusEnum.PENDING),
        )
        return cast("ColumnElement[InvitationStatusEnum]", expression)


class BaseUUIDInvitationModel(BaseInvitationModel):
    """:class:`BaseInvitationModel` for a user table keyed by ``UUID``.

    Subclass it to declare ``invited_by: Mapped[UUID | None]`` without a type checker
    reporting that the column narrows the base's ``UUID | int``.

    Attributes:
        invited_by (UUID | None): Who invited (FK set by subclass).
    """

    __abstract__ = True

    invited_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        nullable=True,
        default=None,
        index=True,
        doc="Who invited (FK set by subclass); NULL for the system.",
    )


class BaseIntInvitationModel(BaseInvitationModel):
    """:class:`BaseInvitationModel` for a user table keyed by ``int``.

    Subclass it to declare ``invited_by: Mapped[int | None]`` without a type checker
    reporting that the column narrows the base's ``UUID | int``.

    Attributes:
        invited_by (int | None): Who invited (FK set by subclass).
    """

    __abstract__ = True

    invited_by: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
        default=None,
        index=True,
        doc="Who invited (FK set by subclass); NULL for the system.",
    )


def make_invitation_model(
    *,
    user_table: str = "users",
    tablename: str = "invitations",
    class_name: str = "InvitationModel",
    user_id_type: UserIdType = UUID,
) -> type[BaseInvitationModel]:
    """Build a concrete ``InvitationModel`` subclass at runtime.

    ``invited_by`` references the user table with ``ON DELETE SET NULL``:
    deleting who invited keeps the invitation, pending ones included.

    Args:
        user_table (str): Table name of the concrete user model.
        tablename (str): ``__tablename__`` for the generated class.
        class_name (str): Python class name.
        user_id_type (UserIdType): The user primary key's type, ``UUID``
            or ``int``.

    Returns:
        type[BaseInvitationModel]: A concrete mapped class.
    """
    attrs: dict[str, object] = {
        "__tablename__": tablename,
        "invited_by": mapped_column(
            BigInteger if user_id_type is int else Uuid,
            ForeignKey(f"{user_table}.id", ondelete="SET NULL"),
            nullable=True,
            default=None,
            index=True,
        ),
        "__module__": __name__,
        "__qualname__": class_name,
    }
    return type(class_name, (BaseInvitationModel,), attrs)


__all__: list[str] = [
    "EMAIL_MAX_LENGTH",
    "BaseIntInvitationModel",
    "BaseInvitationModel",
    "BaseUUIDInvitationModel",
    "InvitationStatusEnum",
    "make_invitation_model",
]

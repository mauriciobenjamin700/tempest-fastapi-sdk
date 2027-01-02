"""The two tables behind discount coupons.

:class:`BaseCouponModel` holds the rules and how many uses are spent;
:class:`BaseCouponRedemptionModel` holds one row per use, kept after it is
released. The project ships the concrete tables, so foreign keys and
``__tablename__`` belong to its own metadata.
"""

from __future__ import annotations

import unicodedata
from datetime import datetime
from typing import ClassVar, Final
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, declared_attr, mapped_column, validates
from tempest_common.text import normalize_unicode

from tempest_fastapi_sdk.core.enums import BaseStrEnum
from tempest_fastapi_sdk.db.datetime_type import UtcDateTime
from tempest_fastapi_sdk.db.enums import enum_column
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.db.user_id import UserIdType, user_id_column

CODE_MAX_LENGTH: int = 64
"""Longest coupon code."""

REFERENCE_MAX_LENGTH: int = 64
"""Longest purchase reference. A UUID takes 36."""

FULL_DISCOUNT_BPS: int = 10_000
"""One hundred percent, in basis points."""

DEFAULT_CURRENCY: str = "BRL"
"""Currency of a coupon that does not name one."""

CURRENCY_PATTERN: str = r"^[A-Za-z]{3}$"
"""What a currency looks like: the three letters of ISO 4217."""

_INVISIBLE_CATEGORIES: Final[frozenset[str]] = frozenset({"Cc", "Cf", "Cs"})
"""Unicode categories a code never keeps: control characters, format
characters (zero-width space, byte order mark, soft hyphen) and lone
surrogates."""


class CouponDiscountKindEnum(BaseStrEnum):
    """What ``discount_value`` counts.

    Attributes:
        FIXED: Cents of the coupon's currency.
        PERCENT: Basis points: ``1000`` is 10%, ``1250`` is 12.5%.
    """

    FIXED = "fixed"
    PERCENT = "percent"


def normalize_coupon_code(code: str) -> str:
    """Return the form a code is stored and looked up in.

    People type codes from a poster and paste them from a chat, so case,
    surrounding spaces and characters nobody sees do not matter. Dropping
    control characters also keeps a ``NUL``, which PostgreSQL refuses in
    text, away from the database.

    The Unicode form is **NFKC**, not NFC. Both join an accent typed apart
    from its letter. NFKC also joins the compatibility forms: a code posted
    in the "bold" or full-width letters social networks are full of is found
    by whoever copies it. Counted over every code point of Unicode 15.0,
    1188 non-ASCII characters become ASCII letters or digits under NFKC and
    11 under NFC. The price is that ``10²`` and ``102``, or ``1ª`` and
    ``1A``, are one code: the second is refused as a duplicate when it is
    created. Letters of other scripts that merely look alike, such as a
    Greek tau, stay different under both.

    Args:
        code (str): The code as typed.

    Returns:
        str: Normalized, without invisible characters, trimmed and
        upper-cased.
    """
    visible = "".join(
        character
        for character in normalize_unicode(code, "NFKC")
        if unicodedata.category(character) not in _INVISIBLE_CATEGORIES
    )
    return normalize_unicode(visible.upper(), "NFKC").strip()


class BaseCouponModel(BaseModel):
    """Abstract coupon: one code and its rules.

    ``is_active`` turns the coupon off without losing its history.

    ``redeemed_count`` is in ``__readonly_columns__``: the admin panel shows
    it and takes no value for it, because a form saved while the coupon is
    selling would write back the count it was opened with.

    Attributes:
        code (str): Unique, normalized by :func:`normalize_coupon_code` on
            every assignment.
        discount_kind (CouponDiscountKindEnum): What ``discount_value``
            counts. Anything else is refused on assignment and by the
            database.
        discount_value (int): Cents or basis points, by ``discount_kind``.
        currency (str): ISO 4217 code of a fixed discount. A percentage
            applies to any currency.
        starts_at (datetime | None): First valid instant.
        ends_at (datetime | None): First instant it is no longer valid.
        max_redemptions (int | None): Uses in total. ``None`` is unlimited.
        max_redemptions_per_user (int | None): Uses per user. ``None`` is
            unlimited.
        redeemed_count (int): Uses currently spent. Written by
            :class:`~tempest_fastapi_sdk.coupons.CouponService` only.
    """

    __abstract__ = True

    __readonly_columns__: ClassVar[frozenset[str]] = frozenset({"redeemed_count"})

    code: Mapped[str] = mapped_column(
        String(CODE_MAX_LENGTH),
        nullable=False,
        unique=True,
        doc="The code, trimmed and upper-cased.",
    )
    discount_kind: Mapped[CouponDiscountKindEnum] = enum_column(
        CouponDiscountKindEnum,
        nullable=False,
        doc="percent or fixed.",
    )
    discount_value: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        doc="Basis points or cents, by discount_kind.",
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
        doc="ISO 4217 code of a fixed discount.",
    )
    starts_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime, nullable=True, default=None, doc="First valid instant."
    )
    ends_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime,
        nullable=True,
        default=None,
        doc="First instant it is no longer valid.",
    )
    max_redemptions: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=None, doc="Uses in total; NULL is unlimited."
    )
    max_redemptions_per_user: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=None, doc="Uses per user; NULL is unlimited."
    )
    redeemed_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
        doc="Uses currently spent.",
    )

    @validates("code")
    def _normalize_code(self, _key: str, value: str) -> str:
        """Store the code in the form it is looked up in.

        Args:
            _key (str): Attribute name.
            value (str): The code as given.

        Returns:
            str: The normalized code.
        """
        return normalize_coupon_code(value)

    @validates("discount_kind")
    def _check_discount_kind(self, _key: str, value: str) -> CouponDiscountKindEnum:
        """Refuse a kind that is neither percent nor fixed.

        Args:
            _key (str): Attribute name.
            value (str): The kind as given.

        Returns:
            CouponDiscountKindEnum: The member.

        Raises:
            ValueError: When there is no such kind.
        """
        return CouponDiscountKindEnum(value)

    @validates("currency")
    def _normalize_currency(self, _key: str, value: str) -> str:
        """Store the currency upper-cased, as ISO 4217 writes it.

        Args:
            _key (str): Attribute name.
            value (str): The currency as given.

        Returns:
            str: The upper-cased code.
        """
        return value.upper()

    @declared_attr.directive
    def __table_args__(cls) -> tuple[CheckConstraint, ...]:  # noqa: N805
        """Refuse a coupon no sale could honour, whoever writes the row.

        Returns:
            tuple[CheckConstraint, ...]: The checks.
        """
        return (
            CheckConstraint(
                "discount_value > 0 AND (discount_kind <> "
                f"'{CouponDiscountKindEnum.PERCENT.value}' "
                f"OR discount_value <= {FULL_DISCOUNT_BPS})",
                name="discount_value_range",
            ),
            CheckConstraint("redeemed_count >= 0", name="redeemed_count_positive"),
        )


class BaseCouponRedemptionModel(BaseModel):
    """Abstract redemption: one use of one coupon on one purchase.

    A purchase holds at most one redemption at a time, by a unique index
    over the rows that were not released. The released ones stay as history.

    Attributes:
        coupon_id (UUID): FK to the coupon (set by subclass).
        user_id (UUID | int): FK to who used it (set by subclass).
        reference_id (str): The purchase, in the application's ids.
        amount_cents (int): Price before the discount.
        discount_cents (int): What the coupon took off.
        currency (str): ISO 4217 code of both amounts.
        released_at (datetime | None): When the use was given back.
    """

    __abstract__ = True

    coupon_id: Mapped[UUID] = mapped_column(
        Uuid, nullable=False, doc="FK to the coupon (set by subclass)."
    )
    user_id: Mapped[UUID | int] = mapped_column(
        Uuid, nullable=False, doc="FK to who used it (set by subclass)."
    )
    reference_id: Mapped[str] = mapped_column(
        String(REFERENCE_MAX_LENGTH), nullable=False, doc="The purchase."
    )
    amount_cents: Mapped[int] = mapped_column(
        BigInteger, nullable=False, doc="Price before the discount."
    )
    discount_cents: Mapped[int] = mapped_column(
        BigInteger, nullable=False, doc="What the coupon took off."
    )
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, doc="ISO 4217 code of both amounts."
    )
    released_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime,
        nullable=True,
        default=None,
        doc="When the use was given back; NULL while spent.",
    )

    @declared_attr.directive
    def __table_args__(cls) -> tuple[Index | CheckConstraint, ...]:  # noqa: N805
        """One live redemption per purchase, and the per-user count.

        Returns:
            tuple[Index | CheckConstraint, ...]: Indexes and checks.
        """
        table = cls.__tablename__
        live = text("released_at IS NULL")
        return (
            Index(
                f"uq_{table}_live_reference_id",
                "reference_id",
                unique=True,
                postgresql_where=live,
                sqlite_where=live,
            ),
            Index(f"ix_{table}_coupon_id_user_id", "coupon_id", "user_id"),
            CheckConstraint(
                "discount_cents >= 0 AND discount_cents <= amount_cents",
                name="discount_within_amount",
            ),
        )


class BaseUUIDCouponRedemptionModel(BaseCouponRedemptionModel):
    """:class:`BaseCouponRedemptionModel` for a user table keyed by ``UUID``.

    Subclass it to declare ``user_id: Mapped[UUID]`` without a type checker
    reporting that the column narrows the base's ``UUID | int``.

    Attributes:
        user_id (UUID): FK to who used it (set by subclass).
    """

    __abstract__ = True

    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        nullable=False,
        doc="FK to who used it (set by subclass).",
    )


class BaseIntCouponRedemptionModel(BaseCouponRedemptionModel):
    """:class:`BaseCouponRedemptionModel` for a user table keyed by ``int``.

    Subclass it to declare ``user_id: Mapped[int]`` without a type checker
    reporting that the column narrows the base's ``UUID | int``.

    Attributes:
        user_id (int): FK to who used it (set by subclass).
    """

    __abstract__ = True

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        doc="FK to who used it (set by subclass).",
    )


def make_coupon_model(
    *,
    tablename: str = "coupons",
    class_name: str = "CouponModel",
) -> type[BaseCouponModel]:
    """Build a concrete ``CouponModel`` subclass at runtime.

    Args:
        tablename (str): ``__tablename__`` for the generated class.
        class_name (str): Python class name.

    Returns:
        type[BaseCouponModel]: A concrete mapped class.
    """
    attrs: dict[str, object] = {
        "__tablename__": tablename,
        "__module__": __name__,
        "__qualname__": class_name,
    }
    return type(class_name, (BaseCouponModel,), attrs)


def make_coupon_redemption_model(
    *,
    user_table: str = "users",
    coupon_table: str = "coupons",
    tablename: str = "coupon_redemptions",
    class_name: str = "CouponRedemptionModel",
    user_id_type: UserIdType = UUID,
) -> type[BaseCouponRedemptionModel]:
    """Build a concrete ``CouponRedemptionModel`` subclass at runtime.

    A coupon with redemptions cannot be deleted (``ON DELETE RESTRICT``);
    turn it off with ``is_active``. Deleting a user deletes their
    redemptions and leaves ``redeemed_count`` alone: the use was spent.

    Args:
        user_table (str): Table name of the concrete user model.
        coupon_table (str): Table name of the concrete coupon model.
        tablename (str): ``__tablename__`` for the generated class.
        class_name (str): Python class name.
        user_id_type (UserIdType): The user primary key's type, ``UUID``
            or ``int``.

    Returns:
        type[BaseCouponRedemptionModel]: A concrete mapped class.
    """
    attrs: dict[str, object] = {
        "__tablename__": tablename,
        "coupon_id": mapped_column(
            Uuid, ForeignKey(f"{coupon_table}.id", ondelete="RESTRICT"), nullable=False
        ),
        "user_id": user_id_column(user_table, user_id_type=user_id_type),
        "__module__": __name__,
        "__qualname__": class_name,
    }
    return type(class_name, (BaseCouponRedemptionModel,), attrs)


__all__: list[str] = [
    "CODE_MAX_LENGTH",
    "CURRENCY_PATTERN",
    "DEFAULT_CURRENCY",
    "FULL_DISCOUNT_BPS",
    "REFERENCE_MAX_LENGTH",
    "BaseCouponModel",
    "BaseCouponRedemptionModel",
    "BaseIntCouponRedemptionModel",
    "BaseUUIDCouponRedemptionModel",
    "CouponDiscountKindEnum",
    "make_coupon_model",
    "make_coupon_redemption_model",
    "normalize_coupon_code",
]

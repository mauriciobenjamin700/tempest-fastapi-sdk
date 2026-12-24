"""Value and wire types of the coupon module."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from pydantic import Field, JsonValue

from tempest_fastapi_sdk.core.enums import BaseStrEnum
from tempest_fastapi_sdk.coupons.models import (
    CODE_MAX_LENGTH,
    CURRENCY_PATTERN,
    DEFAULT_CURRENCY,
)
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.schemas.base import BaseSchema


class CouponRejectionEnum(BaseStrEnum):
    """Why a coupon does not apply.

    A project's own rule adds its own strings to these.

    Attributes:
        CURRENCY_MISMATCH: A fixed discount in another currency.
        EXHAUSTED: Every use in total is spent.
        EXPIRED: Past ``ends_at``.
        INACTIVE: Turned off.
        NOT_FOUND: No coupon has this code.
        NOTHING_TO_DISCOUNT: The discount comes to zero cents, so using the
            coupon would spend it for nothing.
        NOT_STARTED: Before ``starts_at``.
        OUT_OF_SCOPE: Does not cover what is being bought. Never set by the
            SDK: it is there for the project's rule.
        USER_LIMIT_REACHED: This user spent all of theirs.
    """

    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
    EXHAUSTED = "EXHAUSTED"
    EXPIRED = "EXPIRED"
    INACTIVE = "INACTIVE"
    NOT_FOUND = "NOT_FOUND"
    NOTHING_TO_DISCOUNT = "NOTHING_TO_DISCOUNT"
    NOT_STARTED = "NOT_STARTED"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    USER_LIMIT_REACHED = "USER_LIMIT_REACHED"


@dataclass(frozen=True, slots=True)
class CouponPurchase:
    """What a coupon is being applied to, as a project's rule sees it.

    Attributes:
        user_id (UserId): Who is buying.
        amount_cents (int): Price before the discount.
        currency (str): ISO 4217 code of the price.
        context (Mapping[str, JsonValue]): Whatever the caller passed about
            the purchase, such as the plan or the product.
        reference_id (str | None): The purchase being paid, on a claim. A
            rule that counts the buyer's orders leaves this one out, since
            it is usually written before the claim. ``None`` on a quote.
    """

    user_id: UserId
    amount_cents: int
    currency: str = DEFAULT_CURRENCY
    context: Mapping[str, JsonValue] = field(default_factory=dict)
    reference_id: str | None = None


class CouponQuoteSchema(BaseSchema):
    """What a coupon would do to a price.

    Attributes:
        code (str): The code, normalized.
        amount_cents (int): Price before the discount.
        discount_cents (int): What comes off; zero when refused.
        total_cents (int): What is left to pay.
        currency (str): ISO 4217 code of the price.
        rejection (str | None): Why it does not apply, or ``None``.
    """

    code: str = Field(title="Code", description="The code, normalized.")
    amount_cents: int = Field(
        ge=0, title="Price", description="Cents before the discount.", examples=[5000]
    )
    discount_cents: int = Field(
        ge=0, title="Discount", description="Cents taken off.", examples=[500]
    )
    total_cents: int = Field(
        ge=0, title="Total", description="Cents left to pay.", examples=[4500]
    )
    currency: str = Field(
        title="Currency", description="ISO 4217 code.", examples=["BRL"]
    )
    rejection: str | None = Field(
        default=None,
        title="Rejection",
        description="Why the coupon does not apply; null when it does.",
        examples=[None, "EXPIRED"],
    )


class CouponQuoteRequestSchema(BaseSchema):
    """What the quote route takes.

    Attributes:
        code (str): The code as typed.
        amount_cents (int): Price before the discount.
        currency (str): ISO 4217 code of the price.
        context (dict[str, JsonValue]): About the purchase, for the
            project's rule.
    """

    code: str = Field(
        min_length=1,
        max_length=CODE_MAX_LENGTH,
        title="Code",
        description="The code as typed.",
        examples=["WELCOME10"],
    )
    amount_cents: int = Field(
        ge=0, title="Price", description="Cents before the discount.", examples=[5000]
    )
    currency: str = Field(
        default=DEFAULT_CURRENCY,
        pattern=CURRENCY_PATTERN,
        title="Currency",
        description="ISO 4217 code of the price.",
        examples=["BRL"],
    )
    context: dict[str, JsonValue] = Field(
        default_factory=dict,
        title="Context",
        description="About the purchase, for the application's rule.",
        examples=[{}, {"plan": "annual"}],
    )


class CouponRedemptionSchema(BaseSchema):
    """One use of a coupon.

    Attributes:
        id (UUID): The redemption.
        coupon_id (UUID): The coupon.
        code (str): Its code.
        user_id (UUID | int): Who used it.
        reference_id (str): The purchase.
        amount_cents (int): Price before the discount.
        discount_cents (int): What came off.
        currency (str): ISO 4217 code of both amounts.
        created_at (datetime): When it was spent.
    """

    id: UUID = Field(title="Id", description="The redemption.")
    coupon_id: UUID = Field(title="Coupon", description="The coupon.")
    code: str = Field(title="Code", description="The coupon's code.")
    user_id: UUID | int = Field(title="User", description="Who used it.")
    reference_id: str = Field(title="Purchase", description="The purchase.")
    amount_cents: int = Field(
        title="Price", description="Cents before the discount.", examples=[5000]
    )
    discount_cents: int = Field(
        title="Discount", description="Cents taken off.", examples=[500]
    )
    currency: str = Field(
        title="Currency", description="ISO 4217 code.", examples=["BRL"]
    )
    created_at: datetime = Field(title="At", description="When it was spent.")

    @property
    def total_cents(self) -> int:
        """Return what is left to pay.

        Returns:
            int: Cents after the discount.
        """
        return self.amount_cents - self.discount_cents


__all__: list[str] = [
    "CouponPurchase",
    "CouponQuoteRequestSchema",
    "CouponQuoteSchema",
    "CouponRedemptionSchema",
    "CouponRejectionEnum",
]

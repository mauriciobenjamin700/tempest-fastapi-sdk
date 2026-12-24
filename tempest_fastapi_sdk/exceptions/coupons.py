"""Exceptions raised by :mod:`tempest_fastapi_sdk.coupons`."""

from tempest_fastapi_sdk.exceptions.base import AppException


class CouponRejectedException(AppException):
    """Raised when a coupon cannot be spent on a purchase.

    ``details["rejection"]`` is the same reason a quote reports: a
    :class:`~tempest_fastapi_sdk.coupons.CouponRejectionEnum` value, or the
    project's own when its rule refused. Nothing was spent.
    """

    status_code: int = 409
    message: str = "This coupon cannot be used on this purchase"
    code: str = "COUPON_REJECTED"


class CouponReferenceConflictException(AppException):
    """Raised when a purchase already holds a different redemption.

    Another coupon, another user or another amount on the same reference.
    Release the purchase first: granting a second discount, or keeping one
    computed over another amount, is how a discount passes the price.
    """

    status_code: int = 409
    message: str = "This purchase already has a coupon applied"
    code: str = "COUPON_REFERENCE_CONFLICT"


__all__: list[str] = [
    "CouponReferenceConflictException",
    "CouponRejectedException",
]

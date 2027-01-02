"""Discount coupons: percentage or fixed, with a window and limits.

* :func:`make_coupon_model` / :func:`make_coupon_redemption_model` — the
  two tables; the user key is a ``UUID`` or an ``int``;
* :class:`CouponService` — :meth:`~CouponService.evaluate` quotes and never
  raises for a business rule, :meth:`~CouponService.claim` spends a use
  under the coupon's row lock inside the caller's transaction, and
  :meth:`~CouponService.release` gives it back once;
* :class:`CouponRule` — the project's own condition, such as which plan a
  coupon covers;
* :func:`make_coupons_router` — the quote behind the checkout's code field.

Money is whole cents and a percentage is basis points.

Re-exports use the PEP 484 ``from x import Y as Y`` form combined with
``__all__`` so every type-checker accepts them.
"""

from tempest_fastapi_sdk.coupons.models import BaseCouponModel as BaseCouponModel
from tempest_fastapi_sdk.coupons.models import (
    BaseCouponRedemptionModel as BaseCouponRedemptionModel,
)
from tempest_fastapi_sdk.coupons.models import (
    BaseIntCouponRedemptionModel as BaseIntCouponRedemptionModel,
)
from tempest_fastapi_sdk.coupons.models import (
    BaseUUIDCouponRedemptionModel as BaseUUIDCouponRedemptionModel,
)
from tempest_fastapi_sdk.coupons.models import (
    CouponDiscountKindEnum as CouponDiscountKindEnum,
)
from tempest_fastapi_sdk.coupons.models import make_coupon_model as make_coupon_model
from tempest_fastapi_sdk.coupons.models import (
    make_coupon_redemption_model as make_coupon_redemption_model,
)
from tempest_fastapi_sdk.coupons.models import (
    normalize_coupon_code as normalize_coupon_code,
)
from tempest_fastapi_sdk.coupons.router import (
    make_coupons_router as make_coupons_router,
)
from tempest_fastapi_sdk.coupons.schemas import CouponPurchase as CouponPurchase
from tempest_fastapi_sdk.coupons.schemas import (
    CouponQuoteRequestSchema as CouponQuoteRequestSchema,
)
from tempest_fastapi_sdk.coupons.schemas import CouponQuoteSchema as CouponQuoteSchema
from tempest_fastapi_sdk.coupons.schemas import (
    CouponRedemptionSchema as CouponRedemptionSchema,
)
from tempest_fastapi_sdk.coupons.schemas import (
    CouponRejectionEnum as CouponRejectionEnum,
)
from tempest_fastapi_sdk.coupons.service import CouponRule as CouponRule
from tempest_fastapi_sdk.coupons.service import CouponService as CouponService
from tempest_fastapi_sdk.coupons.service import (
    coupon_discount_cents as coupon_discount_cents,
)

__all__: list[str] = [
    "BaseCouponModel",
    "BaseCouponRedemptionModel",
    "BaseIntCouponRedemptionModel",
    "BaseUUIDCouponRedemptionModel",
    "CouponDiscountKindEnum",
    "CouponPurchase",
    "CouponQuoteRequestSchema",
    "CouponQuoteSchema",
    "CouponRedemptionSchema",
    "CouponRejectionEnum",
    "CouponRule",
    "CouponService",
    "coupon_discount_cents",
    "make_coupon_model",
    "make_coupon_redemption_model",
    "make_coupons_router",
    "normalize_coupon_code",
]

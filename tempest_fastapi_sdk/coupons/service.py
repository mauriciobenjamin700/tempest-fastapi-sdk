"""Quote, spend and give back coupon uses.

Reading and spending are separate on purpose. :meth:`CouponService.evaluate`
answers the checkout screen and never raises for a business rule.
:meth:`CouponService.claim` spends the use, and trusts nothing the quote
said: it takes the coupon's row lock first and checks every rule again
under it, which is what stops two buyers from taking the last use.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Mapping
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Any, Generic, Protocol
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from typing_extensions import TypeVar

from tempest_fastapi_sdk.coupons.models import (
    CURRENCY_PATTERN,
    DEFAULT_CURRENCY,
    FULL_DISCOUNT_BPS,
    REFERENCE_MAX_LENGTH,
    BaseCouponModel,
    CouponDiscountKindEnum,
    normalize_coupon_code,
)
from tempest_fastapi_sdk.coupons.schemas import (
    CouponPurchase,
    CouponQuoteSchema,
    CouponRedemptionSchema,
    CouponRejectionEnum,
)
from tempest_fastapi_sdk.db.repository import BaseRepository
from tempest_fastapi_sdk.db.transaction import savepoint, transaction
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.exceptions.coupons import (
    CouponReferenceConflictException,
    CouponRejectedException,
)
from tempest_fastapi_sdk.utils.datetime import utcnow

if TYPE_CHECKING:
    from pydantic import JsonValue

CouponModelT = TypeVar("CouponModelT", bound=BaseCouponModel, default=BaseCouponModel)
"""Concrete :class:`BaseCouponModel` a service works on."""

CouponModelT_contra = TypeVar(
    "CouponModelT_contra", bound=BaseCouponModel, contravariant=True
)
"""Coupon a rule reads."""


class CouponRule(Protocol[CouponModelT_contra]):
    """The project's own condition: scope, first purchase, minimum price."""

    def __call__(
        self,
        session: AsyncSession,
        coupon: CouponModelT_contra,
        purchase: CouponPurchase,
        /,
    ) -> Awaitable[str | None]:
        """Decide whether the coupon covers the purchase.

        Runs last, on the quote and again on the claim, where ``session``
        is the caller's transaction and ``purchase.reference_id`` is the
        purchase being paid.

        On the claim **this** coupon's row is locked, so two claims of the
        same coupon never run the rule at the same time. A claim of another
        coupon does: a rule about the buyer, such as a first purchase, has
        to lock the buyer's row itself.

        Args:
            session (AsyncSession): The service's session. Read and lock,
                do not write.
            coupon (CouponModelT_contra): The coupon.
            purchase (CouponPurchase): What is being bought.

        Returns:
            Awaitable[str | None]: ``None`` when it applies, otherwise the
            reason: a :class:`CouponRejectionEnum` value or the project's
            own word.
        """
        ...


def coupon_discount_cents(
    kind: CouponDiscountKindEnum | str, value: int, amount_cents: int
) -> int:
    """Compute a discount in whole cents, never above the price.

    A percentage rounds **down** to the cent: 10% of 99 cents is 9.

    Args:
        kind (CouponDiscountKindEnum | str): What ``value`` counts.
        value (int): Basis points or cents, by ``kind``.
        amount_cents (int): The price.

    Returns:
        int: Cents to take off.

    Raises:
        ValueError: When ``kind`` is not a :class:`CouponDiscountKindEnum`
            value.
    """
    if CouponDiscountKindEnum(kind) is CouponDiscountKindEnum.PERCENT:
        discount = amount_cents * value // FULL_DISCOUNT_BPS
    else:
        discount = value
    return min(discount, amount_cents)


class _AlreadyHeld(Exception):  # noqa: N818
    """Unwind a claim whose purchase already holds a redemption.

    Attributes:
        held (CouponRedemptionSchema): The redemption, read under the
            coupon's lock. Undoing the claim drops that lock, and a release
            waiting for it may win before anything is read again.
    """

    def __init__(self, held: CouponRedemptionSchema) -> None:
        """Carry the redemption out of the savepoint.

        Args:
            held (CouponRedemptionSchema): The redemption found.
        """
        super().__init__()
        self.held: CouponRedemptionSchema = held


class CouponService(Generic[CouponModelT]):
    """Quote, claim and release coupon uses.

    Both repositories share one session, and every write joins the
    caller's :func:`~tempest_fastapi_sdk.db.transaction.transaction` block:
    the use is spent when the order commits and given back when it rolls
    back. Without a block, each call commits on its own.

    Attributes:
        coupons (BaseRepository[CouponModelT]): Coupon data access.
        redemptions (BaseRepository[Any]): Redemption data access.
    """

    def __init__(
        self,
        *,
        coupons: BaseRepository[CouponModelT],
        redemptions: BaseRepository[Any],
        rule: CouponRule[CouponModelT] | None = None,
    ) -> None:
        """Initialize the service.

        Args:
            coupons (BaseRepository[CouponModelT]): Repository of the
                concrete coupon.
            redemptions (BaseRepository[Any]): Repository of the concrete
                :class:`BaseCouponRedemptionModel`.
            rule (CouponRule[CouponModelT] | None): The project's own
                condition, such as which plan a coupon covers.

        Raises:
            ValueError: When the repositories do not share a session.
        """
        if coupons.session is not redemptions.session:
            raise ValueError("coupons and redemptions must share one session")
        self.coupons: BaseRepository[CouponModelT] = coupons
        self.redemptions: BaseRepository[Any] = redemptions
        self._rule: CouponRule[CouponModelT] | None = rule

    @property
    def _session(self) -> AsyncSession:
        """Return the session both repositories share.

        Returns:
            AsyncSession: The session.
        """
        session: AsyncSession = self.coupons.session
        return session

    async def evaluate(
        self,
        code: str,
        *,
        user_id: UserId,
        amount_cents: int,
        currency: str = DEFAULT_CURRENCY,
        context: Mapping[str, JsonValue] | None = None,
    ) -> CouponQuoteSchema:
        """Say what a coupon would do to a price, spending nothing.

        A quote is not a reservation: between it and the claim another
        buyer may take the last use.

        Args:
            code (str): The code as typed.
            user_id (UserId): Who is buying.
            amount_cents (int): Price before the discount.
            currency (str): ISO 4217 code of the price.
            context (Mapping[str, JsonValue] | None): About the purchase,
                for the project's rule.

        Returns:
            CouponQuoteSchema: The discount, or the ``rejection`` with zero
            discount.

        Raises:
            ValueError: When ``amount_cents`` is negative or ``currency`` is
                not three letters. No business rule raises.
        """
        purchase = _purchase(user_id, amount_cents, currency, context)
        normalized = normalize_coupon_code(code)
        coupon = await self._session.scalar(
            select(self.coupons.model)
            .where(self.coupons.model.code == normalized)
            .execution_options(populate_existing=True)
        )
        rejection, discount = await self._decide(
            coupon, purchase, used=coupon.redeemed_count if coupon is not None else 0
        )
        return CouponQuoteSchema(
            code=normalized,
            amount_cents=amount_cents,
            discount_cents=discount,
            total_cents=amount_cents - discount,
            currency=purchase.currency,
            rejection=rejection,
        )

    async def claim(
        self,
        code: str,
        *,
        user_id: UserId,
        reference_id: str | UUID,
        amount_cents: int,
        currency: str = DEFAULT_CURRENCY,
        context: Mapping[str, JsonValue] | None = None,
    ) -> CouponRedemptionSchema:
        """Spend one use of a coupon on a purchase.

        Joins the caller's transaction. The coupon's row stays locked until
        that transaction ends, so two purchases with the same coupon wait
        for each other: claim late in the block, close to the commit.

        Repeating the same claim returns the first redemption and spends
        nothing.

        Args:
            code (str): The code as typed.
            user_id (UserId): Who is buying.
            reference_id (str | UUID): The purchase, at most 64 characters.
            amount_cents (int): Price before the discount. The server's own
                number, never the one the client sent.
            currency (str): ISO 4217 code of the price.
            context (Mapping[str, JsonValue] | None): About the purchase,
                for the project's rule.

        Returns:
            CouponRedemptionSchema: The redemption, with the discount to
            charge.

        Raises:
            CouponRejectedException: When the coupon does not apply. Only
                the claim is undone: the caller may catch it and go on
                without the discount.
            CouponReferenceConflictException: When the purchase already
                holds a redemption with another coupon, user, amount or
                currency.
            ValueError: When ``amount_cents`` is negative, ``currency`` is
                not three letters or ``reference_id`` is too long.
        """
        reference = str(reference_id)
        if len(reference) > REFERENCE_MAX_LENGTH:
            raise ValueError(
                f"reference_id must have at most {REFERENCE_MAX_LENGTH} characters"
            )
        purchase = _purchase(user_id, amount_cents, currency, context, reference)
        normalized = normalize_coupon_code(code)
        async with transaction(self._session):
            try:
                async with savepoint(self._session):
                    return await self._spend(normalized, reference, purchase)
            except _AlreadyHeld as found:
                held = found.held
            except IntegrityError:
                rival = await self._held(reference)
                if rival is None:
                    raise
                held = rival
        if (held.code, held.user_id, held.amount_cents, held.currency) != (
            normalized,
            user_id,
            amount_cents,
            purchase.currency,
        ):
            raise CouponReferenceConflictException(details={"code": held.code})
        return held

    async def release(self, reference_id: str | UUID) -> bool:
        """Give back the use a purchase spent.

        For a purchase that expired or was cancelled. Joins the caller's
        transaction. The redemption is kept, marked as released, and the
        same purchase may claim a coupon again.

        When another transaction is replacing the redemption (a ``release``
        and a new ``claim`` to change the price), this waits for it and
        gives back the new one.

        Args:
            reference_id (str | UUID): The purchase.

        Returns:
            bool: ``True`` when a use was given back; ``False`` when the
            purchase holds none, which includes the second call.
        """
        reference = str(reference_id)
        coupon = self.coupons.model
        async with transaction(self._session):
            coupon_id = await self._mark_released(reference)
            while coupon_id is None:
                if await self._held(reference) is None:
                    return False
                coupon_id = await self._mark_released(reference)
            await self._session.execute(
                update(coupon)
                .where(coupon.id == coupon_id)
                .values(
                    redeemed_count=coupon.redeemed_count - 1,
                    updated_at=coupon.updated_at,
                )
                .execution_options(synchronize_session=False)
            )
        return True

    async def _mark_released(self, reference: str) -> UUID | None:
        """Mark the live redemption of a purchase as released.

        On PostgreSQL the ``UPDATE`` looks for rows as of its start. After
        waiting for a transaction that replaced the redemption, it finds the
        old row released and does not see the new one, so ``None`` is not
        proof that the purchase holds nothing.

        Args:
            reference (str): The purchase.

        Returns:
            UUID | None: The coupon to give the use back to.
        """
        redemption = self.redemptions.model
        coupon_id: UUID | None = await self._session.scalar(
            update(redemption)
            .where(
                redemption.reference_id == reference,
                redemption.released_at.is_(None),
            )
            .values(released_at=utcnow())
            .returning(redemption.coupon_id)
            .execution_options(synchronize_session=False)
        )
        return coupon_id

    async def _spend(
        self, code: str, reference: str, purchase: CouponPurchase
    ) -> CouponRedemptionSchema:
        """Take the row lock, check every rule and write the redemption.

        The ``UPDATE`` comes before any check because it is what locks the
        row, on PostgreSQL and on SQLite alike. The use it counts is undone
        by the savepoint around this method whenever it raises.

        It writes ``updated_at`` back unchanged: a sale is not an edit, and
        the admin panel refuses a form whose row moved since it was opened.

        Args:
            code (str): The normalized code.
            reference (str): The purchase.
            purchase (CouponPurchase): What is being bought.

        Returns:
            CouponRedemptionSchema: The redemption.

        Raises:
            CouponRejectedException: When the coupon does not apply.
            _AlreadyHeld: When the purchase holds a redemption, seen now
                that no other claim of this coupon can be half-way.
            IntegrityError: When a claim of **another** coupon for the same
                purchase won the race.
        """
        model = self.coupons.model
        coupon = await self._session.scalar(
            update(model)
            .where(model.code == code)
            .values(
                redeemed_count=model.redeemed_count + 1, updated_at=model.updated_at
            )
            .returning(model)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        held = await self._held(reference)
        if held is not None:
            raise _AlreadyHeld(held)
        rejection, discount = await self._decide(
            coupon,
            purchase,
            used=coupon.redeemed_count - 1 if coupon is not None else 0,
        )
        if coupon is None or rejection is not None:
            raise CouponRejectedException(
                details={"code": code, "rejection": rejection}
            )
        row = self.redemptions.model(
            coupon_id=coupon.id,
            user_id=purchase.user_id,
            reference_id=reference,
            amount_cents=purchase.amount_cents,
            discount_cents=discount,
            currency=purchase.currency,
        )
        self._session.add(row)
        await self._session.flush()
        return CouponRedemptionSchema(
            id=row.id,
            coupon_id=coupon.id,
            code=code,
            user_id=purchase.user_id,
            reference_id=reference,
            amount_cents=purchase.amount_cents,
            discount_cents=discount,
            currency=purchase.currency,
            created_at=row.created_at,
        )

    async def _held(self, reference: str) -> CouponRedemptionSchema | None:
        """Read the redemption a purchase currently holds.

        Args:
            reference (str): The purchase.

        Returns:
            CouponRedemptionSchema | None: The live redemption.
        """
        redemption = self.redemptions.model
        coupon = self.coupons.model
        found = (
            (
                await self._session.execute(
                    select(
                        redemption.id,
                        redemption.coupon_id,
                        coupon.code,
                        redemption.user_id,
                        redemption.reference_id,
                        redemption.amount_cents,
                        redemption.discount_cents,
                        redemption.currency,
                        redemption.created_at,
                    )
                    .join(coupon, coupon.id == redemption.coupon_id)
                    .where(
                        redemption.reference_id == reference,
                        redemption.released_at.is_(None),
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        return None if found is None else CouponRedemptionSchema(**found)

    async def _decide(
        self, coupon: CouponModelT | None, purchase: CouponPurchase, *, used: int
    ) -> tuple[str | None, int]:
        """Apply every rule, the project's last.

        Args:
            coupon (CouponModelT | None): The coupon, if the code exists.
            purchase (CouponPurchase): What is being bought.
            used (int): Uses spent before this one.

        Returns:
            tuple[str | None, int]: The rejection and the discount; one of
            the two is empty.
        """
        if coupon is None:
            return CouponRejectionEnum.NOT_FOUND.value, 0
        fixed = coupon.discount_kind is CouponDiscountKindEnum.FIXED
        discount = coupon_discount_cents(
            coupon.discount_kind, coupon.discount_value, purchase.amount_cents
        )
        rejection = _window_rejection(coupon, utcnow())
        limit, per_user = coupon.max_redemptions, coupon.max_redemptions_per_user
        if rejection is not None:
            return rejection, 0
        if limit is not None and used >= limit:
            return CouponRejectionEnum.EXHAUSTED.value, 0
        if (
            per_user is not None
            and await self._used_by(coupon.id, purchase.user_id) >= per_user
        ):
            return CouponRejectionEnum.USER_LIMIT_REACHED.value, 0
        if fixed and coupon.currency != purchase.currency:
            return CouponRejectionEnum.CURRENCY_MISMATCH.value, 0
        if discount == 0:
            return CouponRejectionEnum.NOTHING_TO_DISCOUNT.value, 0
        if self._rule is not None:
            refused = await self._rule(self._session, coupon, purchase)
            if refused is not None:
                return refused.value if isinstance(refused, Enum) else refused, 0
        return None, discount

    async def _used_by(self, coupon_id: UUID, user_id: UserId) -> int:
        """Count the uses one user currently has of a coupon.

        Args:
            coupon_id (UUID): The coupon.
            user_id (UserId): The user.

        Returns:
            int: Redemptions not released.
        """
        redemption = self.redemptions.model
        return (
            await self._session.scalar(
                select(func.count())
                .select_from(redemption)
                .where(
                    redemption.coupon_id == coupon_id,
                    redemption.user_id == user_id,
                    redemption.released_at.is_(None),
                )
            )
            or 0
        )


def _purchase(
    user_id: UserId,
    amount_cents: int,
    currency: str,
    context: Mapping[str, JsonValue] | None,
    reference: str | None = None,
) -> CouponPurchase:
    """Build the purchase, refusing a price that is a bug.

    Args:
        user_id (UserId): Who is buying.
        amount_cents (int): The price.
        currency (str): ISO 4217 code.
        context (Mapping[str, JsonValue] | None): About the purchase.
        reference (str | None): The purchase's id, on a claim.

    Returns:
        CouponPurchase: The purchase.

    Raises:
        ValueError: When the price is negative or the currency is not three
            letters.
    """
    if amount_cents < 0:
        raise ValueError("amount_cents must be >= 0")
    if re.fullmatch(CURRENCY_PATTERN, currency) is None:
        raise ValueError(f"currency must be an ISO 4217 code, got {currency!r}")
    return CouponPurchase(
        user_id=user_id,
        amount_cents=amount_cents,
        currency=currency.upper(),
        context=dict(context or {}),
        reference_id=reference,
    )


def _window_rejection(coupon: BaseCouponModel, now: datetime) -> str | None:
    """Check the switch and the validity window.

    Args:
        coupon (BaseCouponModel): The coupon.
        now (datetime): The current instant.

    Returns:
        str | None: The rejection, if any.
    """
    if not coupon.is_active:
        return CouponRejectionEnum.INACTIVE.value
    if coupon.starts_at is not None and now < coupon.starts_at:
        return CouponRejectionEnum.NOT_STARTED.value
    if coupon.ends_at is not None and now >= coupon.ends_at:
        return CouponRejectionEnum.EXPIRED.value
    return None


__all__: list[str] = [
    "CouponRule",
    "CouponService",
    "coupon_discount_cents",
]

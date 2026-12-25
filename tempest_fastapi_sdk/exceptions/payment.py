"""Refund exceptions raised by every :class:`PixRefundProvider` alike."""

from typing import Any, ClassVar, overload

from tempest_integrations.errors import (
    PixRefundExceedsBalanceError,
    PixRefundReferenceConflictError,
)

from tempest_fastapi_sdk.exceptions.base import AppException


class PixRefundExceedsBalanceException(AppException, PixRefundExceedsBalanceError):  # noqa: N818
    """Raised when a refund asks for more than the charge has left.

    "Left" is the charge's amount minus what
    :meth:`~tempest_fastapi_sdk.integrations.payment.PixRefundProvider.get_refunded_cents`
    counts, so a refund still in flight already reduces it. A full refund
    (``amount_cents=None``) of a charge with nothing left raises this too:
    there is nothing to give back, and answering with an empty refund would
    look like one happened.

    Attributes:
        charge_id (str): The charge the refund was addressed to.
        requested_cents (int | None): What was asked for; ``None`` for a
            full refund.
        refundable_cents (int): What the charge had left.
    """

    status_code: int = 409
    message: str = "The refund exceeds what is left of the charge"
    code: str = "PIX_REFUND_EXCEEDS_BALANCE"
    details_example: ClassVar[dict[str, Any]] = {
        "charge_id": "ORD01JABCDEF",
        "requested_cents": 2000,
        "refundable_cents": 1500,
    }

    @overload
    def __init__(
        self,
        charge_id: str,
        *,
        requested_cents: int | None,
        refundable_cents: int,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        charge_id: str | None = None,
        *,
        requested_cents: int | None = None,
        refundable_cents: int = 0,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            charge_id (str | None): The charge the refund was addressed to,
                or, in ``make_error``'s form, the message.
            requested_cents (int | None): What was asked for; ``None`` for a
                full refund.
            refundable_cents (int): What the charge had left.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``charge_id``, ``requested_cents`` and
                ``refundable_cents``.
        """
        context: dict[str, Any] = (
            {
                "charge_id": charge_id,
                "requested_cents": requested_cents,
                "refundable_cents": refundable_cents,
            }
            if details is None
            else dict(details)
        )
        self.charge_id: str = str(context.get("charge_id") or "")
        self.requested_cents: int | None = context.get("requested_cents")
        self.refundable_cents: int = context.get("refundable_cents", 0)
        super().__init__(
            message=charge_id if details is not None else None,
            code=code,
            details=context,
        )


class PixRefundReferenceConflictException(  # noqa: N818
    AppException, PixRefundReferenceConflictError
):
    """Raised when a refund reference is reused for a different refund.

    The reference is the refund's idempotency key: the same reference with
    the same amount answers the refund that already exists, and the same
    reference with another amount is a second, different refund wearing
    the first one's key. Giving it back silently would let the caller
    believe the new amount went out.

    Attributes:
        charge_id (str): The charge the refund was addressed to.
        refund_reference (str): The reused reference.
    """

    status_code: int = 409
    message: str = "The refund reference was already used for another amount"
    code: str = "PIX_REFUND_REFERENCE_CONFLICT"
    details_example: ClassVar[dict[str, Any]] = {
        "charge_id": "ORD01JABCDEF",
        "refund_reference": "ticket-42-refund",
    }

    @overload
    def __init__(self, charge_id: str, *, refund_reference: str) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        charge_id: str | None = None,
        *,
        refund_reference: str = "",
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            charge_id (str | None): The charge the refund was addressed to,
                or, in ``make_error``'s form, the message.
            refund_reference (str): The reused reference.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``charge_id`` and
                ``refund_reference``.
        """
        context: dict[str, Any] = (
            {"charge_id": charge_id, "refund_reference": refund_reference}
            if details is None
            else dict(details)
        )
        self.charge_id: str = str(context.get("charge_id") or "")
        self.refund_reference: str = str(context.get("refund_reference") or "")
        super().__init__(
            message=charge_id if details is not None else None,
            code=code,
            details=context,
        )


__all__: list[str] = [
    "PixRefundExceedsBalanceException",
    "PixRefundReferenceConflictException",
]

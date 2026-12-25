"""Exceptions of a Pix refund and of a Pix create with ``fallbacks``."""

from typing import Any, ClassVar, overload

from tempest_integrations.errors import (
    PixCreateError,
    PixCreateExhaustedError,
    PixCreateInvalidError,
    PixCreateRejectedError,
    PixCreateUnavailableError,
    PixCreateUncertainError,
    PixRefundExceedsBalanceError,
    PixRefundReferenceConflictError,
)

from tempest_fastapi_sdk.exceptions.base import AppException


class PixCreateException(AppException, PixCreateError):  # noqa: N818
    """Base of what a failed Pix create proves.

    Catch it to handle every outcome at once. The subclass says what
    :class:`~tempest_fastapi_sdk.integrations.payment.PixProviderRouter`
    knows about the charge: only :class:`PixCreateUncertainException` means
    that one may be open. Only a router with ``fallbacks``, or an adapter's
    ``create_pix_charge_classified``, raises this hierarchy.

    A custom provider raises one with
    ``PixCreateRejectedException.build(provider, reference)``.

    Attributes:
        provider (str): The provider that was asked.
        reference (str): The reference of the charge.
        upstream_status (int | None): The HTTP status it answered; ``None``
            when there was no answer.
        failures (tuple[PixCreateError, ...]): The failure of every provider
            the router tried, in order. The original exception of each is
            its ``__cause__``.
    """

    status_code: int = 502
    message: str = "The Pix charge could not be created"
    code: str = "PIX_CREATE_FAILED"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "mercado_pago",
        "reference": "order-1042",
        "upstream_status": 500,
    }

    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception and read its attributes from ``details``.

        Args:
            message (str | None): Override the class-level message.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``provider``, ``reference`` and
                ``upstream_status``.
        """
        super().__init__(message, code=code, details=details)
        self.provider: str = str(self.details.get("provider", ""))
        self.reference: str = str(self.details.get("reference", ""))
        self.upstream_status: int | None = self.details.get("upstream_status")
        self.failures: tuple[PixCreateError, ...] = ()


class PixCreateInvalidException(PixCreateException, PixCreateInvalidError):  # noqa: N818
    """Raised when the data of the charge was refused.

    Another provider would get the same data, so no other is tried.
    """

    status_code: int = 422
    message: str = "The provider refused the data of the Pix charge"
    code: str = "PIX_CREATE_INVALID"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "mercado_pago",
        "reference": "order-1042",
        "upstream_status": 400,
    }


class PixCreateRejectedException(PixCreateException, PixCreateRejectedError):  # noqa: N818
    """Raised when the provider refused the create, so no charge exists there.

    It answers ``502``, like
    :class:`~tempest_fastapi_sdk.exceptions.PayoutRejectedException`: the
    caller's request was fine, and the credential or the account was not.
    """

    status_code: int = 502
    message: str = "The provider refused to create the Pix charge"
    code: str = "PIX_CREATE_REJECTED"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "mercado_pago",
        "reference": "order-1042",
        "upstream_status": 401,
    }


class PixCreateUnavailableException(  # noqa: N818
    PixCreateException, PixCreateUnavailableError
):
    """Raised when the request never reached the provider: no charge exists."""

    status_code: int = 503
    message: str = "The Pix provider could not be reached"
    code: str = "PIX_CREATE_UNAVAILABLE"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "mercado_pago",
        "reference": "order-1042",
        "upstream_status": None,
    }


class PixCreateUncertainException(PixCreateException, PixCreateUncertainError):  # noqa: N818
    """Raised when the charge may exist at ``provider`` and nobody confirmed it.

    A timeout or a connection cut after the request was sent. The router does
    **not** try another provider: two open charges for one order can both be
    paid. Repeat the create at the same provider, with the same request; the
    reference makes it answer the charge that exists. It answers ``502``, like
    :class:`~tempest_fastapi_sdk.exceptions.PayoutUncertainException`.
    """

    status_code: int = 502
    message: str = "The Pix charge may have been created; the answer was lost"
    code: str = "PIX_CREATE_UNCERTAIN"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "mercado_pago",
        "reference": "order-1042",
        "upstream_status": None,
    }


class PixCreateExhaustedException(PixCreateException, PixCreateExhaustedError):  # noqa: N818
    """Raised when every provider failed and none created the charge.

    ``provider`` is the last one tried, ``details["providers"]`` lists all,
    and ``__cause__`` is an ``ExceptionGroup`` with ``failures``.
    """

    status_code: int = 503
    message: str = "No Pix provider could create the charge"
    code: str = "PIX_CREATE_EXHAUSTED"
    details_example: ClassVar[dict[str, Any]] = {
        "provider": "openpix",
        "reference": "order-1042",
        "upstream_status": 401,
        "providers": ["mercado_pago", "openpix"],
    }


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
    "PixCreateException",
    "PixCreateExhaustedException",
    "PixCreateInvalidException",
    "PixCreateRejectedException",
    "PixCreateUnavailableException",
    "PixCreateUncertainException",
    "PixRefundExceedsBalanceException",
    "PixRefundReferenceConflictException",
]

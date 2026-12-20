"""422 Unprocessable Entity exceptions."""

from collections.abc import Iterable
from typing import Any, ClassVar, overload

from tempest_common.errors import InvalidInputError
from tempest_common.schemas.query_errors import OrderByNotAllowedError
from tempest_common.security.errors import PasswordTooLongError

from tempest_fastapi_sdk.exceptions.base import AppException


class ValidationException(AppException, InvalidInputError):  # noqa: N818
    """Raised when input fails a business rule beyond Pydantic.

    Pydantic emits 422 automatically for schema validation; use this
    for downstream rules that only the service layer can enforce.

    Also a :class:`tempest_common.errors.InvalidInputError` (#1104), so code
    without a web framework catches it with ``except InvalidInputError``, and
    ``tempest_common.errors.make_error(InvalidInputError, ...)`` builds this
    class once :mod:`tempest_fastapi_sdk.exceptions` is imported.
    """

    status_code: int = 422
    message: str = "Validation error"
    code: str = "VALIDATION_ERROR"


class OrderByNotAllowedException(  # noqa: N818
    ValidationException, OrderByNotAllowedError
):
    """Raised when ``order_by`` names a column the listing does not sort by.

    Sorting is an oracle. A caller who controls one row learns another
    row's value by binary search over where their own row lands, and a
    caller who controls nothing still ranks every row by the column —
    ordering users by ``wallet`` or ``hashed_password`` leaks both.

    ``details["allowed"]`` carries **only** the set the listing declared
    (``orderable_columns`` on the filter schema or on the repository),
    sorted. When no set was declared the key is absent: the repository
    does not know which listing called it, and the full mapper column
    list is exactly the map of what to try that the refusal must never
    publish.

    Subclasses :class:`ValidationException`, so ``except
    ValidationException`` keeps catching it; only the ``code`` is new.
    Also a :class:`tempest_common.schemas.query_errors.OrderByNotAllowedError`
    (#1104): the filter schemas, re-exported from ``tempest-common``, raise
    ``make_error(OrderByNotAllowedError, ...)``, which builds this class once
    :mod:`tempest_fastapi_sdk.exceptions` is imported. That is why the
    constructor also takes ``make_error``'s form, ``(message, /, *, code,
    details)``.

    Attributes:
        order_by (str): The rejected value, as the caller sent it.
    """

    message: str = "Cannot order by this field"
    code: str = "ORDER_BY_NOT_ALLOWED"
    field: str | None = "order_by"
    details_example: ClassVar[dict[str, Any]] = {
        "order_by": "hashed_password",
        "allowed": ["created_at", "name"],
    }

    @overload
    def __init__(
        self,
        order_by: str,
        *,
        allowed: Iterable[str] | None = None,
        reason: str | None = None,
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
        order_by: str | None = None,
        *,
        allowed: Iterable[str] | None = None,
        reason: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the refusal, in the SDK's form or in ``make_error``'s.

        The SDK's form is ``(order_by, *, allowed, reason)``. The form
        ``(message, /, *, code, details)`` is the one
        :func:`tempest_common.errors.make_error` calls, and is chosen
        whenever ``code`` or ``details`` is given, or nothing at all; the
        rejected value is then read from ``details["order_by"]``. Both
        reach the same ``message``, ``code``, ``details`` and ``order_by``
        for the same refusal.

        Args:
            order_by (str | None): The ``order_by`` value the caller sent
                — or, in ``make_error``'s form, the message (``None``
                keeps the class default).
            allowed (Iterable[str] | None): The columns the listing
                sorts by. ``None`` omits ``allowed`` from ``details``.
            reason (str | None): Why a column the listing could
                otherwise sort by is refused — ``"nullable"`` from
                :meth:`~tempest_fastapi_sdk.BaseRepository.cursor_paginate`,
                whose keyset skips ``NULL``. ``None`` omits ``reason``
                from ``details``.
            code (str | None): ``make_error``'s form only: override the
                class-level ``code`` on this instance.
            details (dict[str, Any] | None): ``make_error``'s form only:
                the context, with the rejected value under ``"order_by"``.

        Raises:
            TypeError: When ``allowed`` or ``reason`` is mixed with
                ``code``/``details``, which would drop one of them.
        """
        if code is None and details is None and order_by is not None:
            context: dict[str, Any] = {"order_by": order_by}
            if allowed is not None:
                context["allowed"] = sorted(allowed)
            if reason is not None:
                context["reason"] = reason
            super().__init__(details=context)
            self.order_by: str = order_by
            return
        if allowed is not None or reason is not None:
            msg = "pass `allowed`/`reason` with `order_by`, not with `details`"
            raise TypeError(msg)
        context = dict(details or {})
        super().__init__(order_by, code=code, details=context)
        self.order_by = str(context.get("order_by", ""))


class PageSizeTooLargeException(ValidationException):
    """Raised when a repository is asked for a page above its ceiling.

    Raised by :class:`~tempest_fastapi_sdk.BaseRepository` when the
    repository declares ``max_page_size`` and ``page_size`` (or the cursor
    ``limit``) exceeds it. The filter schemas enforce their own ceiling as
    a regular pydantic ``less_than_equal`` error, so this is the second
    line for callers that reach the repository without one.

    Attributes:
        page_size (int): The requested page size.
        max_page_size (int): The ceiling it exceeded.
    """

    message: str = "Page size is above the allowed maximum"
    code: str = "PAGE_SIZE_TOO_LARGE"
    field: str | None = "page_size"
    details_example: ClassVar[dict[str, Any]] = {
        "page_size": 500,
        "max_page_size": 100,
    }

    def __init__(self, page_size: int, *, max_page_size: int) -> None:
        """Initialize the refusal with the requested size and the ceiling.

        Args:
            page_size (int): The page size the caller asked for.
            max_page_size (int): The ceiling the repository declares.
        """
        super().__init__(
            details={"page_size": page_size, "max_page_size": max_page_size},
        )
        self.page_size: int = page_size
        self.max_page_size: int = max_page_size


_BCRYPT_MAX_BYTES: int = 72
"""bcrypt's input limit in UTF-8 bytes, the default of ``max_bytes``."""


class PasswordTooLongException(  # noqa: N818
    ValidationException, PasswordTooLongError
):
    """Raised when a password is above bcrypt's 72-byte input limit.

    :meth:`~tempest_fastapi_sdk.utils.PasswordUtils.hash` raises it instead of
    letting bcrypt's own ``ValueError`` escape, which reached the client
    as a ``500`` whenever a caller hashed a password without running
    :func:`~tempest_fastapi_sdk.utils.check_password_policy` first (a seed
    script, an admin action, a hand-written signup). The limit is in
    UTF-8 **bytes**, so an accented letter costs two and an emoji four.

    The response is the one :class:`~tempest_fastapi_sdk.auth.UserAuthService`
    already gives for the same violation: status ``422``, code
    ``VALIDATION_ERROR``, catalog key ``PASSWORD_TOO_LONG`` and
    ``details={"max_bytes": 72, "length_bytes": <n>}``.

    Also a :class:`tempest_common.security.errors.PasswordTooLongError`
    (#1104), which is a :class:`ValueError` (the type ``hash`` raised
    before, so an existing ``except ValueError`` around the call keeps
    catching it). ``PasswordUtils`` is re-exported from ``tempest-common``
    and raises ``make_error(PasswordTooLongError, ...)``, which builds this
    class once :mod:`tempest_fastapi_sdk.exceptions` is imported. That is
    why the constructor also takes ``make_error``'s form, ``(message, /,
    *, code, details)``.

    Attributes:
        max_bytes (int): The limit that was crossed.
        length_bytes (int): The password's length in UTF-8 bytes.
    """

    message: str = "password must be at most 72 bytes"
    message_key: str | None = "PASSWORD_TOO_LONG"
    details_example: ClassVar[dict[str, Any]] = {
        "max_bytes": 72,
        "length_bytes": 80,
    }

    @overload
    def __init__(self, length_bytes: int, *, max_bytes: int = 72) -> None: ...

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
        length_bytes: int | str | None = None,
        *,
        max_bytes: int = _BCRYPT_MAX_BYTES,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the refusal, in the SDK's form or in ``make_error``'s.

        The SDK's form is ``(length_bytes, *, max_bytes)``, chosen when the
        first argument is an ``int``. Otherwise it is the form
        :func:`tempest_common.errors.make_error` calls, ``(message, /, *,
        code, details)``: ``max_bytes`` and ``length_bytes`` are read from
        ``details`` (``72`` and ``0`` when absent, and then added to it).
        Both reach the same ``message``, ``code``, ``details``,
        ``message_params`` and attributes for the same password.

        Args:
            length_bytes (int | str | None): The password's length in
                UTF-8 bytes — or, in ``make_error``'s form, the message
                (``None`` builds the SDK's message from ``max_bytes``).
            max_bytes (int): The SDK's form only: the limit that was
                crossed. Defaults to bcrypt's ``72``.
            code (str | None): ``make_error``'s form only: override the
                class-level ``code`` on this instance.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``max_bytes`` and ``length_bytes``.
        """
        context: dict[str, Any]
        message: str | None
        if isinstance(length_bytes, int):
            context = {"max_bytes": max_bytes, "length_bytes": length_bytes}
            message = None
        else:
            context = dict(details or {})
            context.setdefault("max_bytes", _BCRYPT_MAX_BYTES)
            context.setdefault("length_bytes", 0)
            message = length_bytes
        limit: int = int(context["max_bytes"])
        super().__init__(
            message=(
                message
                if message is not None
                else f"password must be at most {limit} bytes"
            ),
            code=code,
            details=context,
            message_params=context,
        )
        self.max_bytes: int = limit
        self.length_bytes: int = int(context["length_bytes"])


class UnknownFilterKeyException(ValidationException):
    """Raised when a ``filters`` key names no column or no operator.

    A repository ``filters`` mapping is column name to value, with an
    optional ``<column>__<op>`` suffix. A key the model has no column
    for — a typo such as ``{"usr_id": 1234}`` — or a suffix that is not a
    known operator — ``{"user_id__bogus": 1}`` — used to be dropped from
    the query in silence. On a read that returned every row; on
    ``bulk_update`` / ``delete_many`` it changed every row in the table,
    because the mapping was not empty and so the empty-filter guard never
    fired. The key is now refused before any statement runs.

    ``details["filter"]`` carries the rejected key only. The model's
    column list is deliberately absent: when the mapping comes from a
    query string, that list is a map of what to probe.

    Subclasses :class:`ValidationException`, so ``except
    ValidationException`` keeps catching it and the HTTP status is 422.

    Attributes:
        filter_key (str): The rejected key, as the caller sent it.
    """

    message: str = "Unknown filter field"
    code: str = "UNKNOWN_FILTER_KEY"
    field: str | None = "filters"
    details_example: ClassVar[dict[str, Any]] = {"filter": "usr_id"}

    def __init__(self, filter_key: str) -> None:
        """Initialize the refusal with the rejected key.

        Args:
            filter_key (str): The ``filters`` key the model cannot
                resolve.
        """
        super().__init__(details={"filter": filter_key})
        self.filter_key: str = filter_key


class PushEndpointNotPublicException(ValidationException):
    """Raised when a push subscription names an endpoint delivery would refuse.

    The Web Push dispatcher only contacts endpoints that are ``https`` and
    resolve to public addresses (unless it was built with
    ``allow_private_networks=True``). An endpoint pointing inside the
    server's own network is refused at registration with this exception
    instead of being stored and refused on every send. So is an endpoint
    whose origin ``py_vapid`` cannot sign a VAPID ``aud`` claim for (an IPv6
    literal, or ``user:password@`` in the URL), which could never be
    delivered to (#1041).

    ``details`` is empty on purpose: which address the host resolved to is
    exactly what a caller probing the internal network wants to learn.

    Subclasses :class:`ValidationException`, so ``except
    ValidationException`` keeps catching it and the HTTP status is 422.
    """

    message: str = "Push endpoint must be a public https URL"
    code: str = "PUSH_ENDPOINT_NOT_PUBLIC"
    field: str | None = "endpoint"


_VALUE_RENDER_CAP: int = 64
"""Longest ``repr`` echoed in an :class:`InvalidFilterValueException` detail."""


def _brief(value: Any) -> str:
    """Render a rejected filter value for an error detail, bounded.

    The value is echoed with ``repr`` so the caller sees what was sent,
    but truncated to :data:`_VALUE_RENDER_CAP` characters: a mistyped
    filter rarely carries a small value (an uploaded payload, a file
    id list), and the error is not the place to replay all of it. A
    generator is not consumed — ``repr`` shows its address.

    Args:
        value (Any): The value that cannot express the operator.

    Returns:
        str: ``repr(value)``, with a trailing ellipsis when truncated.
    """
    rendered = repr(value)
    if len(rendered) > _VALUE_RENDER_CAP:
        return rendered[:_VALUE_RENDER_CAP] + "..."
    return rendered


class InvalidFilterValueException(ValidationException):
    """Raised when a ``filters`` value cannot express its operator.

    A suffix operator fixes the shape its value must have: ``between``
    needs an ordered two-item ``(lo, hi)`` ``list`` / ``tuple``. A value
    that did not fit used to be dropped in silence, and the condition
    vanishing from the ``WHERE`` widened the statement instead of
    narrowing it — on ``bulk_update`` / ``delete_many`` /
    ``update_returning`` that meant touching every row the filter did
    **not** name (measured on SQLite, #484). The value is now refused
    before any statement runs. The ``in`` family is **not** refused on a
    scalar: a single value is wrapped in a one-item list (``{"status__in":
    "open"}`` → ``IN ('open')``), which is what the caller asked for.

    ``details["filter"]`` carries the rejected key (suffix included) and
    ``details["value"]`` a bounded ``repr`` of the value — enough to spot
    the mistake without echoing a whole payload.

    Subclasses :class:`ValidationException`, so ``except
    ValidationException`` keeps catching it and the HTTP status is 422.

    Attributes:
        filter_key (str): The rejected key, as the caller sent it.
        value (Any): The rejected value, as the caller sent it.
    """

    message: str = "Invalid filter value"
    code: str = "INVALID_FILTER_VALUE"
    field: str | None = "filters"
    details_example: ClassVar[dict[str, Any]] = {
        "filter": "created_at__between",
        "value": "[1]",
    }

    def __init__(self, filter_key: str, value: Any) -> None:
        """Initialize the refusal with the rejected key and value.

        Args:
            filter_key (str): The full ``filters`` key, suffix included.
            value (Any): The value that cannot express the operator.
        """
        super().__init__(details={"filter": filter_key, "value": _brief(value)})
        self.filter_key: str = filter_key
        self.value: Any = value


__all__: list[str] = [
    "InvalidFilterValueException",
    "OrderByNotAllowedException",
    "PageSizeTooLargeException",
    "PasswordTooLongException",
    "UnknownFilterKeyException",
    "ValidationException",
]

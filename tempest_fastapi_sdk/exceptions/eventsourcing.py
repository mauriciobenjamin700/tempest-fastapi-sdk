"""Event store exceptions raised by :mod:`tempest_fastapi_sdk.eventsourcing`."""

from __future__ import annotations

from typing import Any, ClassVar, overload

from tempest_common.eventsourcing.errors import WrongExpectedVersionError

from tempest_fastapi_sdk.exceptions.conflict import ConflictException


class WrongExpectedVersionException(  # noqa: N818
    ConflictException, WrongExpectedVersionError
):
    """Raised when an append's ``expected_version`` does not match the stream.

    This is the optimistic-concurrency failure of an event store: someone
    else appended to the stream between the read that produced
    ``expected_version`` and this append. Both backends raise it — the SQL
    store from its conditional ``UPDATE`` of the stream row, the KurrentDB
    store by translating the client's ``WrongCurrentVersionError`` — so a
    service handles one exception whatever the backend.

    The usual reaction is to reload the aggregate and decide again; retrying
    the same append blindly would discard the other writer's decision.

    Also a :class:`tempest_common.eventsourcing.errors.WrongExpectedVersionError`
    (#1104): a store written against ``tempest-common`` raises
    ``wrong_expected_version_error(...)``, which goes through
    ``make_error`` and builds this class once
    :mod:`tempest_fastapi_sdk.exceptions` is imported. That is why the
    constructor also takes ``make_error``'s form, ``(message, /, *, code,
    details)``.

    Attributes:
        stream_id (str): The stream the append targeted.
        expected_version (int | str): What the caller expected — a version
            number, or a :class:`~tempest_fastapi_sdk.eventsourcing.StreamStateEnum`
            value (``"no_stream"``, ``"exists"``).
        actual_version (int | None): The stream's last version when the
            append was refused, or ``None`` when the stream does not exist.
    """

    status_code: int = 409
    message: str = "The stream was changed by another writer"
    code: str = "EVENTSOURCING_WRONG_EXPECTED_VERSION"
    details_example: ClassVar[dict[str, Any]] = {
        "stream_id": "order-42",
        "expected_version": 3,
        "actual_version": 4,
    }

    @overload
    def __init__(
        self,
        stream_id: str,
        *,
        expected_version: int | str,
        actual_version: int | None,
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
        stream_id: str | None = None,
        *,
        expected_version: int | str | None = None,
        actual_version: int | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception, in the SDK's form or in ``make_error``'s.

        The SDK's form, ``(stream_id, *, expected_version,
        actual_version)``, is chosen when ``expected_version`` is given.
        Otherwise it is the form :func:`tempest_common.errors.make_error`
        calls, ``(message, /, *, code, details)``, and the three attributes
        are read from ``details`` as
        :class:`~tempest_common.eventsourcing.errors.WrongExpectedVersionError`
        reads them (a missing key reads as ``""``, ``""`` and ``None``).
        Both reach the same ``message``, ``details`` and attributes for the
        same conflict.

        Args:
            stream_id (str | None): The stream the append targeted — or,
                in ``make_error``'s form, the message (``None`` keeps the
                class default).
            expected_version (int | str | None): The expected version or
                state; ``None`` selects ``make_error``'s form.
            actual_version (int | None): The stream's last version, or
                ``None`` when the stream does not exist.
            code (str | None): ``make_error``'s form only: override the
                class-level ``code`` on this instance.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``stream_id``, ``expected_version`` and ``actual_version``.
        """
        if expected_version is not None and stream_id is not None:
            self.stream_id: str = stream_id
            self.expected_version: int | str = expected_version
            self.actual_version: int | None = actual_version
            super().__init__(
                message=(
                    f"Stream {stream_id!r} expected version "
                    f"{expected_version!r}, actual {actual_version!r}"
                ),
                code=code,
                details={
                    "stream_id": stream_id,
                    "expected_version": expected_version,
                    "actual_version": actual_version,
                },
            )
            return
        context: dict[str, Any] = dict(details or {})
        expected: object = context.get("expected_version", "")
        actual: object = context.get("actual_version")
        self.stream_id = str(context.get("stream_id", ""))
        self.expected_version = (
            expected if isinstance(expected, int | str) else str(expected)
        )
        self.actual_version = (
            actual if isinstance(actual, int) and not isinstance(actual, bool) else None
        )
        super().__init__(message=stream_id, code=code, details=context)


__all__: list[str] = [
    "WrongExpectedVersionException",
]

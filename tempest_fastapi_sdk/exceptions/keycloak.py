"""What Keycloak answered its admin client, as the exceptions a service raises.

One class per error of ``tempest_integrations.identity.keycloak.errors``, in
the same hierarchy. ``make_error`` never falls back from a class to its base,
so each of the seven is registered on its own in
:mod:`tempest_fastapi_sdk._extracted_errors`.
"""

from typing import Any, ClassVar

from tempest_integrations.identity.keycloak.errors import (
    KeycloakAttributesIgnoredError,
    KeycloakAuthError,
    KeycloakConflictError,
    KeycloakError,
    KeycloakNotFoundError,
    KeycloakRefusedError,
    KeycloakUnavailableError,
)

from tempest_fastapi_sdk.exceptions.base import AppException


class KeycloakException(AppException, KeycloakError):  # noqa: N818
    """Base of what the Keycloak admin client raises.

    :class:`~tempest_fastapi_sdk.integrations.identity.keycloak.KeycloakAdminClient`
    raises this hierarchy, and nothing else, for what Keycloak answered or
    failed to answer. Neither a password, the client secret nor a token appears
    in the message or in ``details``.

    Attributes:
        upstream_status (int | None): Keycloak's HTTP status, or ``None`` when
            no answer arrived.
        reason (str | None): Machine-readable reason, when there is one.
        maybe_applied (bool): ``True`` when a write was sent and its outcome is
            unknown, or when it was applied and what came after it failed. Read
            the state before repeating the call.
    """

    status_code: int = 502
    message: str = "Keycloak failed to process the request"
    code: str = "KEYCLOAK_ERROR"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 500,
        "reason": None,
        "maybe_applied": True,
    }

    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
        message_params: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception and read its attributes from ``details``.

        Args:
            message (str | None): Override the class-level message.
            code (str | None): Override the class-level ``code``.
            status_code (int | None): Override the class-level status.
            details (dict[str, Any] | None): ``status``, ``reason`` and
                ``maybe_applied``.
            message_params (dict[str, Any] | None): Values of the localized
                template.
        """
        context: dict[str, Any] = dict(details or {})
        self.upstream_status: int | None = context.get("status")
        self.reason: str | None = context.get("reason")
        self.maybe_applied: bool = bool(context.get("maybe_applied", False))
        super().__init__(
            message,
            code=code,
            status_code=status_code,
            details=context,
            message_params=message_params,
        )


class KeycloakUnavailableException(KeycloakException, KeycloakUnavailableError):  # noqa: N818
    """Raised when Keycloak did not answer, or a proxy answered for it (``503``).

    ``maybe_applied`` tells a write that never left from one whose answer was
    lost.
    """

    status_code: int = 503
    message: str = "Keycloak is unavailable"
    code: str = "KEYCLOAK_UNAVAILABLE"
    details_example: ClassVar[dict[str, Any]] = {
        "status": None,
        "reason": None,
        "maybe_applied": False,
    }


class KeycloakAuthException(KeycloakException, KeycloakAuthError):  # noqa: N818
    """Raised when Keycloak refused the service account itself (``502``).

    A wrong secret, or, since Keycloak 26.8.2, a client without the
    ``kc-admin-api`` client scope. It answers ``502`` rather than ``401`` so
    the end user's client does not take it for its own session expiring;
    ``upstream_status`` keeps the original.
    """

    status_code: int = 502
    message: str = "Keycloak refused the service account"
    code: str = "KEYCLOAK_AUTH_ERROR"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 401,
        "reason": "unauthorized_client",
        "maybe_applied": False,
    }


class KeycloakRefusedException(KeycloakException, KeycloakRefusedError):  # noqa: N818
    """Raised when Keycloak refused the operation, with the status it gave.

    ``status_code`` is ``details["status"]``; the class-level ``400`` is only
    what an exception built without one answers. A ``403`` means the service
    account lacks a ``realm-management`` role.

    ``message`` is Keycloak's own, and the built-in catalog keeps it inside the
    localized sentence, because it is what says which rule was broken.
    """

    status_code: int = 400
    message: str = "Keycloak refused the request"
    code: str = "KEYCLOAK_REQUEST_REFUSED"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 400,
        "reason": None,
        "maybe_applied": False,
    }

    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception with the status Keycloak answered.

        Args:
            message (str | None): Override the class-level message.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): As in :class:`KeycloakException`;
                ``status`` becomes ``status_code``.
        """
        default: str = type(self).message
        super().__init__(
            message,
            code=code,
            status_code=(details or {}).get("status"),
            details=details,
            message_params=(
                None if message in (None, default) else {"message": message}
            ),
        )


class KeycloakNotFoundException(KeycloakRefusedException, KeycloakNotFoundError):  # noqa: N818
    """Raised when the user, or a role to grant, does not exist (``404``).

    For a role it also covers one the service account may not grant: Keycloak
    leaves both out of the same listing.
    """

    status_code: int = 404
    message: str = "Not found in Keycloak"
    code: str = "KEYCLOAK_NOT_FOUND"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 404,
        "reason": None,
        "maybe_applied": False,
    }


class KeycloakConflictException(KeycloakRefusedException, KeycloakConflictError):  # noqa: N818
    """Raised when the username or the e-mail is already taken (``409``)."""

    status_code: int = 409
    message: str = "The account already exists in Keycloak"
    code: str = "KEYCLOAK_CONFLICT"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 409,
        "reason": None,
        "maybe_applied": False,
    }


class KeycloakAttributesIgnoredException(  # noqa: N818
    KeycloakException, KeycloakAttributesIgnoredError
):
    """Raised when Keycloak accepted a write and dropped attributes (``502``).

    Keycloak answers success and discards an attribute the realm's user profile
    does not declare. Declare it in *Realm settings, User profile*, or set
    *Unmanaged Attributes* to *Only administrators can write*.

    Attributes:
        attributes (tuple[str, ...]): The names that were not stored.
    """

    status_code: int = 502
    message: str = "Keycloak did not store every attribute"
    code: str = "KEYCLOAK_ATTRIBUTES_IGNORED"
    details_example: ClassVar[dict[str, Any]] = {
        "status": None,
        "reason": "attributes_ignored",
        "maybe_applied": True,
        "attributes": ["phone"],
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
            details (dict[str, Any] | None): As in :class:`KeycloakException`,
                plus ``attributes``.
        """
        super().__init__(message, code=code, details=details)
        self.attributes: tuple[str, ...] = tuple(self.details.get("attributes", ()))


__all__: list[str] = [
    "KeycloakAttributesIgnoredException",
    "KeycloakAuthException",
    "KeycloakConflictException",
    "KeycloakException",
    "KeycloakNotFoundException",
    "KeycloakRefusedException",
    "KeycloakUnavailableException",
]

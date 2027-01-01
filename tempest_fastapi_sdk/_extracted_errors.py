"""Make the packages extracted from the SDK raise the SDK's exceptions (#1234).

Code that left the SDK (``tempest-common``, ``tempest-agents``...) never
imports a web framework: it raises through
:func:`tempest_common.errors.make_error`, naming a framework-free class. A
service that installed the SDK keeps catching the class it always caught and
keeps the same HTTP status, because the SDK registers its own subclass for
each of those classes. This module holds that table, by extracted package,
and registers it **lazily**.

Lazily matters because every SDK exception inherits from
``fastapi.HTTPException``. A module that only re-exports extracted code has to
import without FastAPI (``tests/test_ai_core_framework_free_guard.py``), so it
cannot import the exceptions it may one day raise. It calls
:func:`register_extracted_errors` instead::

    from tempest_common.security.jwt import JWTUtils as JWTUtils

    from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

    register_extracted_errors("tempest_common.security")

What gets registered for each framework-free class is a stand-in subclass
that imports the SDK class when ``make_error`` builds it and returns an
instance **of the SDK class**; the stand-in itself is never raised.

Importing :mod:`tempest_fastapi_sdk.exceptions` replaces the stand-ins of
``tempest-common`` with the classes themselves
(:mod:`tempest_fastapi_sdk.exceptions._common_errors`, which reads its table
from here), so both orders of import raise the same class.

A new extraction adds one entry to :data:`EXTRACTED_ERRORS` and one
:func:`register_extracted_errors` call per re-export module, or one in the
package ``__init__`` that runs before them.
``tests/test_extracted_errors_guard.py`` fails when a re-export module that
can raise does neither.
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from typing import Any, cast

from tempest_common.errors import TempestError, register_error_class

CATEGORY_ERRORS: Mapping[str, str] = {
    "tempest_common.errors:InvalidInputError": (
        "tempest_fastapi_sdk.exceptions.validation:ValidationException"
    ),
    "tempest_common.errors:NotFoundError": (
        "tempest_fastapi_sdk.exceptions.not_found:NotFoundException"
    ),
    "tempest_common.errors:ForbiddenError": (
        "tempest_fastapi_sdk.exceptions.forbidden:ForbiddenException"
    ),
    "tempest_common.errors:UnauthorizedError": (
        "tempest_fastapi_sdk.exceptions.unauthorized:UnauthorizedException"
    ),
    "tempest_common.errors:ConflictError": (
        "tempest_fastapi_sdk.exceptions.conflict:ConflictException"
    ),
    "tempest_common.errors:PayloadTooLargeError": (
        "tempest_fastapi_sdk.exceptions.upload:FileTooLargeException"
    ),
    "tempest_common.errors:TooManyRequestsError": (
        "tempest_fastapi_sdk.exceptions.too_many_requests:TooManyRequestsException"
    ),
}
"""Framework-free category → SDK class, registered with every package.

``make_error(ErrorKindEnum.X)`` builds the category of the kind, so these
entries also cover the raise sites that name a kind.
"""

EXTRACTED_ERRORS: Mapping[str, Mapping[str, str]] = {
    "tempest_agents": {},
    "tempest_common.alerts": {},
    "tempest_common.authz": {},
    "tempest_common.email": {
        "tempest_common.email.errors:EmailDeliveryError": (
            "tempest_fastapi_sdk.exceptions.integration:EmailDeliveryException"
        ),
    },
    "tempest_common.eventsourcing": {
        "tempest_common.eventsourcing.errors:WrongExpectedVersionError": (
            "tempest_fastapi_sdk.exceptions.eventsourcing:WrongExpectedVersionException"
        ),
    },
    "tempest_common.images": {
        "tempest_common.images.errors:ImageDecodeError": (
            "tempest_fastapi_sdk.exceptions.image:ImageDecodeException"
        ),
        "tempest_common.images.errors:ImageFormatUnsupportedError": (
            "tempest_fastapi_sdk.exceptions.image:ImageFormatUnsupportedException"
        ),
        "tempest_common.images.errors:ImageTooLargeError": (
            "tempest_fastapi_sdk.exceptions.image:ImageTooLargeException"
        ),
        "tempest_common.images.errors:ImageTypeMismatchError": (
            "tempest_fastapi_sdk.exceptions.image:ImageTypeMismatchException"
        ),
    },
    "tempest_common.media": {
        "tempest_common.media.errors:InvalidFileTypeError": (
            "tempest_fastapi_sdk.exceptions.upload:InvalidFileTypeException"
        ),
    },
    "tempest_common.pdf": {
        "tempest_common.pdf.errors:AssetRefused": (
            "tempest_fastapi_sdk.exceptions.pdf:AssetRefused"
        ),
        "tempest_common.pdf.errors:PdfDecryptError": (
            "tempest_fastapi_sdk.exceptions.pdf:PdfDecryptError"
        ),
        "tempest_common.pdf.errors:PdfExtractError": (
            "tempest_fastapi_sdk.exceptions.pdf:PdfExtractError"
        ),
        "tempest_common.pdf.errors:TemplateNotFound": (
            "tempest_fastapi_sdk.exceptions.pdf:TemplateNotFound"
        ),
    },
    "tempest_common.schemas": {
        "tempest_common.schemas.query_errors:OrderByNotAllowedError": (
            "tempest_fastapi_sdk.exceptions.validation:OrderByNotAllowedException"
        ),
    },
    "tempest_common.security": {
        "tempest_common.security.errors:ExpiredSignedURLError": (
            "tempest_fastapi_sdk.exceptions.signed_url:ExpiredSignedURLException"
        ),
        "tempest_common.security.errors:ExpiredTokenError": (
            "tempest_fastapi_sdk.exceptions.jwt:ExpiredTokenException"
        ),
        "tempest_common.security.errors:InvalidSignedURLError": (
            "tempest_fastapi_sdk.exceptions.signed_url:InvalidSignedURLException"
        ),
        "tempest_common.security.errors:InvalidTokenError": (
            "tempest_fastapi_sdk.exceptions.jwt:InvalidTokenException"
        ),
        "tempest_common.security.errors:PasswordTooLongError": (
            "tempest_fastapi_sdk.exceptions.validation:PasswordTooLongException"
        ),
    },
    "tempest_common.security.oauth": {
        "tempest_common.security.oauth.errors:OAuthAudienceUnverifiableError": (
            "tempest_fastapi_sdk.exceptions.oauth:OAuthAudienceUnverifiableException"
        ),
        "tempest_common.security.oauth.errors:OAuthError": (
            "tempest_fastapi_sdk.exceptions.oauth:OAuthError"
        ),
        "tempest_common.security.oauth.errors:OAuthProviderUnavailableError": (
            "tempest_fastapi_sdk.exceptions.oauth:OAuthProviderUnavailableException"
        ),
        "tempest_common.security.oauth.errors:OAuthTokenAudienceMismatchError": (
            "tempest_fastapi_sdk.exceptions.oauth:OAuthTokenAudienceMismatchException"
        ),
        "tempest_common.security.oauth.errors:OAuthTokenRejectedError": (
            "tempest_fastapi_sdk.exceptions.oauth:OAuthTokenRejectedException"
        ),
    },
    "tempest_common.slides": {
        "tempest_common.slides.errors:MarkdownArchiveError": (
            "tempest_fastapi_sdk.exceptions.slides:MarkdownArchiveError"
        ),
        "tempest_common.slides.errors:SlideSourceEmptyError": (
            "tempest_fastapi_sdk.exceptions.slides:SlideSourceEmptyError"
        ),
        "tempest_common.slides.errors:SlideSourceTooLargeError": (
            "tempest_fastapi_sdk.exceptions.slides:SlideSourceTooLargeError"
        ),
    },
    "tempest_common.spreadsheet": {
        "tempest_common.spreadsheet.errors:GoogleSheetAccessError": (
            "tempest_fastapi_sdk.exceptions.spreadsheet:GoogleSheetAccessError"
        ),
        "tempest_common.spreadsheet.errors:GoogleSheetRowError": (
            "tempest_fastapi_sdk.exceptions.spreadsheet:GoogleSheetRowError"
        ),
        "tempest_common.spreadsheet.errors:InvalidSpreadsheetError": (
            "tempest_fastapi_sdk.exceptions.spreadsheet:InvalidSpreadsheetError"
        ),
        "tempest_common.spreadsheet.errors:SheetNotFoundError": (
            "tempest_fastapi_sdk.exceptions.spreadsheet:SheetNotFoundError"
        ),
        "tempest_common.spreadsheet.errors:SpreadsheetRowError": (
            "tempest_fastapi_sdk.exceptions.spreadsheet:SpreadsheetRowError"
        ),
        "tempest_common.spreadsheet.errors:SpreadsheetTooLargeError": (
            "tempest_fastapi_sdk.exceptions.spreadsheet:SpreadsheetTooLargeError"
        ),
    },
    "tempest_common.status": {
        "tempest_common.status.transitions:InvalidStatusTransitionError": (
            "tempest_fastapi_sdk.exceptions.status:InvalidStatusTransitionException"
        ),
    },
    "tempest_common.storage": {
        "tempest_common.storage.errors:IntegrationDisabledError": (
            "tempest_fastapi_sdk.exceptions.integration:IntegrationDisabledException"
        ),
        "tempest_common.storage.errors:StorageError": (
            "tempest_fastapi_sdk.exceptions.storage:StorageException"
        ),
        "tempest_common.storage.errors:StorageIntegrityError": (
            "tempest_fastapi_sdk.exceptions.storage:StorageIntegrityException"
        ),
        "tempest_common.storage.errors:StorageObjectNotFoundError": (
            "tempest_fastapi_sdk.exceptions.storage:StorageObjectNotFoundException"
        ),
        "tempest_common.storage.errors:StorageUnavailableError": (
            "tempest_fastapi_sdk.exceptions.storage:StorageUnavailableException"
        ),
        "tempest_common.storage.errors:TusInvalidHeaderError": (
            "tempest_fastapi_sdk.exceptions.tus:TusInvalidHeaderException"
        ),
    },
    "tempest_hostbridge": {
        "tempest_hostbridge.exceptions:HostBridgeRemoteError": (
            "tempest_fastapi_sdk.hostbridge.exceptions:HostBridgeRemoteError"
        ),
        "tempest_hostbridge.exceptions:HostBridgeUnauthorizedError": (
            "tempest_fastapi_sdk.hostbridge.exceptions:HostBridgeUnauthorizedError"
        ),
        "tempest_hostbridge.exceptions:HostCommandError": (
            "tempest_fastapi_sdk.hostbridge.exceptions:HostCommandError"
        ),
        "tempest_hostbridge.exceptions:HostCommandTimeoutError": (
            "tempest_fastapi_sdk.hostbridge.exceptions:HostCommandTimeoutError"
        ),
        "tempest_hostbridge.exceptions:HostFileDecodeError": (
            "tempest_fastapi_sdk.hostbridge.exceptions:HostFileDecodeError"
        ),
        "tempest_hostbridge.exceptions:HostFileNotFoundError": (
            "tempest_fastapi_sdk.hostbridge.exceptions:HostFileNotFoundError"
        ),
        "tempest_hostbridge.exceptions:HostFileTooLargeError": (
            "tempest_fastapi_sdk.hostbridge.exceptions:HostFileTooLargeError"
        ),
        "tempest_hostbridge.exceptions:HostUnavailableError": (
            "tempest_fastapi_sdk.hostbridge.exceptions:HostUnavailableError"
        ),
        "tempest_hostbridge.exceptions:InvalidHostPathError": (
            "tempest_fastapi_sdk.hostbridge.exceptions:InvalidHostPathError"
        ),
    },
    "tempest_integrations": {
        "tempest_integrations.errors:ApifyRequestError": (
            "tempest_fastapi_sdk.exceptions.integration:ApifyRequestException"
        ),
        "tempest_integrations.errors:GmapsScraperJobError": (
            "tempest_fastapi_sdk.exceptions.integration:GmapsScraperJobError"
        ),
        "tempest_integrations.errors:GoogleDriveAuthRevokedError": (
            "tempest_fastapi_sdk.exceptions.integration:GoogleDriveAuthRevokedException"
        ),
        "tempest_integrations.errors:GoogleDriveError": (
            "tempest_fastapi_sdk.exceptions.integration:GoogleDriveException"
        ),
        "tempest_integrations.errors:GooglePlacesError": (
            "tempest_fastapi_sdk.exceptions.integration:GooglePlacesException"
        ),
        "tempest_integrations.errors:InstagramApiError": (
            "tempest_fastapi_sdk.exceptions.instagram:InstagramApiException"
        ),
        "tempest_integrations.errors:InstagramForbiddenError": (
            "tempest_fastapi_sdk.exceptions.instagram:InstagramForbiddenException"
        ),
        "tempest_integrations.errors:InstagramMediaProcessingError": (
            "tempest_fastapi_sdk.exceptions.instagram:InstagramMediaProcessingException"
        ),
        "tempest_integrations.errors:InstagramRateLimitError": (
            "tempest_fastapi_sdk.exceptions.instagram:InstagramRateLimitException"
        ),
        "tempest_integrations.errors:InstagramUnauthorizedError": (
            "tempest_fastapi_sdk.exceptions.instagram:InstagramUnauthorizedException"
        ),
        "tempest_integrations.errors:WhatsAppError": (
            "tempest_fastapi_sdk.exceptions.whatsapp:WhatsAppException"
        ),
        "tempest_integrations.errors:WhatsAppInvalidRecipientError": (
            "tempest_fastapi_sdk.exceptions.whatsapp:WhatsAppInvalidRecipientException"
        ),
        "tempest_integrations.errors:WhatsAppMediaUnavailableError": (
            "tempest_fastapi_sdk.exceptions.whatsapp:WhatsAppMediaUnavailableException"
        ),
        "tempest_integrations.errors:WhatsAppSendError": (
            "tempest_fastapi_sdk.exceptions.whatsapp:WhatsAppSendException"
        ),
        "tempest_integrations.errors:WhatsAppOutsideWindowError": (
            "tempest_fastapi_sdk.exceptions.whatsapp:WhatsAppOutsideWindowException"
        ),
        "tempest_integrations.errors:WhatsAppRequestError": (
            "tempest_fastapi_sdk.exceptions.whatsapp:WhatsAppRequestException"
        ),
        "tempest_integrations.errors:WhatsAppUnsupportedError": (
            "tempest_fastapi_sdk.exceptions.whatsapp:WhatsAppUnsupportedException"
        ),
        "tempest_integrations.errors:WhatsAppWebhookSignatureError": (
            "tempest_fastapi_sdk.exceptions.whatsapp:WhatsAppWebhookSignatureException"
        ),
        "tempest_integrations.errors:LinkedInApiError": (
            "tempest_fastapi_sdk.exceptions.linkedin:LinkedInApiException"
        ),
        "tempest_integrations.errors:LinkedInForbiddenError": (
            "tempest_fastapi_sdk.exceptions.linkedin:LinkedInForbiddenException"
        ),
        "tempest_integrations.errors:LinkedInRateLimitError": (
            "tempest_fastapi_sdk.exceptions.linkedin:LinkedInRateLimitException"
        ),
        "tempest_integrations.errors:LinkedInUnauthorizedError": (
            "tempest_fastapi_sdk.exceptions.linkedin:LinkedInUnauthorizedException"
        ),
        "tempest_integrations.errors:PayoutRejectedError": (
            "tempest_fastapi_sdk.exceptions.wallet:PayoutRejectedException"
        ),
        "tempest_integrations.errors:PixCreateError": (
            "tempest_fastapi_sdk.exceptions.payment:PixCreateException"
        ),
        "tempest_integrations.errors:PixCreateExhaustedError": (
            "tempest_fastapi_sdk.exceptions.payment:PixCreateExhaustedException"
        ),
        "tempest_integrations.errors:PixCreateInvalidError": (
            "tempest_fastapi_sdk.exceptions.payment:PixCreateInvalidException"
        ),
        "tempest_integrations.errors:PixCreateRejectedError": (
            "tempest_fastapi_sdk.exceptions.payment:PixCreateRejectedException"
        ),
        "tempest_integrations.errors:PixCreateUnavailableError": (
            "tempest_fastapi_sdk.exceptions.payment:PixCreateUnavailableException"
        ),
        "tempest_integrations.errors:PixCreateUncertainError": (
            "tempest_fastapi_sdk.exceptions.payment:PixCreateUncertainException"
        ),
        "tempest_integrations.errors:PixRefundExceedsBalanceError": (
            "tempest_fastapi_sdk.exceptions.payment:PixRefundExceedsBalanceException"
        ),
        "tempest_integrations.errors:PixRefundReferenceConflictError": (
            "tempest_fastapi_sdk.exceptions.payment:PixRefundReferenceConflictException"
        ),
    },
    "tempest_integrations.identity": {
        "tempest_integrations.identity.keycloak.errors:KeycloakAttributesIgnoredError": (  # noqa: E501
            "tempest_fastapi_sdk.exceptions.keycloak:KeycloakAttributesIgnoredException"
        ),
        "tempest_integrations.identity.keycloak.errors:KeycloakAuthError": (
            "tempest_fastapi_sdk.exceptions.keycloak:KeycloakAuthException"
        ),
        "tempest_integrations.identity.keycloak.errors:KeycloakConflictError": (
            "tempest_fastapi_sdk.exceptions.keycloak:KeycloakConflictException"
        ),
        "tempest_integrations.identity.keycloak.errors:KeycloakError": (
            "tempest_fastapi_sdk.exceptions.keycloak:KeycloakException"
        ),
        "tempest_integrations.identity.keycloak.errors:KeycloakNotFoundError": (
            "tempest_fastapi_sdk.exceptions.keycloak:KeycloakNotFoundException"
        ),
        "tempest_integrations.identity.keycloak.errors:KeycloakRefusedError": (
            "tempest_fastapi_sdk.exceptions.keycloak:KeycloakRefusedException"
        ),
        "tempest_integrations.identity.keycloak.errors:KeycloakUnavailableError": (
            "tempest_fastapi_sdk.exceptions.keycloak:KeycloakUnavailableException"
        ),
    },
}
"""Extracted package → its framework-free errors → the SDK class of each.

The key is the package the re-export module imports from, as deep as the
errors are its own. Both sides are ``"module:Name"``, so the table loads
nothing. The SDK class must inherit from the framework-free one, or
``register_error_class`` refuses it, and must accept the
``(message, /, *, code, details)`` form ``make_error`` calls. An empty
mapping is a package that raises only the categories.
"""


def resolve_error_class(path: str) -> type[TempestError]:
    """Import the class a ``"module:Name"`` of this module's tables names.

    Args:
        path (str): Dotted module and class name, separated by a colon.

    Returns:
        type[TempestError]: The class.

    Raises:
        AttributeError: When the module has no such class.
        ImportError: When the module, or the package it belongs to, is not
            installed.
    """
    module_name, _, name = path.partition(":")
    return cast(
        "type[TempestError]", getattr(importlib.import_module(module_name), name)
    )


def _stand_in(error_class: type[TempestError], sdk_path: str) -> type[TempestError]:
    """Build the class registered until something imports the SDK exceptions.

    It subclasses ``error_class`` because ``register_error_class`` requires
    it, and its ``__new__`` returns an instance of another class, so Python
    does not run ``__init__`` on the result a second time.

    Args:
        error_class (type[TempestError]): The framework-free class.
        sdk_path (str): ``"module:Name"`` of the SDK class to build.

    Returns:
        type[TempestError]: The stand-in.
    """

    def build(
        cls: type[TempestError],
        message: str,
        /,
        *,
        code: str | None,
        details: dict[str, Any],
    ) -> TempestError:
        """Import the SDK class and build it in the stand-in's place.

        Args:
            cls (type[TempestError]): The stand-in, unused.
            message (str): Human-readable explanation from the raise site.
            code (str | None): The code ``make_error`` resolved.
            details (dict[str, Any]): Context attached by the raise site.

        Returns:
            TempestError: The SDK exception, a ``fastapi.HTTPException``.
        """
        return resolve_error_class(sdk_path)(message, code=code, details=details)

    return cast(
        "type[TempestError]",
        type(
            error_class.__name__,
            (error_class,),
            {
                "__doc__": f"Stand-in that builds ``{sdk_path}`` on first use.",
                "__module__": __name__,
                "__new__": build,
                "__qualname__": f"{_stand_in.__name__}.<locals>.{error_class.__name__}",
            },
        ),
    )


def register_extracted_errors(*packages: str) -> None:
    """Make ``packages`` raise the SDK's exceptions, without importing them.

    Registers :data:`CATEGORY_ERRORS` and the entries of each package in
    ``tempest_common.errors``. A class that already has a registration keeps
    it: the SDK class itself, once :mod:`tempest_fastapi_sdk.exceptions` was
    imported, or whatever the project registered, until something imports the
    exceptions, which registers the SDK's over it. Calling this again changes
    nothing.

    The registry is process-wide, so a project that imports the SDK and also
    calls the extracted package directly gets the SDK exceptions from both.

    Args:
        *packages (str): Keys of :data:`EXTRACTED_ERRORS`: the package the
            calling module re-exports, and any other whose errors its code
            can raise.

    Raises:
        ImportError: When an extracted package is not installed.
        KeyError: When a package has no entry.
    """
    errors: dict[str, str] = dict(CATEGORY_ERRORS)
    for package in packages:
        errors.update(EXTRACTED_ERRORS[package])
    for error_path, sdk_path in errors.items():
        error_class = resolve_error_class(error_path)
        previous = register_error_class(error_class, _stand_in(error_class, sdk_path))
        if previous is not None:
            register_error_class(error_class, previous)


__all__: list[str] = [
    "CATEGORY_ERRORS",
    "EXTRACTED_ERRORS",
    "register_extracted_errors",
    "resolve_error_class",
]

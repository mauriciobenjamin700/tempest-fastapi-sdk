"""The SDK exceptions the integration clients raise, loaded when raised.

Every SDK exception inherits from ``fastapi.HTTPException``, so a client that
imports one at module level makes ``import ...places.google_places.client``
load FastAPI (#1233). The clients read the classes from here instead, as
attributes of this module::

    from tempest_fastapi_sdk.integrations import _exceptions as sdk_exceptions

    raise sdk_exceptions.GooglePlacesException("...")

Reading the attribute is what imports the class (:pep:`562`), and an
``except sdk_exceptions.X`` clause is evaluated only when an exception
reaches it, so a call that succeeds loads no framework. The class is the one
:mod:`tempest_fastapi_sdk.exceptions` exports, never a copy.

``from ... import X`` of a name below would read the attribute right away and
undo that; ``tests/test_integrations_framework_free_guard.py`` fails on it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.exceptions.integration import (
        ApifyRequestException as ApifyRequestException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        GmapsScraperJobError as GmapsScraperJobError,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        GoogleDriveAuthRevokedException as GoogleDriveAuthRevokedException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        GoogleDriveException as GoogleDriveException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        GoogleDriveFolderNotFoundException as GoogleDriveFolderNotFoundException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        GooglePlacesException as GooglePlacesException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        IntegrationDisabledException as IntegrationDisabledException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        LinkedInApiException as LinkedInApiException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        LinkedInForbiddenException as LinkedInForbiddenException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        LinkedInRateLimitException as LinkedInRateLimitException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        LinkedInUnauthorizedException as LinkedInUnauthorizedException,
    )
    from tempest_fastapi_sdk.exceptions.payment import (
        PixRefundExceedsBalanceException as PixRefundExceedsBalanceException,
    )
    from tempest_fastapi_sdk.exceptions.payment import (
        PixRefundReferenceConflictException as PixRefundReferenceConflictException,
    )
    from tempest_fastapi_sdk.exceptions.storage import (
        PresignedUrlUnsupportedException as PresignedUrlUnsupportedException,
    )
    from tempest_fastapi_sdk.exceptions.upload import (
        FileTooLargeException as FileTooLargeException,
    )
    from tempest_fastapi_sdk.exceptions.upload import (
        InvalidFileTypeException as InvalidFileTypeException,
    )
    from tempest_fastapi_sdk.exceptions.validation import (
        ValidationException as ValidationException,
    )
    from tempest_fastapi_sdk.exceptions.wallet import (
        PayoutRejectedException as PayoutRejectedException,
    )

_LAZY_ATTRIBUTES: dict[str, str] = {
    "ApifyRequestException": "tempest_fastapi_sdk.exceptions.integration",
    "FileTooLargeException": "tempest_fastapi_sdk.exceptions.upload",
    "GmapsScraperJobError": "tempest_fastapi_sdk.exceptions.integration",
    "GoogleDriveAuthRevokedException": "tempest_fastapi_sdk.exceptions.integration",
    "GoogleDriveException": "tempest_fastapi_sdk.exceptions.integration",
    "GoogleDriveFolderNotFoundException": "tempest_fastapi_sdk.exceptions.integration",
    "GooglePlacesException": "tempest_fastapi_sdk.exceptions.integration",
    "IntegrationDisabledException": "tempest_fastapi_sdk.exceptions.integration",
    "InvalidFileTypeException": "tempest_fastapi_sdk.exceptions.upload",
    "LinkedInApiException": "tempest_fastapi_sdk.exceptions.integration",
    "LinkedInForbiddenException": "tempest_fastapi_sdk.exceptions.integration",
    "LinkedInRateLimitException": "tempest_fastapi_sdk.exceptions.integration",
    "LinkedInUnauthorizedException": "tempest_fastapi_sdk.exceptions.integration",
    "PayoutRejectedException": "tempest_fastapi_sdk.exceptions.wallet",
    "PixRefundExceedsBalanceException": "tempest_fastapi_sdk.exceptions.payment",
    "PixRefundReferenceConflictException": "tempest_fastapi_sdk.exceptions.payment",
    "PresignedUrlUnsupportedException": "tempest_fastapi_sdk.exceptions.storage",
    "ValidationException": "tempest_fastapi_sdk.exceptions.validation",
}
"""Exception name → module that defines it, read by :func:`__getattr__`."""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Load an exception class on first access.

        Hidden from type checkers on purpose: a visible ``__getattr__``
        would make every unknown attribute type as ``Any`` instead of an
        error.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The exception class.

        Raises:
            AttributeError: When ``name`` is not one of the exported
                exceptions.
        """
        if name not in _LAZY_ATTRIBUTES:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


__all__: list[str] = [
    "ApifyRequestException",
    "FileTooLargeException",
    "GmapsScraperJobError",
    "GoogleDriveAuthRevokedException",
    "GoogleDriveException",
    "GoogleDriveFolderNotFoundException",
    "GooglePlacesException",
    "IntegrationDisabledException",
    "InvalidFileTypeException",
    "LinkedInApiException",
    "LinkedInForbiddenException",
    "LinkedInRateLimitException",
    "LinkedInUnauthorizedException",
    "PayoutRejectedException",
    "PixRefundExceedsBalanceException",
    "PixRefundReferenceConflictException",
    "PresignedUrlUnsupportedException",
    "ValidationException",
]

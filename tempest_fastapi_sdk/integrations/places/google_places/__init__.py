"""Google Places API (New) v1 integration.

Exposes :class:`GooglePlacesClient` (an async
:class:`~tempest_fastapi_sdk.geo.PlacesBackend`), the
:func:`google_places_http_client` factory and the offline parsers
:func:`parse_google_places` and :func:`parse_google_place`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations.places.google_places.client import (
        DEFAULT_DETAILS_FIELD_MASK as DEFAULT_DETAILS_FIELD_MASK,
    )
    from tempest_fastapi_sdk.integrations.places.google_places.client import (
        DEFAULT_GOOGLE_PLACES_BASE_URL as DEFAULT_GOOGLE_PLACES_BASE_URL,
    )
    from tempest_fastapi_sdk.integrations.places.google_places.client import (
        DEFAULT_NEARBY_FIELD_MASK as DEFAULT_NEARBY_FIELD_MASK,
    )
    from tempest_fastapi_sdk.integrations.places.google_places.client import (
        GOOGLE_PLACES_API_KEY_HEADER as GOOGLE_PLACES_API_KEY_HEADER,
    )
    from tempest_fastapi_sdk.integrations.places.google_places.client import (
        GOOGLE_PLACES_FIELD_MASK_HEADER as GOOGLE_PLACES_FIELD_MASK_HEADER,
    )
    from tempest_fastapi_sdk.integrations.places.google_places.client import (
        GOOGLE_PLACES_SOURCE as GOOGLE_PLACES_SOURCE,
    )
    from tempest_fastapi_sdk.integrations.places.google_places.client import (
        MAX_NEARBY_RESULTS as MAX_NEARBY_RESULTS,
    )
    from tempest_fastapi_sdk.integrations.places.google_places.client import (
        WEBSITE_FIELD_MASK as WEBSITE_FIELD_MASK,
    )
    from tempest_fastapi_sdk.integrations.places.google_places.client import (
        GooglePlacesClient as GooglePlacesClient,
    )
    from tempest_fastapi_sdk.integrations.places.google_places.client import (
        google_places_http_client as google_places_http_client,
    )
    from tempest_fastapi_sdk.integrations.places.google_places.client import (
        parse_google_place as parse_google_place,
    )
    from tempest_fastapi_sdk.integrations.places.google_places.client import (
        parse_google_places as parse_google_places,
    )

_LAZY_ATTRIBUTES: dict[str, str] = {
    "DEFAULT_DETAILS_FIELD_MASK": f"{__name__}.client",
    "DEFAULT_GOOGLE_PLACES_BASE_URL": f"{__name__}.client",
    "DEFAULT_NEARBY_FIELD_MASK": f"{__name__}.client",
    "GOOGLE_PLACES_API_KEY_HEADER": f"{__name__}.client",
    "GOOGLE_PLACES_FIELD_MASK_HEADER": f"{__name__}.client",
    "GOOGLE_PLACES_SOURCE": f"{__name__}.client",
    "GooglePlacesClient": f"{__name__}.client",
    "MAX_NEARBY_RESULTS": f"{__name__}.client",
    "WEBSITE_FIELD_MASK": f"{__name__}.client",
    "google_places_http_client": f"{__name__}.client",
    "parse_google_place": f"{__name__}.client",
    "parse_google_places": f"{__name__}.client",
}
"""Exported name → submodule that defines it, read by :func:`__getattr__`."""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Load a re-exported name from its submodule on first access.

        Hidden from type checkers on purpose: a visible ``__getattr__``
        would make every unknown attribute type as ``Any`` instead of an
        error.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The re-exported object, or the submodule itself.

        Raises:
            AttributeError: When ``name`` is neither exported nor a
                submodule.
        """
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "DEFAULT_DETAILS_FIELD_MASK",
    "DEFAULT_GOOGLE_PLACES_BASE_URL",
    "DEFAULT_NEARBY_FIELD_MASK",
    "GOOGLE_PLACES_API_KEY_HEADER",
    "GOOGLE_PLACES_FIELD_MASK_HEADER",
    "GOOGLE_PLACES_SOURCE",
    "MAX_NEARBY_RESULTS",
    "WEBSITE_FIELD_MASK",
    "GooglePlacesClient",
    "google_places_http_client",
    "parse_google_place",
    "parse_google_places",
]

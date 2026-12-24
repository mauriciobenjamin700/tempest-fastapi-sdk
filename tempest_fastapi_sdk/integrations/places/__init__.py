"""Points-of-interest and places directory integrations.

Two providers live here, both satisfying
:class:`~tempest_fastapi_sdk.geo.PlacesBackend`:

- ``google_places`` — async client for the Google Places API (New) v1
  (nearby search, place details and website lookup).
- ``gmaps_scraper`` — hardened async client and CSV parser for a
  self-hosted ``gosom/google-maps-scraper`` sidecar.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations.places import gmaps_scraper as gmaps_scraper
    from tempest_fastapi_sdk.integrations.places import google_places as google_places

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
        return load_lazy_attribute(__name__, name, {}, globals())


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = ["gmaps_scraper", "google_places"]

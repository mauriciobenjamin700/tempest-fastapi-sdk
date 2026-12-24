"""Hardened async client and CSV parser for ``gosom/google-maps-scraper``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations.places.gmaps_scraper.client import (
        MIN_GMAPS_MAX_TIME_SECONDS as MIN_GMAPS_MAX_TIME_SECONDS,
    )
    from tempest_fastapi_sdk.integrations.places.gmaps_scraper.client import (
        GmapsScraperClient as GmapsScraperClient,
    )
    from tempest_fastapi_sdk.integrations.places.gmaps_scraper.client import (
        gmaps_scraper_http_client as gmaps_scraper_http_client,
    )
    from tempest_fastapi_sdk.integrations.places.gmaps_scraper.parser import (
        BR_STATE_NAME_TO_UF as BR_STATE_NAME_TO_UF,
    )
    from tempest_fastapi_sdk.integrations.places.gmaps_scraper.parser import (
        GMAPS_SCRAPER_SOURCE as GMAPS_SCRAPER_SOURCE,
    )
    from tempest_fastapi_sdk.integrations.places.gmaps_scraper.parser import (
        parse_gmaps_csv as parse_gmaps_csv,
    )

_LAZY_ATTRIBUTES: dict[str, str] = {
    "BR_STATE_NAME_TO_UF": f"{__name__}.parser",
    "GMAPS_SCRAPER_SOURCE": f"{__name__}.parser",
    "GmapsScraperClient": f"{__name__}.client",
    "MIN_GMAPS_MAX_TIME_SECONDS": f"{__name__}.client",
    "gmaps_scraper_http_client": f"{__name__}.client",
    "parse_gmaps_csv": f"{__name__}.parser",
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
    "BR_STATE_NAME_TO_UF",
    "GMAPS_SCRAPER_SOURCE",
    "MIN_GMAPS_MAX_TIME_SECONDS",
    "GmapsScraperClient",
    "gmaps_scraper_http_client",
    "parse_gmaps_csv",
]

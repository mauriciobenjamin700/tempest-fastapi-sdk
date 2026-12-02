"""Points-of-interest and places directory integrations.

Two providers live here, both satisfying
:class:`~tempest_fastapi_sdk.geo.PlacesBackend`:

- ``google_places`` — async client for the Google Places API (New) v1
  (nearby search, place details and website lookup).
- ``gmaps_scraper`` — hardened async client and CSV parser for a
  self-hosted ``gosom/google-maps-scraper`` sidecar.
"""

from tempest_fastapi_sdk.integrations.places import gmaps_scraper as gmaps_scraper
from tempest_fastapi_sdk.integrations.places import google_places as google_places

__all__: list[str] = ["gmaps_scraper", "google_places"]

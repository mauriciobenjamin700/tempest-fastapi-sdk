"""Read a trip request in Brazilian Portuguese: from where, to where, when.

Re-exported from :mod:`tempest_geo.trip_intent` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.trip_intent import CityMention as CityMention
from tempest_geo.trip_intent import TripCityIndex as TripCityIndex
from tempest_geo.trip_intent import TripIntent as TripIntent
from tempest_geo.trip_intent import build_trip_city_index as build_trip_city_index
from tempest_geo.trip_intent import day_of_month as day_of_month
from tempest_geo.trip_intent import next_weekday as next_weekday
from tempest_geo.trip_intent import parse_trip_intent as parse_trip_intent
from tempest_geo.trip_intent import spoken_names as spoken_names
from tempest_geo.trip_intent import vocalized_key as vocalized_key

__all__: list[str] = [
    "CityMention",
    "TripCityIndex",
    "TripIntent",
    "build_trip_city_index",
    "day_of_month",
    "next_weekday",
    "parse_trip_intent",
    "spoken_names",
    "vocalized_key",
]

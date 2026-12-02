"""Pure CSV parser and normalizers for ``gosom/google-maps-scraper`` exports.

Turns the CSV downloaded from ``GET /api/v1/jobs/{id}/download`` into
provider-agnostic :class:`~tempest_fastapi_sdk.geo.PlaceSchema` items with
zero I/O. Every row is read as plain data through :class:`csv.DictReader`,
deduplicated by ``place_id``, and normalized for Brazilian state acronyms
(UF) and ``+55`` phone formatting to match the Google Places API shape.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import unicodedata
from collections.abc import Mapping
from typing import Final

from pydantic import JsonValue

from tempest_fastapi_sdk.geo.places import PlaceSchema
from tempest_fastapi_sdk.geo.schemas import Coordinate

GMAPS_SCRAPER_SOURCE: Final[str] = "gmaps_scraper"
"""Provider identifier stamped onto :attr:`PlaceSchema.source`."""

BR_STATE_NAME_TO_UF: Final[dict[str, str]] = {
    "acre": "AC",
    "alagoas": "AL",
    "amapa": "AP",
    "amazonas": "AM",
    "bahia": "BA",
    "ceara": "CE",
    "distrito federal": "DF",
    "espirito santo": "ES",
    "goias": "GO",
    "maranhao": "MA",
    "mato grosso": "MT",
    "mato grosso do sul": "MS",
    "minas gerais": "MG",
    "para": "PA",
    "paraiba": "PB",
    "parana": "PR",
    "pernambuco": "PE",
    "piaui": "PI",
    "rio de janeiro": "RJ",
    "rio grande do norte": "RN",
    "rio grande do sul": "RS",
    "rondonia": "RO",
    "roraima": "RR",
    "santa catarina": "SC",
    "sao paulo": "SP",
    "sergipe": "SE",
    "tocantins": "TO",
}
"""Normalized (accent-free, lowercase) Brazilian state names mapped to UF."""

_VALID_BR_UFS: Final[frozenset[str]] = frozenset(BR_STATE_NAME_TO_UF.values())
_STATE_PREFIXES: Final[tuple[str, ...]] = (
    "state of ",
    "estado de ",
    "estado do ",
    "estado da ",
)
_NON_DIGIT_RE: Final[re.Pattern[str]] = re.compile(r"\D+")


def _strip_accents_lower(value: str) -> str:
    """Fold ``value`` to lowercase ASCII without combining diacritics.

    Args:
        value (str): Raw text to normalize.

    Returns:
        str: Trimmed lowercase text with diacritical marks stripped.
    """
    decomposed: str = unicodedata.normalize("NFKD", value)
    stripped: str = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.casefold().split())


def _clean_text(value: object) -> str | None:
    """Return a stripped non-empty string when ``value`` is a ``str``.

    Args:
        value (object): Candidate cell or JSON value.

    Returns:
        str | None: Trimmed string, or ``None`` when absent or blank.
    """
    if not isinstance(value, str):
        return None
    cleaned: str = value.strip()
    return cleaned or None


def _parse_finite_float(value: str | None) -> float | None:
    """Parse a finite floating-point number from a CSV cell.

    Args:
        value (str | None): Raw cell text.

    Returns:
        float | None: Parsed finite float, or ``None`` when empty or invalid.
    """
    if value is None:
        return None
    cleaned: str = value.strip()
    if not cleaned:
        return None
    try:
        numeric: float = float(cleaned)
    except ValueError:
        return None
    return numeric if math.isfinite(numeric) else None


def _normalize_br_state(raw_state: str | None) -> str | None:
    """Normalize a Brazilian state name or acronym to its 2-letter UF.

    Accepts canonical names with or without accents (``"São Paulo"``,
    ``"Piaui"``), prefixed Google Maps variants (``"State of Piauí"``,
    ``"Estado do Ceará"``), and 2-letter acronyms (``"sp"``, ``"RJ"``).
    Non-Brazilian state strings are preserved trimmed as-is.

    Args:
        raw_state (str | None): State text extracted from ``complete_address``.

    Returns:
        str | None: Uppercase 2-letter UF for Brazilian states, the trimmed
        input for unrecognized regions, or ``None`` when blank.
    """
    cleaned: str | None = _clean_text(raw_state)
    if cleaned is None:
        return None
    upper: str = cleaned.upper()
    if upper in _VALID_BR_UFS:
        return upper
    folded: str = _strip_accents_lower(cleaned)
    for prefix in _STATE_PREFIXES:
        if folded.startswith(prefix):
            folded = folded[len(prefix) :].strip()
            break
    if folded in BR_STATE_NAME_TO_UF:
        return BR_STATE_NAME_TO_UF[folded]
    return cleaned


def _normalize_br_phone(raw_phone: str | None) -> str | None:
    """Format a Brazilian phone number as ``+55 DD NNNNN-NNNN`` or ``+55 DD NNNN-NNNN``.

    Matches the international display format returned by the Google Places API
    (for example ``"(86)99407-0266"`` -> ``"+55 86 99407-0266"`` and
    ``"(11) 3000-0000"`` -> ``"+55 11 3000-0000"``). Non-Brazilian international
    numbers (starting with ``+`` other than ``+55``) and service numbers such
    as ``0800`` are preserved trimmed as-is.

    Args:
        raw_phone (str | None): Raw phone string from the scraper CSV.

    Returns:
        str | None: Normalized phone string, or ``None`` when blank.
    """
    cleaned: str | None = _clean_text(raw_phone)
    if cleaned is None:
        return None
    if cleaned.startswith("+") and not cleaned.startswith("+55"):
        return cleaned
    digits: str = _NON_DIGIT_RE.sub("", cleaned)
    if digits.startswith("55") and len(digits) in (12, 13):
        digits = digits[2:]
    if len(digits) == 11 and digits[0] != "0" and digits[1] != "0" and digits[2] == "9":
        return f"+55 {digits[:2]} {digits[2:7]}-{digits[7:]}"
    if len(digits) == 10 and digits[0] != "0" and digits[1] != "0":
        return f"+55 {digits[:2]} {digits[2:6]}-{digits[6:]}"
    return cleaned


def _parse_complete_address(
    raw_value: str | None,
) -> tuple[str | None, str | None, str | None, str | None, str | None]:
    """Extract structured address parts from the ``complete_address`` JSON cell.

    Malformed or non-object JSON is ignored safely and yields five ``None``
    values so one broken row never aborts the whole batch.

    Args:
        raw_value (str | None): Raw ``complete_address`` JSON text.

    Returns:
        tuple[str | None, str | None, str | None, str | None, str | None]:
        ``(street, neighborhood, city, state, postal_code)``.
    """
    cleaned: str | None = _clean_text(raw_value)
    if cleaned is None:
        return None, None, None, None, None
    try:
        parsed: object = json.loads(cleaned)
    except (ValueError, TypeError):
        return None, None, None, None, None
    if not isinstance(parsed, Mapping):
        return None, None, None, None, None
    street: str | None = _clean_text(parsed.get("street"))
    neighborhood: str | None = _clean_text(parsed.get("borough"))
    city: str | None = _clean_text(parsed.get("city"))
    state: str | None = _normalize_br_state(_clean_text(parsed.get("state")))
    postal_code: str | None = _clean_text(parsed.get("postal_code"))
    return street, neighborhood, city, state, postal_code


def _extract_categories(row: Mapping[str | None, object]) -> list[str]:
    """Collect deduplicated category labels from ``category`` and ``categories``.

    Args:
        row (Mapping[str | None, object]): Single row emitted by
            :class:`csv.DictReader`.

    Returns:
        list[str]: Ordered, unique category strings.
    """
    categories: list[str] = []
    seen: set[str] = set()

    def _add(item: object) -> None:
        label: str | None = _clean_text(item)
        if label is not None and label not in seen:
            seen.add(label)
            categories.append(label)

    _add(row.get("category"))
    raw_many: str | None = _clean_text(row.get("categories"))
    if raw_many is not None:
        if raw_many.startswith("["):
            try:
                decoded: object = json.loads(raw_many)
            except (ValueError, TypeError):
                decoded = None
            if isinstance(decoded, list):
                for entry in decoded:
                    _add(entry)
                return categories
        for token in raw_many.split(","):
            _add(token)
    return categories


def _assemble_fallback_address(
    *,
    street: str | None,
    neighborhood: str | None,
    city: str | None,
    state: str | None,
    postal_code: str | None,
) -> str | None:
    """Build a display address when the top-level ``address`` CSV cell is empty.

    Args:
        street (str | None): Street line from ``complete_address``.
        neighborhood (str | None): Borough/neighborhood from ``complete_address``.
        city (str | None): City name from ``complete_address``.
        state (str | None): Normalized state from ``complete_address``.
        postal_code (str | None): Postal code from ``complete_address``.

    Returns:
        str | None: Comma-separated address string, or ``None`` when no parts
        are present.
    """
    city_state: str | None
    if city and state:
        city_state = f"{city} - {state}"
    elif city:
        city_state = city
    elif state:
        city_state = state
    else:
        city_state = None
    parts: list[str] = [
        part
        for part in (street, neighborhood, city_state, postal_code)
        if part is not None
    ]
    return ", ".join(parts) if parts else None


def parse_gmaps_csv(text: str) -> list[PlaceSchema]:
    """Parse a ``gosom/google-maps-scraper`` CSV payload into ``PlaceSchema`` items.

    Rows are read strictly as data via :class:`csv.DictReader` (handling an
    optional leading UTF-8 BOM). Rows missing ``place_id``, ``title``, or a
    valid finite WGS84 ``latitude``/``longitude`` pair are skipped, duplicate
    ``place_id`` entries keep their first occurrence, zero ratings become
    ``None``, Brazilian states in ``complete_address`` normalize to 2-letter
    UFs, and Brazilian phone numbers normalize to ``+55 DD ...``.

    Args:
        text (str): Raw CSV content downloaded from
            ``GET /api/v1/jobs/{job_id}/download``.

    Returns:
        list[PlaceSchema]: Deduplicated places with ``source="gmaps_scraper"``
        and ``external_id=<place_id>``. Empty when no valid rows exist.
    """
    cleaned_csv: str = text.lstrip("\ufeff")
    if not cleaned_csv.strip():
        return []

    reader = csv.DictReader(io.StringIO(cleaned_csv))
    places: list[PlaceSchema] = []
    seen_ids: set[str] = set()

    for row in reader:
        place_id: str | None = _clean_text(row.get("place_id"))
        if place_id is None or place_id in seen_ids:
            continue

        title: str | None = _clean_text(row.get("title"))
        if title is None:
            continue

        lat: float | None = _parse_finite_float(_clean_text(row.get("latitude")))
        lon: float | None = _parse_finite_float(_clean_text(row.get("longitude")))
        if lat is None or lon is None:
            continue
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue

        seen_ids.add(place_id)

        raw_rating: float | None = _parse_finite_float(
            _clean_text(row.get("review_rating"))
        )
        rating: float | None = (
            raw_rating if raw_rating is not None and raw_rating > 0.0 else None
        )

        street, neighborhood, city, state, postal_code = _parse_complete_address(
            _clean_text(row.get("complete_address"))
        )
        address: str | None = _clean_text(
            row.get("address")
        ) or _assemble_fallback_address(
            street=street,
            neighborhood=neighborhood,
            city=city,
            state=state,
            postal_code=postal_code,
        )
        phone: str | None = _normalize_br_phone(_clean_text(row.get("phone")))
        website_uri: str | None = _clean_text(row.get("website")) or _clean_text(
            row.get("web_site")
        )
        raw_data: dict[str, JsonValue] = {
            key: value for key, value in row.items() if isinstance(key, str)
        }

        places.append(
            PlaceSchema(
                source=GMAPS_SCRAPER_SOURCE,
                external_id=place_id,
                name=title,
                coordinate=Coordinate(latitude=lat, longitude=lon),
                address=address,
                categories=_extract_categories(row),
                phone=phone,
                website_uri=website_uri,
                rating=rating,
                neighborhood=neighborhood,
                city=city,
                state=state,
                postal_code=postal_code,
                raw_data=raw_data,
            )
        )

    return places


__all__: list[str] = [
    "BR_STATE_NAME_TO_UF",
    "GMAPS_SCRAPER_SOURCE",
    "parse_gmaps_csv",
]

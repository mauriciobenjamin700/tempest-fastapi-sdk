"""Catalog texts for the admin global search, in English and Brazilian Portuguese.

:mod:`tempest_fastapi_sdk.admin.i18n` merges both mappings into
``ADMIN_MESSAGES`` so that module stays within the 1000-line ceiling of
``tests/test_file_size_guard.py``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

SEARCH_MESSAGES_EN: Final[Mapping[str, str]] = {
    "search.empty": "Nothing matches “{query}”.",
    "search.for": "Results for “{query}”",
    "search.label": "Search every model",
    "search.open_list": "Open list",
    "search.placeholder": "Search everything…",
    "search.prompt": "Type a term to search every model.",
    "search.see_all": "See all",
    "search.title": "Search",
    "search.too_long": (
        "The search term is too long: up to {max_length} characters and "
        "{max_terms} words."
    ),
}
"""The English texts."""

SEARCH_MESSAGES_PT_BR: Final[Mapping[str, str]] = {
    "search.empty": "Nada encontrado para “{query}”.",
    "search.for": "Resultados para “{query}”",
    "search.label": "Buscar em todos os models",
    "search.open_list": "Abrir listagem",
    "search.placeholder": "Buscar em tudo…",
    "search.prompt": "Digite um termo para buscar em todos os models.",
    "search.see_all": "Ver todos",
    "search.title": "Busca",
    "search.too_long": (
        "O termo de busca é longo demais: até {max_length} caracteres e "
        "{max_terms} palavras."
    ),
}
"""The Brazilian Portuguese texts."""

__all__: list[str] = [
    "SEARCH_MESSAGES_EN",
    "SEARCH_MESSAGES_PT_BR",
]

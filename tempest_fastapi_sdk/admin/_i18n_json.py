"""Catalog texts of the admin's JSON boxes and of the values they refuse.

:mod:`tempest_fastapi_sdk.admin.i18n` merges both mappings into
``ADMIN_MESSAGES``; they live here because that module sits at the 1000-line
limit of ``tests/test_file_size_guard.py``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

JSON_MESSAGES_EN: Final[Mapping[str, str]] = {
    "form.enum_list_hint": "JSON list. Accepted values:",
    "form.error.enum_list": (
        "Expected a JSON list, such as {example}. Accepted values: {accepted}."
    ),
    "form.error.enum_list_blank": (
        "This field cannot be blank: write [] for an empty list."
    ),
    "form.error.enum_list_values": (
        "Not accepted: {values}. Accepted values: {accepted}."
    ),
    "form.error.json": "Invalid JSON for {label}.",
    "form.error.json_blank": (
        "This field cannot be blank: write {} for an empty object or [] for an "
        "empty list."
    ),
    "form.json_hint": "JSON — must parse (e.g.",
    "value.invalid": "invalid value",
}
"""The English texts."""

JSON_MESSAGES_PT_BR: Final[Mapping[str, str]] = {
    "form.enum_list_hint": "Lista JSON. Valores aceitos:",
    "form.error.enum_list": (
        "É preciso uma lista JSON, como {example}. Valores aceitos: {accepted}."
    ),
    "form.error.enum_list_blank": (
        "Este campo não pode ficar em branco: escreva [] para uma lista vazia."
    ),
    "form.error.enum_list_values": (
        "Não aceito: {values}. Valores aceitos: {accepted}."
    ),
    "form.error.json": "JSON inválido para {label}.",
    "form.error.json_blank": (
        "Este campo não pode ficar em branco: escreva {} para um objeto vazio "
        "ou [] para uma lista vazia."
    ),
    "form.json_hint": "JSON — precisa ser válido (ex.:",
    "value.invalid": "valor inválido",
}
"""The Brazilian Portuguese texts."""

__all__: list[str] = [
    "JSON_MESSAGES_EN",
    "JSON_MESSAGES_PT_BR",
]

"""Texts of a delete the database refused, in the admin catalog's languages.

Split out of ``admin/i18n.py``, which is at the repository's line ceiling.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

DELETE_MESSAGES_EN: Final[Mapping[str, str]] = {
    "bulk_delete.blocked.one": "{count} row was not deleted.",
    "bulk_delete.blocked.other": "{count} rows were not deleted.",
    "bulk_delete.deleted.one": "{count} row deleted.",
    "bulk_delete.deleted.other": "{count} rows deleted.",
    "delete.error.referenced": "Cannot delete: still referenced by other records.",
    "delete.error.referenced_by": "Cannot delete: still referenced by {table}.",
}

DELETE_MESSAGES_PT_BR: Final[Mapping[str, str]] = {
    "bulk_delete.blocked.one": "{count} linha não foi excluída.",
    "bulk_delete.blocked.other": "{count} linhas não foram excluídas.",
    "bulk_delete.deleted.one": "{count} linha excluída.",
    "bulk_delete.deleted.other": "{count} linhas excluídas.",
    "delete.error.referenced": (
        "Não é possível excluir: outros registros ainda fazem referência a este."
    ),
    "delete.error.referenced_by": (
        "Não é possível excluir: {table} ainda faz referência a este registro."
    ),
}


__all__: list[str] = [
    "DELETE_MESSAGES_EN",
    "DELETE_MESSAGES_PT_BR",
]

"""Catalog texts for the admin Blocks screen, in English and Brazilian Portuguese.

:mod:`tempest_fastapi_sdk.admin.i18n` merges both mappings into
``ADMIN_MESSAGES`` so that module stays within the 1000-line ceiling of
``tests/test_file_size_guard.py``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

BLOCKS_MESSAGES_EN: Final[Mapping[str, str]] = {
    "blocks.col.action": "Action",
    "blocks.col.attempts": "Attempts / limit",
    "blocks.col.expires": "Expires in",
    "blocks.col.key": "Key",
    "blocks.col.source": "Source",
    "blocks.empty": "No blocked keys right now.",
    "blocks.expires_seconds": "{seconds}s",
    "blocks.flash.already_submitted": (
        "This unblock request was already submitted; it did not run again."
    ),
    "blocks.flash.error": "Could not unblock {key} on {source}: backend error.",
    "blocks.flash.not_released": (
        "Could not unblock {key} on {source}: the key is no longer blocked "
        "or the backend did not remove it."
    ),
    "blocks.flash.released": "Unblocked {key} on {source}.",
    "blocks.heading": "Blocked keys",
    "blocks.process_local_warning": (
        "At least one source keeps counters in memory inside this process. "
        "With more than one worker, this list and each unblock apply only "
        "to the process that handled the request."
    ),
    "blocks.refresh": "Refresh",
    "blocks.release": "Unblock",
    "blocks.scope.local": "process-local",
    "blocks.scope.shared": "shared",
    "blocks.source_error": "Could not read source {source}: {error}",
    "blocks.sources_heading": "Monitored sources",
    "blocks.unknown_identifier": "identifier with no account ({prefix})",
    "nav.blocks": "Blocks",
}
"""The English texts."""

BLOCKS_MESSAGES_PT_BR: Final[Mapping[str, str]] = {
    "blocks.col.action": "Ação",
    "blocks.col.attempts": "Tentativas / limite",
    "blocks.col.expires": "Expira em",
    "blocks.col.key": "Chave",
    "blocks.col.source": "Fonte",
    "blocks.empty": "Nenhum bloqueio ativo no momento.",
    "blocks.expires_seconds": "{seconds}s",
    "blocks.flash.already_submitted": (
        "Este pedido de desbloqueio já foi enviado; ele não rodou de novo."
    ),
    "blocks.flash.error": (
        "Não foi possível desbloquear {key} em {source}: erro no backend."
    ),
    "blocks.flash.not_released": (
        "Não foi possível desbloquear {key} em {source}: a chave não está "
        "mais bloqueada ou o backend não a removeu."
    ),
    "blocks.flash.released": "Bloqueio {key} removido em {source}.",
    "blocks.heading": "Bloqueios ativos",
    "blocks.process_local_warning": (
        "Pelo menos uma fonte guarda os contadores em memória neste processo. "
        "Com mais de um worker, esta lista e cada desbloqueio valem apenas "
        "no processo que atendeu a requisição."
    ),
    "blocks.refresh": "Atualizar",
    "blocks.release": "Desbloquear",
    "blocks.scope.local": "deste processo",
    "blocks.scope.shared": "compartilhada",
    "blocks.source_error": "Não foi possível ler a fonte {source}: {error}",
    "blocks.sources_heading": "Fontes monitoradas",
    "blocks.unknown_identifier": "identificador sem conta ({prefix})",
    "nav.blocks": "Bloqueios",
}
"""The Brazilian Portuguese texts."""

__all__: list[str] = [
    "BLOCKS_MESSAGES_EN",
    "BLOCKS_MESSAGES_PT_BR",
]

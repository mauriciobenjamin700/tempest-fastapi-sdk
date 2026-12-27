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
    "blocks.not_applicable": "—",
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
    "blocks.not_applicable": "—",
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

DEFAULT_BLOCK_SOURCE_LABELS: Final[Mapping[str, Mapping[str, str]]] = {
    "en": {
        "admin-login": "Admin login (by account)",
        "admin-login-ip": "Admin login (by IP)",
        "admin-mfa": "Admin verification code",
        "auth-login": "App login (by account)",
        "auth-login-ip": "App login (by IP)",
        "auth-mfa": "App verification code",
        "auth-pages-activation": "Account activation (by IP)",
        "auth-pages-login": "Page login (by account)",
        "auth-pages-login-ip": "Page login (by IP)",
        "auth-pages-mfa": "Page verification code",
        "auth-pages-signup": "Page sign-up (by IP)",
        "auth-signup": "Sign-up (by IP)",
        "honeypot": "Honeypot (banned IPs)",
    },
    "pt-BR": {
        "admin-login": "Login do painel (por conta)",
        "admin-login-ip": "Login do painel (por IP)",
        "admin-mfa": "Código de verificação do painel",
        "auth-login": "Login do app (por conta)",
        "auth-login-ip": "Login do app (por IP)",
        "auth-mfa": "Código de verificação do app",
        "auth-pages-activation": "Ativação de conta (por IP)",
        "auth-pages-login": "Login das páginas (por conta)",
        "auth-pages-login-ip": "Login das páginas (por IP)",
        "auth-pages-mfa": "Código de verificação das páginas",
        "auth-pages-signup": "Cadastro das páginas (por IP)",
        "auth-signup": "Cadastro (por IP)",
        "honeypot": "Honeypot (IPs banidos)",
    },
}
"""Default display labels for SDK-registered block sources, per locale."""


def default_block_source_label(locale: str, name: str, label: str) -> str:
    """Resolve the display label for a block source in ``locale``.

    Explicit labels (differing from ``name``) always win. Otherwise falls
    back to :data:`DEFAULT_BLOCK_SOURCE_LABELS` for the site locale, and
    finally to ``label``.

    Args:
        locale (str): Active admin locale (e.g. ``"pt-BR"`` or ``"en"``).
        name (str): Registered source identifier.
        label (str): Label stored on the :class:`BlockSourceReport`.

    Returns:
        str: Operator-facing label for the source.
    """
    if label != name:
        return label
    table = DEFAULT_BLOCK_SOURCE_LABELS.get(locale) or DEFAULT_BLOCK_SOURCE_LABELS["en"]
    return table.get(name, label)


__all__: list[str] = [
    "BLOCKS_MESSAGES_EN",
    "BLOCKS_MESSAGES_PT_BR",
    "DEFAULT_BLOCK_SOURCE_LABELS",
    "default_block_source_label",
]
